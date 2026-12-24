import { useState } from "react";
import { ArrowLeft, GraduationCap, Library } from "lucide-react";
import type { AuthorCandidate, JobKind, YearOption } from "./lib/api";
import { Stepper } from "./components/ui";
import { ActionStep, AuthorStep, YearStep } from "./components/steps";
import { ResultsStep } from "./components/ResultsStep";
import { DbLoginStep } from "./components/DbLoginStep";
import { JournalEvidencePanel } from "./components/JournalEvidencePanel";

export default function App() {
  const [author, setAuthor] = useState<AuthorCandidate | null>(null);
  const [kind, setKind] = useState<JobKind | null>(null);
  const [year, setYear] = useState<YearOption | null>(null);
  // Dizin taraması ve kanıt üretimi yalnızca WoS / Scopus girişinden SONRA başlar
  const [dbReady, setDbReady] = useState(false);
  // Bağımsız araç: tek bir derginin dizin kanıtları (makale/atıf akışından ayrı da kullanılabilir)
  const [journalTool, setJournalTool] = useState(false);

  const step = !author ? 0 : !kind ? 1 : !year ? 2 : !dbReady ? 3 : 4;
  const back = () =>
    dbReady ? setDbReady(false) : year ? setYear(null) : kind ? setKind(null) : setAuthor(null);

  return (
    <div className="mx-auto max-w-5xl px-4 py-8">
      <header className="mb-8 flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex items-center gap-3">
          <div className="rounded-xl bg-maku-500 p-2 text-white">
            <GraduationCap />
          </div>
          <div>
            <h1 className="text-lg font-bold text-slate-900">Akademik Teşvik Asistanı</h1>
            <p className="text-xs text-slate-500">Yayın ve atıf belgelerini kılavuza uygun hazırlar</p>
          </div>
        </div>
        <div className="flex flex-col items-start gap-3 lg:items-end">
          <button
            onClick={() => setJournalTool(!journalTool)}
            className={`flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium ${
              journalTool ? "bg-maku-500 text-white" : "bg-white text-maku-700 shadow-sm hover:bg-maku-50"
            }`}
          >
            <Library size={16} /> {journalTool ? "Başvuru adımlarına dön" : "Dergi dizin kanıtı aracı"}
          </button>
          {!journalTool && <Stepper current={step} />}
        </div>
      </header>

      {journalTool && <JournalEvidencePanel />}

      {!journalTool && author && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
          <button onClick={back} className="flex items-center gap-1 rounded-lg px-2 py-1 text-slate-600 hover:bg-slate-200">
            <ArrowLeft size={16} /> Geri
          </button>
          <span className="rounded-full bg-white px-3 py-1 shadow-sm">{author.name} · {author.affiliation}</span>
          {kind && <span className="rounded-full bg-white px-3 py-1 shadow-sm">{kind === "articles" ? "Makaleler" : "Atıflar"}</span>}
          {year && <span className="rounded-full bg-white px-3 py-1 shadow-sm">{year.data_year} → {year.application_year} başvurusu</span>}
        </div>
      )}

      {!journalTool && step === 0 && <AuthorStep onSelect={setAuthor} />}
      {!journalTool && step === 1 && <ActionStep onSelect={setKind} />}
      {!journalTool && step === 2 && <YearStep onSelect={setYear} />}
      {!journalTool && step === 3 && <DbLoginStep onDone={() => setDbReady(true)} />}
      {!journalTool && step === 4 && author && kind && year && <ResultsStep author={author} kind={kind} year={year} />}
    </div>
  );
}
