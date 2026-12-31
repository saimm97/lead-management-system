"use client";

import { useCallback, useEffect, useState } from "react";
import { Search } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui";

type Summary = {
  query: string;
  fetched: number;
  kept: number;
  new: number;
  duplicates: number;
  rejected: number;
  reasons: Record<string, number>;
  publishers: Record<string, number>;
  boards_discovered: number;
  error: string | null;
};

type Status = {
  configured: boolean;
  used: number;
  limit: number;
  left: number;
  cooldown_hours: number;
  retry_after: number;
  available: boolean;
  next_query: string;
  last_result: Summary | null;
};

function wait(seconds: number): string {
  const minutes = Math.ceil(seconds / 60);
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

/**
 * JSearch (LinkedIn, Indeed, Glassdoor via Google for Jobs) on a 200-requests-a-month plan:
 * one request per click, then locked for a few hours so the month's budget lasts.
 */
export function JSearchButton({ canUse, onFetched }: { canUse: boolean; onFetched: () => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [left, setLeft] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Summary | null>(null);

  const load = useCallback(() => {
    api<Status>("/ai-pipeline/jsearch/status")
      .then((data) => {
        setStatus(data);
        setLeft(data.retry_after);
      })
      .catch(() => setStatus(null));
  }, []);

  useEffect(load, [load]);

  useEffect(() => {
    if (left <= 0) return;
    const timer = setInterval(() => setLeft((s) => Math.max(0, s - 30)), 30_000);
    return () => clearInterval(timer);
  }, [left]);

  if (!status || !status.configured) return null;

  const fetchNow = async () => {
    setBusy(true);
    setError("");
    try {
      const summary = await api<Summary>("/ai-pipeline/jsearch/fetch", { method: "POST" });
      setResult(summary);
      onFetched();
    } catch (err) {
      setError(err instanceof Error ? err.message : "JSearch fetch failed");
    } finally {
      setBusy(false);
      load();
    }
  };

  const shown = result ?? status.last_result;
  const disabled = !canUse || busy || left > 0 || status.left <= 0;
  const label = busy ? "Fetching…" : status.left <= 0 ? "JSearch: monthly limit reached" : left > 0 ? `JSearch again in ${wait(left)}` : "Fetch from JSearch";

  return (
    <div className="flex flex-col items-end gap-1 text-right">
      <Button type="button" variant="secondary" onClick={fetchNow} disabled={disabled} title={`Next search: "${status.next_query}"`}>
        <Search className="mr-2 h-4 w-4" />
        {label}
      </Button>
      <p className="max-w-xs text-xs text-slate-500">
        LinkedIn, Indeed, Glassdoor via JSearch · {status.used}/{status.limit} requests used this month
      </p>
      {shown && !error && (
        <p className="max-w-xs text-xs text-slate-500" title={Object.entries(shown.reasons).map(([k, v]) => `${v} ${k}`).join("\n")}>
          Last: {shown.fetched} found, {shown.new} new{shown.duplicates ? `, ${shown.duplicates} already listed` : ""}
          {Object.keys(shown.publishers).length > 0 ? ` · from ${Object.keys(shown.publishers).slice(0, 4).join(", ")}` : ""}
          {shown.error ? ` · error: ${shown.error}` : ""}
        </p>
      )}
      {error && <p className="max-w-xs text-xs text-red-600">{error}</p>}
    </div>
  );
}
