import type { ReactNode } from "react";
import { Check, TriangleAlert } from "lucide-react";
import type { Decision } from "../lib/api";

export const STEPS = ["Akademisyen", "İşlem", "Yıl", "Veri tabanları", "Sonuçlar"];

export function Stepper({ current }: { current: number }) {
  return (
    <ol className="flex items-center gap-1 sm:gap-3" aria-label="Başvuru adımları">
      {STEPS.map((label, i) => {
        const done = i < current;
        const active = i === current;
        return (
          <li key={label} aria-current={active ? "step" : undefined} className="flex items-center gap-1.5 sm:gap-2">
            <span
              className={`flex h-8 w-8 items-center justify-center rounded-full text-sm font-semibold ${
                done ? "bg-maku-500 text-white" : active ? "bg-maku-100 text-maku-700 ring-2 ring-maku-500" : "bg-slate-200 text-slate-500"
              }`}
            >
              {done ? <Check size={16} /> : i + 1}
            </span>
            <span className={`${active ? "" : "sr-only sm:not-sr-only"} text-sm ${active ? "font-semibold text-slate-900" : "text-slate-500"}`}>{label}</span>
            {i < STEPS.length - 1 && <span className="h-px w-3 bg-slate-300 sm:w-6" />}
          </li>
        );
      })}
    </ol>
  );
}

export function Card({ children, className = "", padded = true }: { children: ReactNode; className?: string; padded?: boolean }) {
  return <div className={`rounded-2xl border border-slate-200 bg-white shadow-sm ${padded ? "p-6" : ""} ${className}`}>{children}</div>;
}

const DECISION_STYLE: Record<Decision, [string, string]> = {
  accepted: ["Kabul", "bg-emerald-100 text-emerald-800"],
  rejected: ["Kabul edilmez", "bg-rose-100 text-rose-800"],
  manual_check: ["Kontrol gerekli", "bg-amber-100 text-amber-800"],
};

export function DecisionBadge({ decision }: { decision: Decision }) {
  const [text, cls] = DECISION_STYLE[decision];
  return <span className={`whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-semibold ${cls}`}>{text}</span>;
}

export const INDEX_NAMES: Record<string, string> = {
  SCIE: "SCI-Expanded",
  SSCI: "SSCI",
  AHCI: "AHCI",
  ESCI: "ESCI",
  SCOPUS: "Scopus",
  TR_DIZIN: "TR Dizin",
  OTHER_INTERNATIONAL: "Diğer uluslararası",
  INTERNATIONAL_BOOK: "Uluslararası kitap",
};

export function IndexBadge({ index }: { index: string }) {
  if (!INDEX_NAMES[index]) return null;
  return <span className="whitespace-nowrap rounded-md bg-maku-50 px-2 py-0.5 text-xs font-medium text-maku-700">{INDEX_NAMES[index]}</span>;
}

export function Avatar({ name, url }: { name: string; url: string | null }) {
  if (url) return <img src={url} alt={name} className="h-14 w-14 rounded-full object-cover" />;
  const initials = name.split(" ").map((p) => p[0]).slice(0, 2).join("");
  return <div className="flex h-14 w-14 items-center justify-center rounded-full bg-maku-100 text-lg font-semibold text-maku-700">{initials}</div>;
}

export function ErrorCard({ message, onRetry, action }: { message: string; onRetry?: () => void; action?: ReactNode }) {
  return (
    <Card className="border-rose-200 bg-rose-50">
      <div role="alert" className="flex items-start gap-3 text-rose-800">
        <TriangleAlert size={20} className="mt-0.5 shrink-0" />
        <div>
          <p className="text-sm">{message}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {action}
            {onRetry && (
              <button onClick={onRetry} className="rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-sm font-medium hover:bg-rose-100">
                Tekrar dene
              </button>
            )}
          </div>
        </div>
      </div>
    </Card>
  );
}

/** İçerik gelene kadar yerini tutan gri satırlar */
export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <Card>
      <div aria-hidden className="animate-pulse space-y-4 motion-reduce:animate-none">
        {Array.from({ length: rows }, (_, i) => (
          <div key={i} className="space-y-2">
            <div className="h-4 w-3/4 rounded bg-slate-200" />
            <div className="h-3 w-1/2 rounded bg-slate-100" />
          </div>
        ))}
      </div>
    </Card>
  );
}

export function ProgressBar({ percent, message, failed = false }: { percent: number; message: string | null; failed?: boolean }) {
  return (
    <div>
      <div className="mb-2 flex justify-between gap-3 text-sm">
        <span className="min-w-0 break-words text-slate-700" aria-live="polite">{message ?? "Sırada bekliyor"}</span>
        <span className="shrink-0 font-medium tabular-nums">{failed ? "Durdu" : `%${percent}`}</span>
      </div>
      <div role="progressbar" aria-label="İlerleme" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100} className="h-2 overflow-hidden rounded-full bg-slate-200">
        <div className={`h-full transition-all ${failed ? "bg-rose-500" : "bg-maku-500"}`} style={{ width: `${failed ? 100 : percent}%` }} />
      </div>
    </div>
  );
}
