"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { ExternalLink, Search, X } from "lucide-react";
import { rowLinkProps } from "@/lib/rowLink";
import { api } from "@/lib/api";
import { PageHeader } from "@/components/PageHeader";
import { RefreshPipelineButton } from "@/components/RefreshPipelineButton";
import { PipelineSource, PipelineSources } from "@/components/PipelineSources";
import { PipelineHealth } from "@/components/PipelineHealth";
import { JSearchButton } from "@/components/JSearchButton";
import { BrightDataButton } from "@/components/BrightDataButton";
import { CompaniesView, CompanyJobsModal } from "@/components/PipelineCompanies";
import { SearchableSelect } from "@/components/SearchableSelect";
import { Badge, Button, Card, EmptyState, FormField, Input, Select, Spinner } from "@/components/ui";

type PipelineJob = {
  id: number;
  company: string;
  title: string;
  source: string;
  url: string;
  posted_at: string;
  expires_at: string | null;
  technologies: string[];
  location: string;
  countries: string[];
  excerpt: string;
  status: string;
  lead_id: number | null;
  score: number | null;
  scope: string | null;
  salary: string | null;
  ats: string | null;
  role_family: string | null;
  role_level: string | null;
  quality: number | null;
  quality_notes: string[];
  company_key: string | null;
  publisher: string | null;
  applicants: number | null;
  company_open_jobs: number;
};

type JobPage = {
  items: PipelineJob[];
  total: number;
  companies: number;
  page: number;
  page_size: number;
};

type AcceptResult = {
  job_id: number;
  lead_id: number;
  created: boolean;
};

type Filters = {
  q: string;
  source: string;
  tech: string;
  scope: string;
  roleFamily: string;
  roleLevel: string;
  minQuality: string;
  sort: string;
  company: string;
  perCompany: boolean;
  postedWithin: string;
  includeExpired: boolean;
};

const SCOPE_LABELS: Record<string, string> = {
  us: "US only",
  us_canada: "US + Canada",
  americas: "Americas",
  worldwide: "Worldwide",
  remote_unspecified: "Remote, location not stated",
  europe_us: "Europe + US",
};

function qualityBand(score: number | null): { label: string; variant: "green" | "yellow" | "default" } {
  if (score === null) return { label: "Not scored", variant: "default" };
  if (score >= 70) return { label: `High · ${score}`, variant: "green" };
  if (score >= 45) return { label: `Good · ${score}`, variant: "yellow" };
  return { label: `Low · ${score}`, variant: "default" };
}

const EMPTY_FILTERS: Filters = {
  q: "",
  source: "",
  tech: "",
  scope: "",
  roleFamily: "",
  roleLevel: "",
  minQuality: "45",
  sort: "quality",
  company: "",
  perCompany: true,
  postedWithin: "30",
  includeExpired: false,
};
const PER_COMPANY = 3;

function showDate(value: string | null): string {
  if (!value) return "—";
  return value.slice(0, 10);
}

function postedAgo(value: string): string {
  const days = Math.floor((Date.now() - new Date(`${value.slice(0, 10)}T00:00:00`).getTime()) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return `${days} days ago`;
  const weeks = Math.round(days / 7);
  return weeks === 1 ? "1 week ago" : `${weeks} weeks ago`;
}

function activeFilterCount(filters: Filters): number {
  return [
    filters.q.trim(),
    filters.source,
    filters.tech.trim(),
    filters.scope,
    filters.roleFamily,
    filters.roleLevel,
    filters.minQuality !== EMPTY_FILTERS.minQuality ? filters.minQuality || "all" : "",
    filters.company,
    filters.postedWithin !== EMPTY_FILTERS.postedWithin ? filters.postedWithin : "",
    filters.includeExpired ? "yes" : "",
  ].filter(Boolean).length;
}

function statusVariant(status: string): "blue" | "green" | "default" {
  if (status === "accepted") return "green";
  if (status === "new") return "blue";
  return "default";
}

/** The filters shared by the job list, the companies view and the company pop-up. */
function filterParams(filters: Filters): string {
  const params = new URLSearchParams();
  if (filters.q.trim()) params.set("q", filters.q.trim());
  if (filters.source.trim()) params.set("source", filters.source.trim());
  if (filters.tech.trim()) params.set("tech", filters.tech.trim());
  if (filters.scope) params.set("scope", filters.scope);
  if (filters.roleFamily) params.set("role_family", filters.roleFamily);
  if (filters.roleLevel) params.set("role_level", filters.roleLevel);
  if (filters.minQuality) params.set("min_quality", filters.minQuality);
  if (filters.postedWithin) params.set("posted_within_days", filters.postedWithin);
  if (filters.includeExpired) params.set("include_expired", "true");
  return params.toString();
}

function queryString(filters: Filters, page: number): string {
  const params = new URLSearchParams(filterParams(filters));
  params.set("sort", filters.sort);
  if (filters.company) params.set("company", filters.company);
  if (filters.perCompany && !filters.company) params.set("per_company", String(PER_COMPANY));
  params.set("page", String(page));
  params.set("page_size", "20");
  return `/ai-pipeline/jobs?${params.toString()}`;
}

export default function AiPipelinePage() {
  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<Filters>(EMPTY_FILTERS);
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<JobPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [acceptingId, setAcceptingId] = useState<number | null>(null);
  const router = useRouter();
  const [options, setOptions] = useState<{ role_families: Record<string, string>; role_levels: Record<string, string> }>({
    role_families: {},
    role_levels: {},
  });
  const [sources, setSources] = useState<PipelineSource[]>([]);
  const [canManage, setCanManage] = useState(false);
  const [healthKey, setHealthKey] = useState(0);
  const [groupByCompany, setGroupByCompany] = useState(false);
  const [openCompany, setOpenCompany] = useState<{ key: string; name: string } | null>(null);
  const [companyOptions, setCompanyOptions] = useState<{ value: string; label: string; hint?: string }[]>([]);

  const loadCompanyOptions = useCallback(() => {
    api<{ items: { key: string; name: string; jobs: number }[] }>("/ai-pipeline/companies?sort=jobs&page_size=500&min_quality=0")
      .then((data) => setCompanyOptions(data.items.map((c) => ({ value: c.key, label: c.name, hint: `${c.jobs} open` }))))
      .catch(() => setCompanyOptions([]));
  }, []);

  const loadSources = useCallback(() => {
    api<PipelineSource[]>("/ai-pipeline/sources")
      .then(setSources)
      .catch(() => setSources([]));
  }, []);

  const load = useCallback((filters: Filters, nextPage: number) => {
    setLoading(true);
    setError("");
    api<JobPage>(queryString(filters, nextPage))
      .then((data) => {
        setResult(data);
        setApplied(filters);
        setPage(nextPage);
      })
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "Could not load jobs");
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load(EMPTY_FILTERS, 1);
    api<typeof options>("/ai-pipeline/filter-options")
      .then(setOptions)
      .catch(() => undefined);
    loadSources();
    loadCompanyOptions();
    api<{ can_refresh: boolean }>("/ai-pipeline/refresh/status")
      .then((data) => setCanManage(data.can_refresh))
      .catch(() => setCanManage(false));
  }, [load, loadSources, loadCompanyOptions]);

  const reloadAfterRefresh = useCallback(() => {
    load(applied, 1);
    loadSources();
    loadCompanyOptions();
    setHealthKey((key) => key + 1);
  }, [load, applied, loadSources, loadCompanyOptions]);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    load(draft, 1);
  };

  // Dropdowns and the checkbox apply at once; the text boxes apply on Enter or "Search".
  const choose = (patch: Partial<Filters>) => {
    const next = { ...draft, ...patch };
    setDraft(next);
    load(next, 1);
  };

  const clearFilters = () => {
    setDraft(EMPTY_FILTERS);
    load(EMPTY_FILTERS, 1);
  };

  const accept = async (job: PipelineJob) => {
    setAcceptingId(job.id);
    setError("");
    try {
      const accepted = await api<AcceptResult>(`/ai-pipeline/jobs/${job.id}/accept`, { method: "POST" });
      setResult((current) =>
        current
          ? {
              ...current,
              items: current.items.map((item) =>
                item.id === job.id ? { ...item, status: "accepted", lead_id: accepted.lead_id } : item
              ),
            }
          : current
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not accept this job");
    } finally {
      setAcceptingId(null);
    }
  };

  const total = result?.total ?? 0;
  const hasScores = Boolean(result?.items.some((job) => job.score !== null));
  const pageCount = Math.max(1, Math.ceil(total / 20));

  const filterCount = activeFilterCount(applied);

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Pipeline"
        description="Fresh remote software jobs open to US candidates, collected every hour from company job boards and remote-job sites. Click a job to see its details, or accept it straight into Leads."
        actions={
          <div className="flex flex-wrap items-start justify-end gap-3">
            <BrightDataButton canUse={canManage} onFetched={reloadAfterRefresh} />
            <JSearchButton canUse={canManage} onFetched={reloadAfterRefresh} />
            <RefreshPipelineButton onFinished={reloadAfterRefresh} />
          </div>
        }
      />

      <Card className="space-y-4">
        <form onSubmit={onSubmit} className="flex flex-col gap-3 sm:flex-row">
          <div className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <Input
              value={draft.q}
              onChange={(event) => setDraft({ ...draft, q: event.target.value })}
              placeholder="Search jobs, e.g. Python backend, React, MERN"
              className="pl-9"
              aria-label="Search jobs"
            />
          </div>
          <div className="relative sm:w-56">
            <Input
              value={draft.tech}
              onChange={(event) => setDraft({ ...draft, tech: event.target.value })}
              placeholder="Technology, e.g. Django"
              aria-label="Technology"
            />
          </div>
          <Button type="submit" disabled={loading} className="h-10 sm:w-28">
            {loading ? <Spinner className="h-4 w-4 border-2 border-white border-t-transparent" /> : "Search"}
          </Button>
        </form>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
          <FormField label="Who can apply">
            <Select value={draft.scope} onChange={(event) => choose({ scope: event.target.value })}>
              <option value="">Anyone in the US</option>
              <option value="us">US residents only</option>
              <option value="us,us_canada,americas">US, Canada or the Americas</option>
              <option value="worldwide">Worldwide (says so explicitly)</option>
              <option value="remote_unspecified">Remote, location not stated</option>
              <option value="europe_us">Europe and the US</option>
            </Select>
          </FormField>
          <FormField label="Role">
            <Select value={draft.roleFamily} onChange={(event) => choose({ roleFamily: event.target.value })}>
              <option value="">All roles</option>
              {Object.entries(options.role_families).map(([key, label]) => (
                <option key={key} value={key}>{label}</option>
              ))}
            </Select>
          </FormField>
          <FormField label="Level">
            <Select value={draft.roleLevel} onChange={(event) => choose({ roleLevel: event.target.value })}>
              <option value="">All levels</option>
              <option value="senior,lead">Senior and above</option>
              <option value="mid,senior">Mid-level and senior</option>
              {Object.entries(options.role_levels)
                .filter(([key]) => key !== "intern" && key !== "executive")
                .map(([key, label]) => (
                  <option key={key} value={key}>{label}</option>
                ))}
            </Select>
          </FormField>
          <FormField label="Source">
            <Select value={draft.source} onChange={(event) => choose({ source: event.target.value })}>
              <option value="">All sources</option>
              {sources.filter((source) => source.open_jobs > 0).map((source) => (
                <option key={source.key} value={source.label}>
                  {source.label} ({source.open_jobs})
                </option>
              ))}
            </Select>
          </FormField>
          <FormField label="Posted">
            <Select value={draft.postedWithin} onChange={(event) => choose({ postedWithin: event.target.value })}>
              <option value="1">In the last 24 hours</option>
              <option value="3">In the last 3 days</option>
              <option value="7">In the last week</option>
              <option value="14">In the last 2 weeks</option>
              <option value="30">In the last month</option>
            </Select>
          </FormField>
          <FormField label="Lead quality">
            <Select value={draft.minQuality} onChange={(event) => choose({ minQuality: event.target.value })}>
              <option value="70">High only</option>
              <option value="45">Good and above</option>
              <option value="">All jobs</option>
            </Select>
          </FormField>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <div className="w-64">
              <SearchableSelect
                value={draft.company}
                onChange={(value) => choose({ company: value })}
                options={companyOptions}
                placeholder="All companies"
                searchPlaceholder="Find a company…"
              />
            </div>
            <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-slate-600">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                checked={groupByCompany}
                onChange={(event) => setGroupByCompany(event.target.checked)}
              />
              Group by company
            </label>
            {!groupByCompany && !draft.company && (
              <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-slate-600" title="Stops one company with many openings from filling the list">
                <input
                  type="checkbox"
                  className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                  checked={draft.perCompany}
                  onChange={(event) => choose({ perCompany: event.target.checked })}
                />
                Max {PER_COMPANY} jobs per company
              </label>
            )}
            <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-slate-600">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                checked={draft.includeExpired}
                onChange={(event) => choose({ includeExpired: event.target.checked })}
              />
              Show closed jobs too
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-2 text-sm text-slate-600">
              Sort
              <Select value={draft.sort} onChange={(event) => choose({ sort: event.target.value })} className="h-9 w-44">
                <option value="quality">Best leads first</option>
                <option value="newest">Newest first</option>
              </Select>
            </label>
          {filterCount > 0 && (
            <button type="button" onClick={clearFilters} className="inline-flex items-center gap-1 text-sm font-medium text-slate-500 hover:text-slate-800">
              <X className="h-4 w-4" /> Clear {filterCount} filter{filterCount === 1 ? "" : "s"}
            </button>
          )}
          </div>
        </div>
      </Card>

      {sources.length > 0 && <PipelineSources sources={sources} canManage={canManage} onChanged={loadSources} />}
      <PipelineHealth refreshKey={healthKey} />

      {error && <div className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700 ring-1 ring-red-200">{error}</div>}

      <CompanyJobsModal company={openCompany} query={filterParams(applied)} onClose={() => setOpenCompany(null)} />

      {groupByCompany ? (
        <CompaniesView query={filterParams(applied)} onOpen={setOpenCompany} />
      ) : loading && !result ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : !result ? null : result.items.length === 0 ? (
        <EmptyState
          title="No jobs match these filters"
          description="Try a wider date range or clear a filter."
          action={filterCount > 0 ? <Button variant="secondary" onClick={clearFilters}>Clear filters</Button> : undefined}
        />
      ) : (
        <Card padding={false} className={loading ? "opacity-60 transition-opacity" : "transition-opacity"}>
          <div className="table-scroll">
            <table className="w-full min-w-[62rem] text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50/80 text-xs uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-3 font-medium">Job</th>
                  <th className="w-32 px-4 py-3 font-medium">Lead quality</th>
                  <th className="w-40 px-4 py-3 font-medium">Source</th>
                  <th className="w-32 px-4 py-3 font-medium">Posted</th>
                  <th className="w-64 px-4 py-3 font-medium">Tech stack</th>
                  {hasScores && <th className="w-16 px-4 py-3 font-medium">Match</th>}
                  <th className="w-44 px-5 py-3 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody>
                {result.items.map((job) => {
                  const link = rowLinkProps(`/ai-pipeline/${job.id}`, router);
                  return (
                    <tr key={job.id} {...link} className={`${link.className} border-b border-slate-100 transition-colors last:border-0 hover:bg-slate-50`}>
                      <td className="px-5 py-3.5">
                        <p className="font-medium text-slate-900" title={job.title}>{job.title}</p>
                        <p className="mt-0.5 truncate text-xs text-slate-500">
                          {job.company}
                          {job.location ? ` · ${job.location}` : ""}
                        </p>
                        {job.company_open_jobs > 1 && job.company_key && (
                          <button
                            type="button"
                            className="mt-0.5 text-xs font-medium text-brand-700 hover:underline"
                            onClick={() => setOpenCompany({ key: job.company_key as string, name: job.company })}
                          >
                            {applied.perCompany && !applied.company && job.company_open_jobs > PER_COMPANY
                              ? `+${job.company_open_jobs - PER_COMPANY} more at ${job.company}`
                              : `All ${job.company_open_jobs} jobs at ${job.company}`}
                          </button>
                        )}
                        {(job.scope || job.salary || job.status !== "new") && (
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {job.scope && <Badge variant="indigo">{SCOPE_LABELS[job.scope] ?? job.scope}</Badge>}
                            {job.salary && <Badge variant="green">{job.salary}</Badge>}
                            {job.status !== "new" && <Badge variant={statusVariant(job.status)}>{job.status}</Badge>}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3.5" title={job.quality_notes.join("\n")}>
                        <Badge variant={qualityBand(job.quality).variant}>{qualityBand(job.quality).label}</Badge>
                      </td>
                      <td className="px-4 py-3.5 text-slate-600">
                        {job.source}
                        {job.publisher && <span className="block text-xs text-slate-400">via {job.publisher}</span>}
                        {job.applicants != null && (
                          <span className={`block text-xs ${job.applicants <= 25 ? "text-emerald-600" : job.applicants >= 100 ? "text-amber-600" : "text-slate-400"}`}>
                            {job.applicants} applicants
                          </span>
                        )}
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 text-slate-600" title={showDate(job.posted_at)}>
                        {postedAgo(job.posted_at)}
                      </td>
                      <td className="px-4 py-3.5">
                        <div className="flex flex-wrap gap-1">
                          {job.technologies.slice(0, 3).map((tech) => (
                            <Badge key={tech}>{tech}</Badge>
                          ))}
                          {job.technologies.length > 3 && <span className="text-xs text-slate-400">+{job.technologies.length - 3}</span>}
                          {job.technologies.length === 0 && <span className="text-xs text-slate-400">Not listed</span>}
                        </div>
                      </td>
                      {hasScores && <td className="px-4 py-3.5 tabular-nums text-slate-600">{job.score === null ? "—" : job.score.toFixed(2)}</td>}
                      <td className="px-5 py-3.5">
                        <div className="flex items-center justify-end gap-2">
                          <a
                            href={job.url}
                            target="_blank"
                            rel="noreferrer"
                            className="rounded-lg p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                            title="Open the original posting"
                            aria-label="Open the original posting"
                          >
                            <ExternalLink className="h-4 w-4" />
                          </a>
                          {job.lead_id ? (
                            <Button type="button" size="sm" variant="secondary" onClick={() => router.push(`/leads/${job.lead_id}`)}>
                              Open lead
                            </Button>
                          ) : (
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              disabled={job.status !== "new" || acceptingId === job.id}
                              onClick={() => accept(job)}
                            >
                              {acceptingId === job.id ? "Saving…" : "Accept"}
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-5 py-3 text-sm text-slate-500">
            <span>
              {total} job{total === 1 ? "" : "s"} from {result.companies} compan{result.companies === 1 ? "y" : "ies"}
              {applied.q.trim() && hasScores ? " · best match first" : applied.sort === "newest" ? " · newest first" : " · best leads first"}
            </span>
            <div className="flex items-center gap-2">
              <Button type="button" size="sm" variant="secondary" disabled={page <= 1 || loading} onClick={() => load(applied, page - 1)}>
                Previous
              </Button>
              <span className="tabular-nums">
                Page {page} of {pageCount}
              </span>
              <Button type="button" size="sm" variant="secondary" disabled={page >= pageCount || loading} onClick={() => load(applied, page + 1)}>
                Next
              </Button>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
}
