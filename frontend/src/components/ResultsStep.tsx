import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, FileDown, Loader2, PencilLine, RefreshCw } from "lucide-react";
import {
  api,
  isFinished,
  needsLogin,
  type AuthorCandidate,
  type CitationRow,
  type Decision,
  type Evaluation,
  type JobKind,
  type ManualFix,
  type Publication,
  type PublicationRow,
  type YearOption,
} from "../lib/api";
import { JobPanel } from "./JobPanel";
import { Card, DecisionBadge, ErrorCard, INDEX_NAMES, IndexBadge, ProgressBar, Skeleton } from "./ui";

type Source = PublicationRow | CitationRow;

interface Row {
  key: string;
  title: string;
  subtitle: string;
  group: string; // atıflarda: atıf alan yayının kimliği
  groupTitle: string;
  work: Publication;
  evaluation: Evaluation;
  source: Source;
}

const venue = (p: Publication) => [p.journal?.title ?? p.venue, p.year].filter(Boolean).join(" · ");

function toRow(source: Source): Row {
  if ("citing" in source) {
    const { citing, cited, evaluation } = source;
    // Aynı çalışma birden fazla yayına atıf yapabilir: anahtar ikisini de içerir (backend: citation_key)
    return {
      key: `${cited.id}::${citing.id}`, title: citing.title, subtitle: `${citing.authors.join(", ")} — ${venue(citing)}`,
      group: cited.id, groupTitle: cited.title, work: citing, evaluation, source,
    };
  }
  const { publication: p, evaluation } = source;
  return { key: p.id, title: p.title, subtitle: venue(p), group: "", groupTitle: "", work: p, evaluation, source };
}

const canPrepare = (e: Evaluation) => e.decision !== "rejected" && e.evidence_plan.length > 0;

const FILTERS: [Decision, string, string][] = [
  ["accepted", "Kabul", "text-emerald-700"],
  ["manual_check", "Kontrol gerekli", "text-amber-700"],
  ["rejected", "Kabul edilmez", "text-rose-700"],
];

interface Props {
  author: AuthorCandidate;
  kind: JobKind;
  year: YearOption;
  onLoginNeeded: (message: string) => void;
}

export function ResultsStep({ author, kind, year, onLoginNeeded }: Props) {
  const params = { kind, scholar_id: author.scholar_id, author_name: author.name, data_year: year.data_year };
  const qc = useQueryClient();
  const [refresh, setRefresh] = useState(0); // "Yeniden tara": her artışta yeni tarama
  const started = useQuery({
    queryKey: ["scan-start", kind, author.scholar_id, year.data_year, refresh],
    queryFn: () => api.startScan({ ...params, refresh: refresh > 0 }),
    staleTime: Infinity,
    retry: false,
  });
  const scanId = started.data?.job_id;
  const polled = useQuery({
    queryKey: ["scan", scanId],
    queryFn: () => api.scan(scanId!),
    enabled: !!scanId,
    staleTime: Infinity,
    refetchInterval: (q) => (isFinished(q.state.data?.state) ? false : 1500),
  });
  const scan = polled.data ?? started.data;

  const [fixes, setFixes] = useState<Record<string, ManualFix>>({});
  const [fixedRows, setFixedRows] = useState<Record<string, Row>>({});
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<Decision | null>(null);
  const [databaseReports, setDatabaseReports] = useState(true);

  const scanned = useMemo(
    () => (scan?.result ? [...scan.result.publications, ...scan.result.citations].map(toRow) : null),
    [scan?.result],
  );
  const rows = useMemo(() => scanned?.map((r) => fixedRows[r.key] ?? r), [scanned, fixedRows]);
  useEffect(() => {
    setFixes({});
    setFixedRows({});
    setSelected(new Set(scanned?.filter((r) => r.evaluation.decision === "accepted").map((r) => r.key)));
  }, [scanned]);

  const job = useMutation({
    mutationFn: () =>
      api.createJob({
        ...params, item_ids: [...selected], scan_id: scanId!, database_reports: databaseReports,
        fixes: Object.fromEntries(Object.entries(fixes).filter(([k]) => selected.has(k))),
      }),
  });

  const failure = started.error ?? polled.error ?? job.error;
  const loginMessage = needsLogin(failure)
    ? (failure as Error).message
    : scan?.error_code === "db_login_required"
      ? scan.message
      : null;
  useEffect(() => {
    if (!loginMessage) return;
    qc.removeQueries({ queryKey: ["scan-start"] }); // girişten sonra başarısız tarama yeniden kullanılmasın
    onLoginNeeded(loginMessage);
  }, [loginMessage, onLoginNeeded, qc]);

  const rescan = () => {
    job.reset();
    setRefresh((n) => n + 1);
  };

  if (started.error || polled.error)
    return <ErrorCard message={((started.error ?? polled.error) as Error).message} onRetry={rescan} />;
  if (scan?.state === "FAILURE") return <ErrorCard message={scan.message ?? "Tarama tamamlanamadı."} onRetry={rescan} />;
  if (!rows)
    return (
      <div className="space-y-4">
        <Card>
          <ProgressBar percent={scan?.progress ?? 0} message={scan?.message ?? "Tarama başlatılıyor"} />
          <p className="mt-3 text-xs text-slate-500">
            İlk taramada her dergi 1-3 dakika sürebilir. Sayfayı kapatabilirsiniz; tarama arka planda sürer.
          </p>
        </Card>
        <Skeleton rows={4} />
      </div>
    );
  if (!rows.length)
    return (
      <Card>
        <p className="font-medium text-slate-900">
          {year.data_year} yılına ait {kind === "articles" ? "yayın" : "atıf"} bulunamadı.
        </p>
        <p className="mt-1 text-sm text-slate-600">
          Geri dönüp diğer yılı seçebilir ya da Google Scholar profilinizi güncelledikten sonra yeniden tarayabilirsiniz.
        </p>
        <RescanButton onClick={rescan} />
      </Card>
    );

  const visible = filter ? rows.filter((r) => r.evaluation.decision === filter) : rows;
  const groups = [...new Map(visible.map((r) => [r.group, r.groupTitle]))];
  const toggle = (key: string) =>
    setSelected((old) => {
      const next = new Set(old);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  const applyFix = (row: Row, fix: ManualFix, source: Source) => {
    const fixed = { ...toRow(source), key: row.key };
    setFixes((f) => ({ ...f, [row.key]: fix }));
    setFixedRows((r) => ({ ...r, [row.key]: fixed }));
    setSelected((old) => {
      const next = new Set(old);
      if (fixed.evaluation.decision === "accepted") next.add(row.key);
      else next.delete(row.key);
      return next;
    });
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 gap-2 sm:gap-3">
        {FILTERS.map(([decision, label, cls]) => (
          <button
            key={decision}
            aria-pressed={filter === decision}
            onClick={() => setFilter(filter === decision ? null : decision)}
            className={`rounded-2xl border bg-white p-3 text-center shadow-sm sm:p-4 ${filter === decision ? "border-maku-500 ring-2 ring-maku-100" : "border-slate-200 hover:border-maku-500"}`}
          >
            <div className={`text-2xl font-bold ${cls}`}>{rows.filter((r) => r.evaluation.decision === decision).length}</div>
            <div className="text-xs text-slate-600">{label}</div>
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-slate-600">
        <span>{filter ? "Süzülmüş liste. Tümünü görmek için aynı kutuya tekrar basın." : "Süzmek için yukarıdaki kutulara basın."}</span>
        <RescanButton onClick={rescan} />
      </div>

      {!visible.length && <Card className="text-sm text-slate-600">Bu durumda kayıt yok.</Card>}
      {groups.map(([group, title]) => (
        <Card key={group} padded={false} className="overflow-hidden">
          {title && (
            <div className="border-b border-slate-100 px-4 py-3 text-sm sm:px-5">
              <span className="text-slate-500">Atıf alan yayınınız: </span>
              <span className="font-medium text-slate-900">{title}</span>
            </div>
          )}
          <ul className="divide-y divide-slate-100">
            {visible.filter((r) => r.group === group).map((r) => (
              <ResultRow
                key={r.key}
                row={r}
                original={scanned!.find((s) => s.key === r.key)!}
                checked={selected.has(r.key)}
                onToggle={() => toggle(r.key)}
                evaluate={(source, fix) => api.evaluate(source, author.name, year.data_year, fix)}
                onFixed={(fix, source) => applyFix(r, fix, source)}
              />
            ))}
          </ul>
        </Card>
      ))}

      <Card className="flex flex-col items-start gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="text-sm text-slate-600">
          <p>
            <b>{selected.size}</b> kayıt seçili. Her kayıt kılavuz sırasıyla tek PDF olur.
          </p>
          {kind === "citations" && (
            <label className="mt-2 flex items-start gap-2">
              <input type="checkbox" className="mt-0.5 accent-maku-500" checked={databaseReports} onChange={(e) => setDatabaseReports(e.target.checked)} />
              <span>Kurum erişimli WoS/Scopus oturumu açıksa atıf listesini de kullan (listede görülen atıflar için ayrı belge gerekmez)</span>
            </label>
          )}
        </div>
        <button
          disabled={!selected.size || job.isPending}
          onClick={() => job.mutate()}
          className="flex shrink-0 items-center gap-2 rounded-xl bg-maku-500 px-5 py-3 font-semibold text-white hover:bg-maku-600 disabled:opacity-50"
        >
          {job.isPending ? <Loader2 size={18} className="animate-spin" /> : <FileDown size={18} />} Belgeleri hazırla
        </button>
      </Card>
      {job.error && <ErrorCard message={(job.error as Error).message} />}
      {job.data && <JobPanel key={job.data.job_id} jobId={job.data.job_id} onLoginNeeded={onLoginNeeded} />}
    </div>
  );
}

function RescanButton({ onClick }: { onClick: () => void }) {
  return (
    <button onClick={onClick} className="mt-2 flex items-center gap-1.5 rounded-lg px-2 py-1 text-sm font-medium text-maku-600 hover:bg-maku-50 sm:mt-0">
      <RefreshCw size={14} /> Yeniden tara
    </button>
  );
}

interface RowProps {
  row: Row;
  original: Row;
  checked: boolean;
  onToggle: () => void;
  evaluate: (source: Source, fix: ManualFix) => Promise<Source>;
  onFixed: (fix: ManualFix, source: Source) => void;
}

function ResultRow({ row, original, checked, onToggle, evaluate, onFixed }: RowProps) {
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const { evaluation: ev } = row;
  const ready = canPrepare(ev);
  const fixable = original.evaluation.decision === "manual_check";
  return (
    <li className="px-4 py-4 sm:px-5">
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          aria-label={`Seç: ${row.title}`}
          className="mt-1 h-4 w-4 shrink-0 accent-maku-500"
          checked={checked}
          disabled={!ready}
          onChange={onToggle}
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="break-words font-medium text-slate-900">{row.title}</span>
            <IndexBadge index={ev.index} />
            <span className="sm:hidden"><DecisionBadge decision={ev.decision} /></span>
          </div>
          <div className="mt-0.5 break-words text-sm text-slate-500">{row.subtitle}</div>
          {ev.reasons.map((r) => (
            <div key={r} className="mt-1 text-sm text-slate-700">• {r}</div>
          ))}
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
            {ev.evidence_plan.length > 0 && (
              <button aria-expanded={open} onClick={() => setOpen(!open)} className="flex items-center gap-1 text-sm font-medium text-maku-600">
                Hazırlanacak belgeler ({ev.evidence_plan.length}) <ChevronDown size={16} className={open ? "rotate-180" : ""} />
              </button>
            )}
            {fixable && (
              <button aria-expanded={editing} onClick={() => setEditing(!editing)} className="flex items-center gap-1 text-sm font-medium text-amber-800">
                <PencilLine size={14} /> Tür ve dizini düzelt
              </button>
            )}
          </div>
          {editing && (
            <FixForm
              work={row.work}
              submit={(fix) => evaluate(original.source, fix)}
              onDone={(fix, source) => {
                onFixed(fix, source);
                setEditing(false);
              }}
            />
          )}
          {open && (
            <ol className="mt-2 space-y-1 rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
              {ev.evidence_plan.map((e) => (
                <li key={e.order}>
                  <b>{e.order}.</b> {e.label}
                </li>
              ))}
            </ol>
          )}
        </div>
        <span className="hidden sm:block"><DecisionBadge decision={ev.decision} /></span>
      </div>
    </li>
  );
}

const WORK_TYPES: Record<string, string> = {
  journal_article: "Dergi makalesi",
  review: "Derleme",
  proceedings: "Bildiri",
  book: "Kitap",
  book_chapter: "Kitap bölümü",
  thesis: "Tez",
  preprint: "Ön baskı",
  other: "Diğer",
};
const fieldCls = "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-maku-500 focus:outline-none focus:ring-2 focus:ring-maku-100";

/** Kararı kullanıcı vermez: düzeltilen bilgiyle kılavuz kuralları sunucuda yeniden çalışır. */
function FixForm({ work, submit, onDone }: {
  work: Publication;
  submit: (fix: ManualFix) => Promise<Source>;
  onDone: (fix: ManualFix, source: Source) => void;
}) {
  const [fix, setFix] = useState<Required<ManualFix>>({
    work_type: work.work_type === "unknown" ? "" : work.work_type,
    index: work.journal?.indexes[0] ?? "",
    volume: work.volume ?? "",
    issue: work.issue ?? "",
    pages: work.pages ?? "",
  });
  const save = useMutation({
    mutationFn: async () => {
      const clean = Object.fromEntries(Object.entries(fix).filter(([, v]) => v.trim())) as ManualFix;
      return { clean, source: await submit(clean) };
    },
    onSuccess: ({ clean, source }) => onDone(clean, source),
  });
  const set = (k: keyof ManualFix) => (e: { target: { value: string } }) => setFix({ ...fix, [k]: e.target.value });
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      className="mt-3 rounded-lg border border-amber-200 bg-amber-50/50 p-3"
    >
      <div className="grid gap-3 text-xs font-medium text-slate-600 sm:grid-cols-2">
        <label>
          Çalışmanın türü
          <select className={fieldCls} value={fix.work_type} onChange={set("work_type")}>
            <option value="">Seçin</option>
            {Object.entries(WORK_TYPES).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
          </select>
        </label>
        <label>
          Derginin dizini
          <select className={fieldCls} value={fix.index} onChange={set("index")}>
            <option value="">Seçin</option>
            {Object.entries(INDEX_NAMES).filter(([v]) => v !== "INTERNATIONAL_BOOK").map(([v, t]) => <option key={v} value={v}>{t}</option>)}
          </select>
        </label>
      </div>
      <div className="mt-3 grid grid-cols-3 gap-3 text-xs font-medium text-slate-600">
        <label>Cilt<input className={fieldCls} value={fix.volume} onChange={set("volume")} /></label>
        <label>Sayı<input className={fieldCls} value={fix.issue} onChange={set("issue")} /></label>
        <label>Sayfa<input className={fieldCls} value={fix.pages} onChange={set("pages")} /></label>
      </div>
      <button disabled={save.isPending} className="mt-3 rounded-lg bg-maku-500 px-4 py-2 text-sm font-semibold text-white hover:bg-maku-600 disabled:opacity-50">
        Kararı yeniden hesapla
      </button>
      {save.error && <p role="alert" className="mt-2 text-sm text-rose-700">{(save.error as Error).message}</p>}
    </form>
  );
}
