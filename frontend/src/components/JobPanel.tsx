import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, Download, Eye, FileArchive, FileUp, Loader2, MonitorSmartphone, RefreshCw, X } from "lucide-react";
import { api, fileUrl, isFinished, type CaptureCheck, type JobDetail, type JobItem, type JobRecord } from "../lib/api";
import { EmbeddedBrowser } from "./EmbeddedBrowser";
import { Card, ErrorCard, ProgressBar } from "./ui";

/** Belge hazırlama işinin ilerlemesi, PDF'leri ve kullanıcının tamamlayacağı belgeler. */
export function JobPanel({ jobId, onLoginNeeded }: { jobId: string; onLoginNeeded?: (message: string) => void }) {
  const qc = useQueryClient();
  const { data: job, error, refetch } = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.job(jobId),
    refetchInterval: (q) => (isFinished(q.state.data?.state) ? false : 1500),
  });
  const update = (next: JobDetail) => {
    qc.setQueryData(["job", jobId], next);
    qc.invalidateQueries({ queryKey: ["jobs"] });
  };
  const retry = useMutation({ mutationFn: () => api.retryJob(jobId), onSuccess: update });
  const [preview, setPreview] = useState<{ file: string; title: string } | null>(null);
  const finished = isFinished(job?.state);
  useEffect(() => {
    if (finished) qc.invalidateQueries({ queryKey: ["jobs"] });
  }, [finished, qc]);

  if (error) return <ErrorCard message={(error as Error).message} onRetry={() => refetch()} />;
  if (!job) return <Card><ProgressBar percent={0} message="Başlatılıyor" /></Card>;

  const records = job.result?.records ?? [];
  const waiting = finished ? records.filter((r) => r.status === "needs_action") : [];
  const retryable = waiting.some((r) => r.items.some((i) => i.status === "error" || i.status === "login"));
  const ready = records.filter((r) => r.file);
  const failed = job.state === "FAILURE";

  return (
    <section aria-label="Hazırlanan belgeler" className="space-y-4">
      <Card>
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="text-lg font-semibold text-slate-900">
            {failed ? "İşlem durdu" : finished ? "Belgeler hazırlandı" : "Belgeler hazırlanıyor"}
          </h2>
          {job.result?.zip_file && finished && (
            <a href={fileUrl(job.result.zip_file)} className="flex items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 font-semibold text-white hover:bg-emerald-700">
              <FileArchive size={18} /> Tümünü indir (ZIP)
            </a>
          )}
        </div>
        <ProgressBar percent={job.progress} message={job.message} failed={failed} />
        {failed && job.error_code === "db_login_required" && onLoginNeeded && (
          <button onClick={() => onLoginNeeded(job.message ?? "Tekrar giriş yapın.")} className="mt-3 rounded-lg bg-maku-500 px-4 py-2 text-sm font-semibold text-white">
            Giriş adımına dön
          </button>
        )}
        {job.result?.notes.map((n) => <p key={n} className="mt-3 text-sm text-slate-600">{n}</p>)}
        {ready.length > 0 && (
          <ul className="mt-4 divide-y divide-slate-100 border-t border-slate-100">
            {ready.map((r) => <ReadyRow key={r.number} jobId={jobId} record={r} editable={finished} onUpdate={update} onPreview={() => setPreview({ file: r.file!, title: r.title })} />)}
          </ul>
        )}
      </Card>

      {waiting.length > 0 && (
        <Card className="border-amber-300">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h3 className="font-semibold text-slate-900">Sizin tamamlamanız gerekiyor ({waiting.length})</h3>
              <p className="mt-1 text-sm text-slate-600">
                Bu kayıtların bazı belgeleri otomatik alınamadı. Eksik belge tamamlanınca PDF ve ZIP kendiliğinden güncellenir.
              </p>
            </div>
            {retryable && (
              <button disabled={retry.isPending} onClick={() => retry.mutate()} className="flex shrink-0 items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100 disabled:opacity-50">
                <RefreshCw size={15} /> Hata verenleri yeniden dene
              </button>
            )}
          </div>
          {retry.error && <p role="alert" className="mt-2 text-sm text-rose-700">{(retry.error as Error).message}</p>}
          <ul className="mt-4 space-y-4">
            {waiting.map((r) => <WaitingRecord key={r.number} jobId={jobId} record={r} onUpdate={update} />)}
          </ul>
        </Card>
      )}
      {preview && <PdfPreview {...preview} onClose={() => setPreview(null)} />}
    </section>
  );
}

interface ReadyRowProps {
  jobId: string;
  record: JobRecord;
  editable: boolean;
  onPreview: () => void;
  onUpdate: (j: JobDetail) => void;
}

function ReadyRow({ jobId, record: r, editable, onPreview, onUpdate }: ReadyRowProps) {
  const [adding, setAdding] = useState(false);
  const list = r.items.find((i) => i.evidence.kind === "database_citation_report" && i.status === "done");
  const notes = [...r.notes, ...r.items.map((i) => i.evidence.note).filter((n): n is string => !!n)];
  return (
    <li className="py-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <p className="flex items-start gap-2 text-sm font-medium text-slate-900">
          {r.status === "partial" ? <CircleAlert size={16} className="mt-0.5 shrink-0 text-amber-600" /> : <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-600" />}
          <span className="break-words">{r.title}</span>
        </p>
        <p className="pl-6 text-xs text-slate-500">
          {r.subtitle}
          {r.cited && ` · Atıf alan: ${r.cited.title}`}
          {r.status === "partial" && <b className="text-amber-700"> · Eksik belgeyle hazırlandı, bu hâliyle iade edilebilir</b>}
        </p>
        {[...new Set(notes)].map((n) => <p key={n} className="pl-6 text-xs text-amber-800">{n}</p>)}
      </div>
      <div className="flex shrink-0 gap-2 pl-6 sm:pl-0">
        <button onClick={onPreview} className="flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-100">
          <Eye size={15} /> Önizle
        </button>
        <a href={`${fileUrl(r.file!)}?download=true`} aria-label={`İndir: ${r.title}`} className="flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-100">
          <Download size={15} /> İndir
        </a>
      </div>
      </div>
      {editable && list && (
        <button aria-expanded={adding} onClick={() => setAdding(!adding)} className="mt-1 pl-6 text-sm font-medium text-maku-600 underline">
          {adding ? "Vazgeç" : "Atıf listesine sayfa ekle"}
        </button>
      )}
      {adding && list && (
        <GuidedBrowser append jobId={jobId} record={r} item={list} onUpdate={(j) => { onUpdate(j); setAdding(false); }} />
      )}
    </li>
  );
}

function WaitingRecord({ jobId, record: r, onUpdate }: { jobId: string; record: JobRecord; onUpdate: (j: JobDetail) => void }) {
  const finalize = useMutation({ mutationFn: () => api.finalizeRecord(jobId, r.number), onSuccess: onUpdate });
  const done = r.items.filter((i) => i.status === "done").length;
  return (
    <li className="rounded-xl border border-slate-200 p-4">
      <p className="break-words font-medium text-slate-900">{r.title}</p>
      <p className="text-xs text-slate-500">
        {r.subtitle}{r.cited && ` · Atıf alan: ${r.cited.title}`} · {done}/{r.items.length} belge hazır
      </p>
      {r.notes.map((n) => <p key={n} className="mt-1 text-xs text-slate-600">{n}</p>)}
      <ul className="mt-3 space-y-3">
        {r.items.map((i) =>
          i.status === "done" ? (
            <li key={i.id} className="flex items-start gap-2 text-sm text-slate-500">
              <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-600" /> {i.evidence.label}
            </li>
          ) : (
            <WaitingItem key={i.id} jobId={jobId} record={r} item={i} onUpdate={onUpdate} />
          ),
        )}
      </ul>
      {done > 0 && (
        <button disabled={finalize.isPending} onClick={() => finalize.mutate()} className="mt-3 text-sm font-medium text-slate-600 underline disabled:opacity-50">
          Eksik belgeyle hazırla
        </button>
      )}
      {finalize.error && <p role="alert" className="mt-1 text-sm text-rose-700">{(finalize.error as Error).message}</p>}
    </li>
  );
}

function WaitingItem({ jobId, record, item, onUpdate }: { jobId: string; record: JobRecord; item: JobItem; onUpdate: (j: JobDetail) => void }) {
  const [asIs, setAsIs] = useState(false);
  const [browser, setBrowser] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const isPdf = item.evidence.kind.startsWith("pdf_");
  const upload = useMutation({
    mutationFn: (file: File) => api.uploadItem(jobId, record.number, item.id, file, asIs),
    onSuccess: onUpdate,
  });
  return (
    <li className="rounded-lg bg-amber-50/70 p-3">
      <p className="flex items-start gap-2 text-sm font-medium text-slate-900">
        <CircleAlert size={16} className="mt-0.5 shrink-0 text-amber-600" /> {item.evidence.label}
      </p>
      {item.message && <p className="mt-1 break-words text-sm text-slate-700">{item.message}</p>}
      {item.instructions.length > 0 && (
        <ol className="mt-2 list-decimal space-y-0.5 pl-6 text-sm text-slate-700">
          {item.instructions.map((s) => <li key={s}>{s}</li>)}
        </ol>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {!isPdf && (
          <button aria-expanded={browser} onClick={() => setBrowser(!browser)} className="flex items-center gap-1.5 rounded-lg bg-maku-500 px-3 py-2 text-sm font-semibold text-white hover:bg-maku-600">
            <MonitorSmartphone size={15} /> {browser ? "Tarayıcıyı kapat" : "Tarayıcıda tamamla"}
          </button>
        )}
        <input
          ref={input}
          type="file"
          accept={isPdf ? ".pdf" : ".pdf,.png,.jpg,.jpeg"}
          aria-label={`Dosya yükle: ${item.evidence.label}`}
          className="sr-only"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) upload.mutate(file);
            e.target.value = ""; // aynı dosya tekrar seçilebilsin
          }}
        />
        <button
          disabled={upload.isPending}
          onClick={() => input.current?.click()}
          className={`flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-semibold disabled:opacity-50 ${isPdf ? "bg-maku-500 text-white hover:bg-maku-600" : "border border-slate-300 bg-white hover:bg-slate-100"}`}
        >
          {upload.isPending ? <Loader2 size={15} className="animate-spin" /> : <FileUp size={15} />} {isPdf ? "PDF yükle" : "Dosya yükle"}
        </button>
        {item.url && /^https?:/.test(item.url) && (
          <a href={item.url} target="_blank" rel="noreferrer" className="text-sm font-medium text-maku-600 underline">Sayfayı aç</a>
        )}
      </div>
      {isPdf && (
        <label className="mt-2 flex items-start gap-2 text-xs text-slate-600">
          <input type="checkbox" className="mt-0.5 accent-maku-500" checked={asIs} onChange={(e) => setAsIs(e.target.checked)} />
          <span>İlgili sayfayı kendim kesip işaretledim, olduğu gibi kullan. İşaretlemezseniz sayfayı uygulama bulup işaretler.</span>
        </label>
      )}
      {upload.error && <p role="alert" className="mt-2 text-sm text-rose-700">{(upload.error as Error).message}</p>}
      {browser && <GuidedBrowser jobId={jobId} record={record} item={item} onUpdate={onUpdate} />}
    </li>
  );
}

interface GuidedProps {
  jobId: string;
  record: JobRecord;
  item: JobItem;
  onUpdate: (j: JobDetail) => void;
  /** Çok sayfalı listenin sonraki sayfası: ekrandaki liste korunur, sayfa yeniden açılmaz */
  append?: boolean;
}

function GuidedBrowser({ jobId, record, item, onUpdate, append = false }: GuidedProps) {
  const { data: session } = useQuery({ queryKey: ["db-session"], queryFn: api.dbOverview });
  const [check, setCheck] = useState<{ result: CaptureCheck; job: JobDetail } | null>(null);
  const open = useMutation({ mutationFn: () => api.openItem(jobId, record.number, item.id) });
  const capture = useMutation({
    mutationFn: () => api.captureItem(jobId, record.number, item.id, append),
    onSuccess: ({ job, check: result }) => {
      if (result && !result.ok) setCheck({ result, job }); // filtre eksik görünüyor: kapatmadan önce göster
      else onUpdate(job);
    },
  });
  const openPage = open.mutate;
  useEffect(() => {
    if (!append) openPage();
  }, [openPage, append]);
  const failure = capture.error ?? open.error;
  return (
    <div className="mt-3 overflow-hidden rounded-lg border border-slate-200 bg-white">
      <div className="flex flex-col gap-2 p-3 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-slate-600">{open.isPending ? "Sayfa açılıyor..." : "Adımları tarayıcıda tamamlayın, sonra ekranı kaydedin."}</p>
        <button disabled={capture.isPending} onClick={() => capture.mutate()} className="rounded-lg bg-emerald-600 px-3 py-2 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-50">
          {capture.isPending ? "Kaydediliyor..." : "Bu ekranı kanıt olarak kaydet"}
        </button>
      </div>
      {failure && <p role="alert" className="px-3 pb-3 text-sm text-rose-700">{(failure as Error).message}</p>}
      {check && (
        <div role="alert" className="bg-amber-50 px-3 py-2 text-sm text-amber-900">
          {check.result.detail} Filtreleri tamamlayıp ekranı yeniden kaydedin.
          <button onClick={() => onUpdate(check.job)} className="ml-2 font-semibold underline">Yine de kullan</button>
        </div>
      )}
      {session && <EmbeddedBrowser novncUrl={session.novnc_url} />}
    </div>
  );
}

function PdfPreview({ file, title, onClose }: { file: string; title: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []); // odak ve Esc tuşunu tarayıcı yönetir
  return (
    <dialog ref={dialog} onClose={onClose} aria-label={`PDF önizleme: ${title}`} className="h-[92vh] w-[96vw] max-w-5xl overflow-hidden rounded-2xl p-0 backdrop:bg-slate-900/60">
      <div className="flex h-full flex-col">
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
          <p className="truncate text-sm font-semibold text-slate-900">{title}</p>
          <button onClick={() => dialog.current?.close()} aria-label="Önizlemeyi kapat" className="rounded-lg p-1.5 hover:bg-slate-100">
            <X size={18} />
          </button>
        </div>
        <iframe title="PDF önizleme" src={fileUrl(file)} className="w-full flex-1" />
      </div>
    </dialog>
  );
}
