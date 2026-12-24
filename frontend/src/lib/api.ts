// Backend sözleşmesi: backend/app/models/schemas.py ile birebir aynı tutulmalıdır.

export type Decision = "accepted" | "rejected" | "manual_check";

export interface AuthorCandidate {
  scholar_id: string;
  name: string;
  affiliation: string | null;
  email_domain: string | null;
  photo_url: string | null;
  cited_by_total: number | null;
  interests: string[];
}

export interface JournalInfo {
  title: string;
  issn: string | null;
  indexes: string[];
}

export interface Publication {
  id: string;
  title: string;
  authors: string[];
  year: number | null;
  online_year: number | null;
  venue: string | null;
  doi: string | null;
  work_type: string;
  journal: JournalInfo | null;
}

export interface EvidenceItem {
  order: number;
  kind: string;
  label: string;
  highlight_terms: string[];
}

export interface Evaluation {
  decision: Decision;
  reasons: string[];
  index: string;
  evidence_plan: EvidenceItem[];
}

export interface PublicationRow {
  publication: Publication;
  evaluation: Evaluation;
}

export interface CitationRow {
  citing: Publication;
  cited: Publication;
  evaluation: Evaluation;
}

export interface YearOption {
  data_year: number;
  application_year: number;
  label: string;
  recommended: boolean;
  hint: string;
}

export type JobKind = "articles" | "citations";

export interface JobStatus {
  job_id: string;
  state: string;
  progress: number;
  message: string | null;
  output_files: string[];
}

export type DbKey = "wos" | "scopus" | "dergipark" | "mjl";

export interface DbStatus {
  database: DbKey;
  name: string;
  logged_in: boolean;
  /** full: kurum aboneliği var | limited: giriş var, abonelik yok (ör. WoS free session) */
  access: "full" | "limited" | null;
  /** WoS/Scopus: atıf raporu kaynağı; DergiPark değil */
  citation_source: boolean;
  method: "auto" | "manual" | "orcid" | "institution" | null;
  checked_at: string | null;
  detail: string;
  current_url: string | null;
}

export interface DbOverview {
  novnc_url: string;
  login_required: boolean;
  mock_mode: boolean;
  browser_ready: boolean;
  databases: DbStatus[];
}

export type LoginOutcome =
  | "ok"
  | "consent_required"
  | "two_factor"
  | "credentials_required"
  | "captcha"
  | "invalid_credentials"
  | "not_supported"
  | "timeout"
  | "error";

export interface LoginResult {
  database: DbKey;
  outcome: LoginOutcome;
  detail: string;
  status: DbStatus | null;
  steps: string[];
}

export interface JournalQuery {
  issn?: string;
  eissn?: string;
  title?: string;
  dergipark_url?: string;
  homepage_url?: string;
  data_year?: number;
}

export interface EvidenceShot {
  file: string;
  label: string;
  url: string;
  evidence: string;
  highlighted: Record<string, number>;
}

export interface SourceResult {
  source: "wos" | "scopus" | "dergipark" | "trdizin" | "site";
  name: string;
  status: "found" | "not_found" | "guided" | "error" | "skipped";
  detail: string;
  fields: Record<string, string | number | string[] | null>;
  indexes: string[];
  shots: EvidenceShot[];
  notes: string[];
  strategy: string[];
  guided_instructions: string[];
}

export interface JournalEvidenceReport {
  title: string | null;
  indexes: string[];
  primary_index: string | null;
  founded_year: number | null;
  age_ok: boolean | null;
  guide_requirements: string[];
  sources: SourceResult[];
  pdf: string | null;
  folder: string | null;
}

/** Backend'in data klasöründeki kanıt dosyasının adresi */
export const fileUrl = (path: string) => `/api/files/${path.split("/").map(encodeURIComponent).join("/")}`;

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...init });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `İstek başarısız (${res.status})`);
  }
  return res.json();
}

const q = (params: Record<string, string | number>) =>
  new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();

export const api = {
  searchAuthors: (name: string) => request<AuthorCandidate[]>(`/api/authors/search?${q({ name })}`),
  years: () => request<YearOption[]>("/api/years"),
  publications: (id: string, year: number) =>
    request<PublicationRow[]>(`/api/authors/${id}/publications?${q({ year })}`),
  citations: (id: string, year: number, author_name: string) =>
    request<CitationRow[]>(`/api/authors/${id}/citations?${q({ year, author_name })}`),
  createJob: (body: { kind: JobKind; scholar_id: string; author_name: string; data_year: number; item_ids: string[] }) =>
    request<JobStatus>("/api/jobs", { method: "POST", body: JSON.stringify(body) }),
  job: (id: string) => request<JobStatus>(`/api/jobs/${id}`),
  dbOverview: () => request<DbOverview>("/api/db-session"),
  dbOpen: (db: DbKey) => request<{ opened: string }>(`/api/db-session/${db}/open`, { method: "POST" }),
  dbCheck: (db: DbKey) => request<DbStatus>(`/api/db-session/${db}/check`, { method: "POST" }),
  dbConfirm: (db: DbKey) => request<DbStatus>(`/api/db-session/${db}/confirm`, { method: "POST" }),
  dbLogout: (db: DbKey) => request<DbStatus>(`/api/db-session/${db}/logout`, { method: "POST" }),
  orcidLogin: (body: { email: string; password: string; authorize: boolean; databases?: DbKey[] }) =>
    request<{ results: LoginResult[] }>("/api/db-session/orcid-login", { method: "POST", body: JSON.stringify(body) }),
  institutionLogin: ({ db, ...body }: { db: "scopus" | "wos"; email: string; password: string }) =>
    request<LoginResult>(`/api/db-session/${db}/institution-login`, { method: "POST", body: JSON.stringify(body) }),
  journalEvidence: (body: JournalQuery) =>
    request<JournalEvidenceReport>("/api/journal-evidence", { method: "POST", body: JSON.stringify(body) }),
};
