"use client";

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, ChevronDown, RefreshCw, XCircle } from "lucide-react";
import Link from "next/link";
import { api } from "@/lib/api";
import { Card, Spinner } from "@/components/ui";

type Check = {
  id: string;
  title: string;
  passed: boolean;
  failing: number;
  total: number;
  examples: number[];
  detail: string;
};

/** Rules every open job must meet. Re-run on demand; a failure lists example jobs to inspect. */
export function PipelineHealth({ refreshKey }: { refreshKey: number }) {
  const [checks, setChecks] = useState<Check[] | null>(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    api<Check[]>("/ai-pipeline/health")
      .then(setChecks)
      .catch(() => setChecks([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  if (!checks) return null;
  const failed = checks.filter((c) => !c.passed);

  return (
    <Card>
      <button type="button" className="flex w-full items-center justify-between gap-3 text-left" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <div className="flex items-center gap-3">
          {failed.length === 0 ? <CheckCircle2 className="h-5 w-5 text-emerald-600" /> : <XCircle className="h-5 w-5 text-red-600" />}
          <div>
            <h3 className="text-sm font-semibold text-slate-900">Data checks</h3>
            <p className="mt-0.5 text-xs text-slate-500">
              {failed.length === 0 ? `All ${checks.length} rules pass for the jobs listed` : `${failed.length} of ${checks.length} rules need attention`}
            </p>
          </div>
        </div>
        <ChevronDown className={`h-4 w-4 text-slate-400 transition ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="mt-4 space-y-2">
          <ul className="divide-y divide-slate-100">
            {checks.map((check) => (
              <li key={check.id} className="flex items-start justify-between gap-4 py-2.5">
                <div className="flex min-w-0 items-start gap-2.5">
                  {check.passed ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />}
                  <div className="min-w-0">
                    <p className="text-sm text-slate-800">{check.title}</p>
                    {check.detail && <p className="text-xs text-slate-500">{check.detail}</p>}
                    {!check.passed && check.examples.length > 0 && check.id !== "sources_healthy" && (
                      <p className="mt-1 flex flex-wrap gap-2 text-xs">
                        {check.examples.map((id) => (
                          <Link key={id} href={`/ai-pipeline/${id}`} className="text-brand-700 hover:underline">Job {id}</Link>
                        ))}
                      </p>
                    )}
                  </div>
                </div>
                <span className={`shrink-0 text-xs tabular-nums ${check.passed ? "text-slate-500" : "font-medium text-red-600"}`}>
                  {check.passed ? `${check.total} ok` : `${check.failing} of ${check.total}`}
                </span>
              </li>
            ))}
          </ul>
          <button type="button" onClick={load} disabled={loading} className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500 hover:text-slate-800">
            {loading ? <Spinner className="h-3.5 w-3.5 border-2" /> : <RefreshCw className="h-3.5 w-3.5" />} Run checks again
          </button>
        </div>
      )}
    </Card>
  );
}
