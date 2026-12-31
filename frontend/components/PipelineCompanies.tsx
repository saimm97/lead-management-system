"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ExternalLink, Rocket } from "lucide-react";
import { api } from "@/lib/api";
import { rowLinkProps } from "@/lib/rowLink";
import { Badge, Button, Card, EmptyState, Modal, Spinner } from "@/components/ui";

export type CompanySummary = {
  key: string;
  name: string;
  jobs: number;
  best_quality: number | null;
  newest: string | null;
  families: Record<string, number>;
  sources: string[];
  is_startup: boolean;
  startup_reason: string | null;
  team_size: number | null;
  website: string | null;
  competition: "low" | "medium" | "high";
};

type CompanyPage = { items: CompanySummary[]; total: number; page: number; page_size: number };

export type CompanyJob = {
  id: number;
  title: string;
  location: string;
  posted_at: string;
  quality: number | null;
  scope: string | null;
  status: string;
  lead_id: number | null;
  url: string;
  technologies: string[];
};

const FAMILY: Record<string, string> = {
  backend: "Backend", frontend: "Frontend", full_stack: "Full-stack", mobile: "Mobile", data: "Data", ml_ai: "AI/ML",
  devops: "DevOps", qa: "QA", security: "Security", embedded: "Embedded", other: "Other",
};
const COMPETITION = {
  low: { label: "Low competition", variant: "green" as const },
  medium: { label: "Medium competition", variant: "yellow" as const },
  high: { label: "High competition", variant: "red" as const },
};

function ago(value: string | null): string {
  if (!value) return "—";
  const days = Math.floor((Date.now() - new Date(`${value.slice(0, 10)}T00:00:00`).getTime()) / 86_400_000);
  return days <= 0 ? "Today" : days === 1 ? "Yesterday" : `${days} days ago`;
}

function qualityBadge(score: number | null) {
  if (score === null) return <Badge>Not scored</Badge>;
  return <Badge variant={score >= 70 ? "green" : score >= 45 ? "yellow" : "default"}>{score >= 70 ? "High" : score >= 45 ? "Good" : "Low"} · {score}</Badge>;
}

/** One row per company for the current filters. Clicking a company opens its jobs. */
export function CompaniesView({ query, onOpen }: { query: string; onOpen: (company: { key: string; name: string }) => void }) {
  const router = useRouter();
  const [sort, setSort] = useState("quality");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<CompanyPage | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => setPage(1), [query, sort]);

  useEffect(() => {
    setLoading(true);
    api<CompanyPage>(`/ai-pipeline/companies?${query}&sort=${sort}&page=${page}&page_size=25`)
      .then(setData)
      .catch(() => setData({ items: [], total: 0, page: 1, page_size: 25 }))
      .finally(() => setLoading(false));
  }, [query, sort, page]);

  if (!data) return <div className="flex justify-center py-16"><Spinner /></div>;
  if (data.items.length === 0) return <EmptyState title="No companies match these filters" description="Widen the filters to see more companies." />;
  const pages = Math.max(1, Math.ceil(data.total / 25));

  return (
    <Card padding={false} className={loading ? "opacity-60 transition-opacity" : "transition-opacity"}>
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-3">
        <p className="text-sm text-slate-600">{data.total} compan{data.total === 1 ? "y" : "ies"} hiring for these filters</p>
        <label className="inline-flex items-center gap-2 text-sm text-slate-600">
          Sort
          <select value={sort} onChange={(e) => setSort(e.target.value)} className="select-field h-9 w-56 rounded-lg border border-slate-300 bg-white px-3 text-sm">
            <option value="quality">Best leads first</option>
            <option value="fewest">Fewest openings (less competition)</option>
            <option value="jobs">Most openings</option>
            <option value="newest">Newest posting</option>
          </select>
        </label>
      </div>
      <div className="table-scroll">
        <table className="w-full min-w-[56rem] text-left text-sm">
          <thead className="border-b border-slate-200 bg-slate-50/80 text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-5 py-3 font-medium">Company</th>
              <th className="w-24 px-4 py-3 font-medium">Open jobs</th>
              <th className="px-4 py-3 font-medium">Roles</th>
              <th className="w-32 px-4 py-3 font-medium">Best lead</th>
              <th className="w-40 px-4 py-3 font-medium">Competition</th>
              <th className="w-28 px-4 py-3 font-medium">Newest</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((company) => {
              const open = () => onOpen({ key: company.key, name: company.name });
              const link = rowLinkProps("#", { push: open });
              return (
                <tr key={company.key} {...link} onClick={(e) => { if (!(e.target as HTMLElement).closest("a,button")) open(); }}
                  className="row-link border-b border-slate-100 transition-colors last:border-0 hover:bg-slate-50">
                  <td className="px-5 py-3.5">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-slate-900">{company.name}</span>
                      {company.website && (
                        <a href={company.website} target="_blank" rel="noreferrer" className="text-slate-400 hover:text-slate-700" aria-label="Company website">
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                      )}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      {company.is_startup && (
                        <Badge variant="purple"><Rocket className="mr-1 h-3 w-3" />{company.startup_reason ?? "Startup"}</Badge>
                      )}
                      {company.team_size && !company.startup_reason?.includes("team") && <span className="text-xs text-slate-500">{company.team_size} people</span>}
                      <span className="text-xs text-slate-400">{company.sources.join(", ")}</span>
                    </div>
                  </td>
                  <td className="px-4 py-3.5 font-semibold tabular-nums text-slate-900">{company.jobs}</td>
                  <td className="px-4 py-3.5">
                    <div className="flex flex-wrap gap-1">
                      {Object.entries(company.families).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([family, count]) => (
                        <Badge key={family}>{count} {FAMILY[family] ?? family}</Badge>
                      ))}
                    </div>
                  </td>
                  <td className="px-4 py-3.5">{qualityBadge(company.best_quality)}</td>
                  <td className="px-4 py-3.5"><Badge variant={COMPETITION[company.competition].variant}>{COMPETITION[company.competition].label}</Badge></td>
                  <td className="whitespace-nowrap px-4 py-3.5 text-slate-600">{ago(company.newest)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-end gap-2 border-t border-slate-100 px-5 py-3 text-sm text-slate-500">
        <Button type="button" size="sm" variant="secondary" disabled={page <= 1 || loading} onClick={() => setPage(page - 1)}>Previous</Button>
        <span className="tabular-nums">Page {page} of {pages}</span>
        <Button type="button" size="sm" variant="secondary" disabled={page >= pages || loading} onClick={() => setPage(page + 1)}>Next</Button>
      </div>
    </Card>
  );
}

/** Pop-up listing every job a company has for the current filters. */
export function CompanyJobsModal({
  company,
  query,
  onClose,
}: {
  company: { key: string; name: string } | null;
  query: string;
  onClose: () => void;
}) {
  const router = useRouter();
  const [jobs, setJobs] = useState<CompanyJob[] | null>(null);
  const [total, setTotal] = useState(0);

  useEffect(() => {
    if (!company) return;
    setJobs(null);
    api<{ items: CompanyJob[]; total: number }>(`/ai-pipeline/jobs?${query}&company=${encodeURIComponent(company.key)}&per_company=0&page_size=50`)
      .then((data) => {
        setJobs(data.items);
        setTotal(data.total);
      })
      .catch(() => setJobs([]));
  }, [company, query]);

  return (
    <Modal open={Boolean(company)} onClose={onClose} title={company ? `${company.name} · open jobs` : ""} size="lg">
      {!jobs ? (
        <div className="flex justify-center py-10"><Spinner /></div>
      ) : jobs.length === 0 ? (
        <p className="text-sm text-slate-500">No jobs for these filters.</p>
      ) : (
        <div className="space-y-2">
          <p className="text-xs text-slate-500">{total} job{total === 1 ? "" : "s"} matching your filters. Click a job to open it.</p>
          <ul className="divide-y divide-slate-100">
            {jobs.map((job) => {
              const link = rowLinkProps(`/ai-pipeline/${job.id}`, router);
              return (
                <li key={job.id} {...link} className="row-link flex items-start justify-between gap-3 rounded-lg px-2 py-2.5 hover:bg-slate-50">
                  <div className="min-w-0">
                    <p className="font-medium text-slate-900">{job.title}</p>
                    <p className="text-xs text-slate-500">{job.location} · {ago(job.posted_at)}</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {qualityBadge(job.quality)}
                    <Link href={`/ai-pipeline/${job.id}`} className="text-xs font-medium text-brand-700 hover:underline">Open</Link>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </Modal>
  );
}
