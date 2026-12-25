import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, CircleDashed, ExternalLink, FileDown, Loader2, Search, TriangleAlert, XCircle } from "lucide-react";
import { api, fileUrl, isFinished, type EvidenceShot, type JournalEvidenceReport, type SourceResult } from "../lib/api";
import { Card, ErrorCard, IndexBadge, ProgressBar } from "./ui";

const STATUS: Record<SourceResult["status"], [string, string]> = {
  found: ["Bulundu", "bg-emerald-100 text-emerald-800"],
  not_found: ["Yok", "bg-slate-100 text-slate-700"],
  guided: ["Sizin adımınız", "bg-amber-100 text-amber-800"],
  error: ["Hata", "bg-rose-100 text-rose-800"],
  skipped: ["Atlandı", "bg-slate-100 text-slate-500"],
};

/** Derginin tarandığı dizinlerin kanıtlarını (işaretli ekran görüntüleri + tek PDF) toplar.
 *  Makale (derginin dizini) ve atıf (atıf yapan derginin dizini) belgelerinde aynı kanıtlar kullanılır. */
export function JournalEvidencePanel() {
  const year = new Date().getFullYear();
  const [form, setForm] = useState({ issn: "", eissn: "2149-0120", title: "", data_year: String(year) });
  const run = useMutation({ mutationFn: api.journalEvidence });
  const jobId = run.data?.job_id;
  const { data: job, error: pollError } = useQuery({
    queryKey: ["journal-evidence", jobId],
    queryFn: () => api.journalEvidenceStatus(jobId!),
    enabled: !!jobId,
    refetchInterval: (q) => (isFinished(q.state.data?.state) ? false : 2000),
  });
  const busy = run.isPending || (!!jobId && !isFinished(job?.state) && !pollError);
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  return (
    <div className="space-y-4">
      <Card>
        <h2 className="text-xl font-semibold text-slate-900">Dergi dizin kanıtları</h2>
        <p className="mt-1 text-sm text-slate-600">
          Derginin hangi dizinlerde tarandığı Web of Science (Master Journal List), Scopus ve DergiPark'tan (ya da derginin kendi
          sitesinden) bulunur; kılavuzun istediği kısımlar <mark className="rounded bg-yellow-300 px-1">sarı</mark> işaretlenir ve
          tümü tek PDF'te birleştirilir. İşlem 1-3 dakika sürer; "Veri tabanı girişleri" ekranındaki gömülü tarayıcıdan izleyebilirsiniz.
        </p>
        <form
          className="mt-4 grid gap-3 sm:grid-cols-5"
          onSubmit={(e) => {
            e.preventDefault();
            run.mutate({
              issn: form.issn.trim() || undefined,
              eissn: form.eissn.trim() || undefined,
              title: form.title.trim() || undefined,
              data_year: Number(form.data_year) || undefined,
            });
          }}
        >
          <Field label="ISSN" value={form.issn} onChange={set("issn")} placeholder="1300-0527" />
          <Field label="e-ISSN" value={form.eissn} onChange={set("eissn")} placeholder="2149-0120" />
          <div className="sm:col-span-2">
            <Field label="Dergi adı (isteğe bağlı)" value={form.title} onChange={set("title")} placeholder="Journal of ..." />
          </div>
          <Field label="Veri yılı" value={form.data_year} onChange={set("data_year")} placeholder={String(year)} />
          <button
            disabled={busy || !(form.issn || form.eissn || form.title)}
            className="flex items-center justify-center gap-2 rounded-xl bg-maku-500 px-5 py-2.5 font-semibold text-white hover:bg-maku-600 disabled:opacity-50 sm:col-span-5"
          >
            {busy ? <Loader2 size={18} className="animate-spin" /> : <Search size={18} />}
            {busy ? "Kanıtlar toplanıyor..." : "Dergi kanıtlarını topla"}
          </button>
        </form>
        {busy && jobId && (
          <div className="mt-4">
            <ProgressBar percent={job?.progress ?? 0} message={job?.message ?? null} />
          </div>
        )}
      </Card>
      {(run.error || pollError) && <ErrorCard message={((run.error ?? pollError) as Error).message} />}
      {job?.state === "FAILURE" && <ErrorCard message={job.message ?? "İşlem tamamlanamadı."} />}
      {job?.report && <Report report={job.report} />}
    </div>
  );
}

function Field(props: { label: string; value: string; placeholder: string; onChange: (e: React.ChangeEvent<HTMLInputElement>) => void }) {
  return (
    <label className="block text-xs font-medium text-slate-600">
      {props.label}
      <input
        value={props.value}
        onChange={props.onChange}
        placeholder={props.placeholder}
        className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-maku-500 focus:outline-none focus:ring-2 focus:ring-maku-100"
      />
    </label>
  );
}

function Report({ report }: { report: JournalEvidenceReport }) {
  return (
    <>
      <Card>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h3 className="text-lg font-semibold text-slate-900">{report.title ?? "Dergi"}</h3>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {report.indexes.length ? report.indexes.map((i) => <IndexBadge key={i} index={i} />) : (
                <span className="text-sm text-slate-500">Dizin bulunamadı</span>
              )}
            </div>
            {report.founded_year && (
              <p className="mt-2 text-sm text-slate-600">
                İlk sayı: <b>{report.founded_year}</b> · 5 yıl kuralı:{" "}
                <b className={report.age_ok ? "text-emerald-700" : "text-rose-700"}>{report.age_ok ? "sağlanıyor" : "sağlanmıyor"}</b>
              </p>
            )}
          </div>
          {report.pdf && (
            <a
              href={fileUrl(report.pdf)}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-emerald-700"
            >
              <FileDown size={18} /> Tek PDF'i aç
            </a>
          )}
        </div>
        <div className="mt-4 rounded-xl bg-slate-50 p-4">
          <p className="text-sm font-semibold text-slate-800">
            Kılavuzun istediği dergi belgeleri {report.primary_index && <>(birincil dizin: {report.primary_index})</>}
          </p>
          <ul className="mt-2 space-y-1 text-sm">
            {report.guide_requirements.map((r) => (
              <li key={r} className="flex items-start gap-2">
                {r.startsWith("✔") ? (
                  <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-600" />
                ) : r.startsWith("✘") ? (
                  <XCircle size={16} className="mt-0.5 shrink-0 text-rose-600" />
                ) : (
                  <CircleDashed size={16} className="mt-0.5 shrink-0 text-amber-600" />
                )}
                <span className="text-slate-700">{r.slice(2)}</span>
              </li>
            ))}
          </ul>
        </div>
      </Card>
      {report.sources.map((s) => (
        <SourceCard key={s.source} source={s} />
      ))}
    </>
  );
}

function SourceCard({ source: s }: { source: SourceResult }) {
  const [label, cls] = STATUS[s.status];
  const fields = Object.entries(s.fields).filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && !v.length));
  return (
    <Card>
      <div className="flex items-center justify-between gap-2">
        <h4 className="font-semibold text-slate-900">{s.name}</h4>
        <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${cls}`}>{label}</span>
      </div>
      <p className="mt-1 text-sm text-slate-600">{s.detail}</p>
      {s.guided_instructions.length > 0 && (
        <ol className="mt-2 list-decimal space-y-0.5 rounded-lg bg-amber-50 py-2 pl-8 pr-3 text-sm text-amber-900">
          {s.guided_instructions.map((g) => <li key={g}>{g}</li>)}
        </ol>
      )}
      {fields.length > 0 && (
        <dl className="mt-3 grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[max-content_1fr]">
          {fields.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-slate-500">{k}</dt>
              <dd className="break-words text-slate-800">{Array.isArray(v) ? v.join(" · ") : String(v)}</dd>
            </div>
          ))}
        </dl>
      )}
      {s.shots.length > 0 && (
        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          {s.shots.map((sh) => <Shot key={sh.file} shot={sh} />)}
        </div>
      )}
      {(s.notes.length > 0 || s.strategy.length > 0) && (
        <details className="mt-3 text-xs text-slate-600">
          <summary className="cursor-pointer select-none font-medium">Notlar ve kullanılan stratejiler</summary>
          <ul className="mt-1 space-y-0.5 pl-4">
            {s.notes.map((n) => (
              <li key={n} className="flex gap-1">
                <TriangleAlert size={12} className="mt-0.5 shrink-0 text-amber-600" /> {n}
              </li>
            ))}
            {s.strategy.map((st) => <li key={st}>· {st}</li>)}
          </ul>
        </details>
      )}
    </Card>
  );
}

function Shot({ shot }: { shot: EvidenceShot }) {
  const missing = Object.entries(shot.highlighted).filter(([, n]) => !n).map(([t]) => t);
  return (
    <figure className="overflow-hidden rounded-xl border border-slate-200">
      <a href={fileUrl(shot.file)} target="_blank" rel="noreferrer">
        <img src={fileUrl(shot.file)} alt={shot.label} className="h-48 w-full object-cover object-top hover:opacity-90" />
      </a>
      <figcaption className="space-y-1 p-3 text-xs">
        <p className="font-semibold text-red-700">{shot.label}</p>
        <a href={shot.url} target="_blank" rel="noreferrer" className="flex items-center gap-1 break-all text-slate-500 hover:underline">
          <ExternalLink size={11} className="shrink-0" /> {shot.url}
        </a>
        {missing.length > 0 && <p className="text-amber-700">İşaretlenemedi: {missing.join(", ")}</p>}
      </figcaption>
    </figure>
  );
}
