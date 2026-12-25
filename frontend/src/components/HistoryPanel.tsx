import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronRight, FileArchive } from "lucide-react";
import { api, fileUrl, isFinished } from "../lib/api";
import { JobPanel } from "./JobPanel";
import { Card, ErrorCard, Skeleton } from "./ui";

/** Önceki işlerim: belgeler yeniden indirilebilir, eksikler sonradan tamamlanabilir. */
export function HistoryPanel() {
  const [jobId, setJobId] = useState<string | null>(null);
  const { data, error, refetch } = useQuery({ queryKey: ["jobs"], queryFn: api.jobs, staleTime: 0 });
  if (jobId)
    return (
      <div className="space-y-4">
        <button onClick={() => setJobId(null)} className="flex items-center gap-1 rounded-lg px-2 py-1 text-sm text-slate-600 hover:bg-slate-200">
          <ArrowLeft size={16} /> Önceki işlerim
        </button>
        <JobPanel jobId={jobId} />
      </div>
    );
  if (error) return <ErrorCard message={(error as Error).message} onRetry={() => refetch()} />;
  if (!data) return <Skeleton />;
  if (!data.length)
    return <Card className="text-sm text-slate-600">Henüz belge hazırlanmadı. Hazırladığınız dosyalar burada listelenecek.</Card>;
  return (
    <Card padded={false}>
      <ul className="divide-y divide-slate-100">
        {data.map((j) => (
          <li key={j.job_id} className="flex items-center gap-3 px-4 py-3 sm:px-5">
            <button onClick={() => setJobId(j.job_id)} className="flex min-w-0 flex-1 items-center justify-between gap-3 text-left">
              <span className="min-w-0">
                <span className="block font-medium text-slate-900">
                  {j.author_name} · {j.data_year} {j.kind === "articles" ? "makaleleri" : "atıfları"}
                </span>
                <span className="block text-xs text-slate-500">
                  {new Date(j.created_at).toLocaleString("tr-TR", { dateStyle: "medium", timeStyle: "short" })} ·{" "}
                  {isFinished(j.state) ? j.message : "Sürüyor"}
                </span>
              </span>
              <ChevronRight size={18} className="shrink-0 text-slate-400" />
            </button>
            {j.zip_file && (
              <a href={fileUrl(j.zip_file)} aria-label="ZIP indir" className="rounded-lg border border-slate-300 p-2 hover:bg-slate-100">
                <FileArchive size={18} />
              </a>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}
