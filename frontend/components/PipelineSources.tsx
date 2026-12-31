"use client";

import { FormEvent, Fragment, useCallback, useEffect, useState } from "react";
import { ChevronDown, ExternalLink, Plus } from "lucide-react";
import { api } from "@/lib/api";
import { Badge, Button, Card, Input, Select, Spinner } from "@/components/ui";

export type PipelineSource = {
  key: string;
  label: string;
  kind: "ats" | "aggregator";
  homepage: string;
  api: string;
  note: string;
  min_interval_minutes: number;
  slug_hint: string;
  boards_total: number;
  boards_active: number;
  boards_failing: number;
  open_jobs: number;
  last_checked_at: string | null;
};

type Board = {
  id: number;
  ats: string;
  source: string;
  slug: string;
  company: string;
  active: boolean;
  last_checked_at: string | null;
  last_error: string | null;
  consecutive_failures: number;
  job_count: number;
  open_jobs: number;
};

// The API sends naive UTC timestamps.
function ago(value: string | null): string {
  if (!value) return "never";
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
  const minutes = Math.round((Date.now() - date.getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}

function every(minutes: number): string {
  return minutes >= 60 ? `every ${Math.round(minutes / 60)} h` : `every ${minutes} min`;
}

export function PipelineSources({
  sources,
  canManage,
  onChanged,
}: {
  sources: PipelineSource[];
  canManage: boolean;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [boards, setBoards] = useState<Board[] | null>(null);
  const [loadingBoards, setLoadingBoards] = useState(false);
  const [draft, setDraft] = useState({ ats: "greenhouse", slug: "", company: "" });
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");

  const loadBoards = useCallback(async (key: string) => {
    setLoadingBoards(true);
    try {
      setBoards(await api<Board[]>(`/ai-pipeline/boards?ats=${encodeURIComponent(key)}`));
    } catch {
      setBoards([]);
    } finally {
      setLoadingBoards(false);
    }
  }, []);

  useEffect(() => {
    if (expanded) loadBoards(expanded);
  }, [expanded, loadBoards]);

  const toggleBoard = async (board: Board) => {
    await api<Board>(`/ai-pipeline/boards/${board.id}`, { method: "PATCH", body: JSON.stringify({ active: !board.active }) });
    if (expanded) await loadBoards(expanded);
    onChanged();
  };

  const addBoard = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setMessage("");
    try {
      const board = await api<Board>("/ai-pipeline/boards", { method: "POST", body: JSON.stringify(draft) });
      setMessage(`Added ${board.source} board "${board.slug}". It is fetched on the next refresh.`);
      setDraft({ ...draft, slug: "", company: "" });
      if (expanded === board.ats) await loadBoards(board.ats);
      onChanged();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not add this board");
    } finally {
      setSaving(false);
    }
  };

  const totalOpen = sources.reduce((sum, s) => sum + s.open_jobs, 0);
  const activeBoards = sources.reduce((sum, s) => sum + s.boards_active, 0);
  const failing = sources.reduce((sum, s) => sum + s.boards_failing, 0);
  const atsSources = sources.filter((s) => s.kind === "ats");
  const hint = sources.find((s) => s.key === draft.ats)?.slug_hint ?? "";

  return (
    <Card>
      <button type="button" className="flex w-full items-center justify-between gap-3 text-left" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <div>
          <h3 className="text-sm font-semibold text-slate-900">Job sources</h3>
          <p className="mt-0.5 text-xs text-slate-500">
            {sources.length} sources · {activeBoards} active boards · {totalOpen} open jobs
            {failing > 0 ? ` · ${failing} failing` : ""}
          </p>
        </div>
        <ChevronDown className={`h-4 w-4 text-slate-400 transition ${open ? "rotate-180" : ""}`} />
      </button>

      {open && (
        <div className="mt-4 space-y-4">
          <p className="text-xs text-slate-500">
            Company boards (Greenhouse, Lever, Ashby, Workable, Recruitee) list every open job, so a job that leaves the board is closed.
            Aggregators (RemoteOK, Himalayas, Jobicy, We Work Remotely, Remotive) only list recent jobs, so their links are re-checked daily
            and dead ones are closed. All sources are public, keyless APIs or RSS feeds.
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-3 py-2 font-medium">Source</th>
                  <th className="px-3 py-2 font-medium">Type</th>
                  <th className="px-3 py-2 font-medium">Boards</th>
                  <th className="px-3 py-2 font-medium">Open jobs</th>
                  <th className="px-3 py-2 font-medium">Last fetch</th>
                  <th className="px-3 py-2 font-medium">Fetched</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {sources.map((source) => (
                  <Fragment key={source.key}>
                    <tr className="border-b border-slate-100">
                      <td className="px-3 py-2">
                        <div className="font-medium text-slate-900">{source.label}</div>
                        <div className="max-w-md text-xs text-slate-500">{source.note}</div>
                      </td>
                      <td className="px-3 py-2">
                        <Badge variant={source.kind === "ats" ? "indigo" : "purple"}>{source.kind === "ats" ? "Company boards" : "Aggregator"}</Badge>
                      </td>
                      <td className="px-3 py-2 tabular-nums text-slate-600">
                        {source.boards_active}/{source.boards_total}
                        {source.boards_failing > 0 && <span className="ml-1 text-xs text-red-600">({source.boards_failing} failing)</span>}
                      </td>
                      <td className="px-3 py-2 tabular-nums text-slate-900">{source.open_jobs}</td>
                      <td className="px-3 py-2 text-slate-600">{ago(source.last_checked_at)}</td>
                      <td className="px-3 py-2 text-slate-600">{every(source.min_interval_minutes)}</td>
                      <td className="whitespace-nowrap px-3 py-2 text-right">
                        {source.api && (
                          <a href={source.api.includes("{") ? source.homepage : source.api} target="_blank" rel="noreferrer" className="mr-3 inline-flex items-center gap-1 text-xs text-brand-700 hover:text-brand-800">
                            API <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                        <button type="button" className="text-xs font-medium text-slate-600 hover:text-slate-900" onClick={() => setExpanded(expanded === source.key ? null : source.key)}>
                          {expanded === source.key ? "Hide boards" : "Boards"}
                        </button>
                      </td>
                    </tr>
                    {expanded === source.key && (
                      <tr className="border-b border-slate-100 bg-slate-50/60">
                        <td colSpan={7} className="px-3 py-3">
                          {loadingBoards || !boards ? (
                            <Spinner className="h-4 w-4" />
                          ) : boards.length === 0 ? (
                            <p className="text-xs text-slate-500">No boards yet.</p>
                          ) : (
                            <ul className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
                              {boards.map((board) => (
                                <li key={board.id} className="flex items-start justify-between gap-2 rounded-lg bg-white px-3 py-2 ring-1 ring-slate-200">
                                  <div className="min-w-0">
                                    <p className={`truncate text-sm font-medium ${board.active ? "text-slate-900" : "text-slate-400 line-through"}`}>{board.company}</p>
                                    <p className="truncate text-xs text-slate-500">
                                      {board.slug} · {board.open_jobs} open · {ago(board.last_checked_at)}
                                    </p>
                                    {board.last_error && <p className="truncate text-xs text-red-600" title={board.last_error}>{board.last_error}</p>}
                                  </div>
                                  {canManage && (
                                    <button type="button" className="shrink-0 text-xs font-medium text-brand-700 hover:text-brand-800" onClick={() => toggleBoard(board)}>
                                      {board.active ? "Turn off" : "Turn on"}
                                    </button>
                                  )}
                                </li>
                              ))}
                            </ul>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>

          {canManage && (
            <form onSubmit={addBoard} className="grid grid-cols-1 gap-3 rounded-lg bg-slate-50 p-3 md:grid-cols-[10rem_minmax(0,1fr)_minmax(0,14rem)_auto] md:items-end">
              <label className="text-xs font-medium text-slate-600">
                Add a company board
                <Select className="mt-1" value={draft.ats} onChange={(e) => setDraft({ ...draft, ats: e.target.value })}>
                  {atsSources.map((s) => (
                    <option key={s.key} value={s.key}>{s.label}</option>
                  ))}
                </Select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Board name or careers URL
                <Input className="mt-1" value={draft.slug} onChange={(e) => setDraft({ ...draft, slug: e.target.value })} placeholder={hint} required />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Company (optional)
                <Input className="mt-1" value={draft.company} onChange={(e) => setDraft({ ...draft, company: e.target.value })} placeholder="GitLab" />
              </label>
              <Button type="submit" size="sm" disabled={saving || !draft.slug.trim()}>
                <Plus className="mr-1 h-3.5 w-3.5" /> Add
              </Button>
              {message && <p className="text-xs text-slate-600 md:col-span-4">{message}</p>}
            </form>
          )}
        </div>
      )}
    </Card>
  );
}
