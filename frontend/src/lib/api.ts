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
  volume: string | null;
  issue: string | null;
  pages: string | null;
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

// --- backend/app/pipeline/models.py ---
/** "Kontrol gerekli" kaydında kullanıcının düzeltmesi */
export interface ManualFix {
  work_type?: string;
  index?: string;
  volume?: string;
  issue?: string;
  pages?: string;
}

export interface ScanStatus extends JobStatus {
  created_at: string;
  error_code: string | null;
  result: { publications: PublicationRow[]; citations: CitationRow[] } | null;
}

export type ItemStatus = "pending" | "done" | "upload" | "guided" | "login" | "error";

export interface JobItem {
  id: number;
  evidence: EvidenceItem & { note: string | null };
  status: ItemStatus;
  message: string | null;
  instructions: string[];
  database: DbKey | null;
  url: string | null;
  extra_files: string[];
}

export interface JobRecord {
  key: string;
  kind: "article" | "citation" | "database_report";
  number: number;
  title: string;
  subtitle: string;
  cited: Publication | null;
  items: JobItem[];
  status: "done" | "partial" | "needs_action";
  file: string | null;
  optional: boolean;
  notes: string[];
}

export interface JobDetail extends JobStatus {
  kind: JobKind;
  author_name: string | null;
  data_year: number | null;
  created_at: string;
  error_code: string | null;
  result: { records: JobRecord[]; zip_file: string | null; notes: string[] } | null;
}

export interface JobSummary {
  job_id: string;
  kind: JobKind;
  author_name: string | null;
  data_year: number | null;
  state: string;
  message: string | null;
  created_at: string;
  record_count: number;
  done_count: number;
  zip_file: string | null;
}

export interface CaptureCheck {
  ok: boolean | null;
  missing: string[];
  detail: string;
}

export interface JournalJobStatus extends JobStatus {
  error_code: string | null;
  report: JournalEvidenceReport | null;
}

export const isFinished = (state: string | undefined) => state === "SUCCESS" || state === "FAILURE";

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

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string | null,
  ) {
    super(message);
  }
}

/** Backend'in "önce giriş yapın" yanıtı: arayüz 4. adıma döner */
export const needsLogin = (e: unknown) => e instanceof ApiError && e.code === "db_login_required";

function errorText(status: number, detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (status === 422) return "Gönderilen bilgilerde eksik ya da hatalı alan var.";
  if (status >= 500) return "Sunucu yanıt veremedi. Birkaç saniye sonra tekrar deneyin.";
  return `İstek başarısız (${status}).`;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = init?.body instanceof FormData ? undefined : { "Content-Type": "application/json" };
  let res: Response;
  try {
    res = await fetch(url, { headers, ...init });
  } catch {
    throw new ApiError("Sunucuya ulaşılamıyor. Uygulamanın çalıştığını ve bağlantınızı kontrol edin.", 0, null);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(errorText(res.status, body.detail), res.status, body.code ?? null);
  }
  return res.json();
}

const post = (body?: unknown): RequestInit => ({ method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
const itemUrl = (job: string, record: number, item: number) => `/api/jobs/${job}/records/${record}/items/${item}`;

const q = (params: Record<string, string | number>) =>
  new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();

export const api = {
  searchAuthors: (name: string) => request<AuthorCandidate[]>(`/api/authors/search?${q({ name })}`),
  years: () => request<YearOption[]>("/api/years"),
  startScan: (body: { kind: JobKind; scholar_id: string; author_name: string; data_year: number; refresh?: boolean }) =>
    request<ScanStatus>("/api/scans", post(body)),
  scan: (id: string) => request<ScanStatus>(`/api/scans/${id}`),
  evaluate: <T extends PublicationRow | CitationRow>(row: T, author_name: string, data_year: number, fix: ManualFix) =>
    request<T>("/api/evaluate", post({ ["citing" in row ? "citation" : "publication"]: row, author_name, data_year, fix })),
  createJob: (body: {
    kind: JobKind;
    scholar_id: string;
    author_name: string;
    data_year: number;
    item_ids: string[];
    scan_id: string;
    fixes: Record<string, ManualFix>;
    database_reports: boolean;
  }) => request<JobStatus>("/api/jobs", post(body)),
  job: (id: string) => request<JobDetail>(`/api/jobs/${id}`),
  jobs: () => request<JobSummary[]>("/api/jobs"),
  retryJob: (id: string) => request<JobDetail>(`/api/jobs/${id}/retry`, post()),
  finalizeRecord: (id: string, record: number) => request<JobDetail>(`/api/jobs/${id}/records/${record}/finalize`, post()),
  openItem: (id: string, record: number, item: number) => request<{ opened: string }>(`${itemUrl(id, record, item)}/open`, post()),
  captureItem: (id: string, record: number, item: number, append: boolean) =>
    request<{ job: JobDetail; check: CaptureCheck | null }>(`${itemUrl(id, record, item)}/capture`, post({ append })),
  uploadItem: (id: string, record: number, item: number, file: File, asIs: boolean) => {
    const form = new FormData();
    Object.entries({ job_id: id, record, item, as_is: asIs }).forEach(([k, v]) => form.append(k, String(v)));
    form.append("file", file);
    return request<JobDetail>("/api/uploads", { method: "POST", body: form });
  },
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
    request<JournalJobStatus>("/api/journal-evidence", post(body)),
  journalEvidenceStatus: (id: string) => request<JournalJobStatus>(`/api/journal-evidence/${id}`),
};
