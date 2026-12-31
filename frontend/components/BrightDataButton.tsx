"use client";

import { useCallback, useEffect, useState } from "react";
import { Linkedin } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui";

type DatasetResult = { records: number; jobs: number; kept: number; new: number; duplicates: number; errors: number };

type Summary = {
  budget: number;
  records?: number;
  new?: number;
  kept?: number;
  datasets: Record<string, DatasetResult>;
  errors: string[];
  waiting: string[];
};

type Status = {
  configured: boolean;
  used: number;
  limit: number;
  left: number;
  run_hours: number;
  next_run_budget: number;
  retry_after: number;
  running: boolean;
  pending: unknown[];
  available: boolean;
  last_result: Summary | null;
};

function wait(seconds: number): string {
  const minutes = Math.ceil(seconds / 60);
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

/** LinkedIn, Indeed and Glassdoor through Bright Data: runs by itself every few hours inside the free monthly credits. */
export function BrightDataButton({ canUse, onFetched }: { canUse: boolean; onFetched: () => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [left, setLeft] = useState(0);
  const [error, setError] = useState("");
  const [queued, setQueued] = useState(false);

  const load = useCallback(() => {
    api<Status>("/ai-pipeline/brightdata/status")
      .then((data) => {
        setStatus((previous) => {
          if (previous?.running && !data.running) onFetched();
          return data;
        });
        setLeft(data.retry_after);
        if (!data.running) setQueued(false);
      })
      .catch(() => setStatus(null));
  }, [onFetched]);

  useEffect(load, [load]);

  const busy = queued || !!status?.running;
  useEffect(() => {
    const timer = setInterval(busy ? load : () => setLeft((s) => Math.max(0, s - 30)), busy ? 10_000 : 30_000);
    return () => clearInterval(timer);
  }, [busy, load]);

  if (!status || !status.configured) return null;

  const fetchNow = async () => {
    setError("");
    try {
      await api("/ai-pipeline/brightdata/fetch", { method: "POST" });
      setQueued(true);
      setTimeout(load, 3000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the LinkedIn fetch");
    }
  };

  const last = status.last_result;
  const label = busy
    ? "Fetching LinkedIn… (a few minutes)"
    : status.left <= 0
      ? "LinkedIn: monthly credits used"
      : left > 0 && status.pending.length === 0
        ? `LinkedIn again in ${wait(left)}`
        : "Fetch LinkedIn jobs";

  return (
    <div className="flex flex-col items-end gap-1 text-right">
      <Button type="button" variant="secondary" onClick={fetchNow} disabled={!canUse || busy || (left > 0 && status.pending.length === 0) || status.left <= 0}>
        <Linkedin className="mr-2 h-4 w-4" />
        {label}
      </Button>
      <p className="max-w-xs text-xs text-slate-500">
        LinkedIn, Indeed, Glassdoor via Bright Data · {status.used}/{status.limit} credits this month · runs every {status.run_hours}h
      </p>
      {last && !error && (
        <p className="max-w-xs text-xs text-slate-500" title={last.errors.join("\n")}>
          Last: {last.records ?? 0} found, {last.new ?? 0} new
          {Object.keys(last.datasets).length > 0
            ? ` · ${Object.entries(last.datasets).map(([name, d]) => `${name} ${d.jobs}`).join(", ")}`
            : ""}
          {last.waiting.length ? " · still collecting" : ""}
          {last.errors.length ? ` · ${last.errors.length} issue${last.errors.length > 1 ? "s" : ""}` : ""}
        </p>
      )}
      {error && <p className="max-w-xs text-xs text-red-600">{error}</p>}
    </div>
  );
}
