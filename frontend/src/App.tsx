import { useCallback, useState } from "react";
import { ArrowLeft, GraduationCap, History, Library } from "lucide-react";
import type { AuthorCandidate, JobKind, YearOption } from "./lib/api";
import { Stepper } from "./components/ui";
import { ActionStep, AuthorStep, YearStep } from "./components/steps";
import { ResultsStep } from "./components/ResultsStep";
import { DbLoginStep } from "./components/DbLoginStep";
import { HistoryPanel } from "./components/HistoryPanel";
import { JournalEvidencePanel } from "./components/JournalEvidencePanel";

export default function App() {
  const [author, setAuthor] = useState<AuthorCandidate | null>(null);
  const [kind, setKind] = useState<JobKind | null>(null);
  const [year, setYear] = useState<YearOption | null>(null);
  // Dizin taraması ve kanıt üretimi yalnızca WoS / Scopus girişinden SONRA başlar
  const [dbReady, setDbReady] = useState(false);
  // Oturum düştüyse giriş adımında nedeni gösterilir
  const [loginNotice, setLoginNotice] = useState<string | null>(null);
  // Başvuru adımlarından bağımsız ekranlar: tek dergi kanıtı ve önceki işler
  const [tool, setTool] = useState<"journal" | "history" | null>(null);
  const loginNeeded = useCallback((message: string) => {
    setLoginNotice(message);
    setDbReady(false);
  }, []);

  const step = !author ? 0 : !kind ? 1 : !year ? 2 : !dbReady ? 3 : 4;
  const back = () =>
    dbReady ? setDbReady(false) : year ? setYear(null) : kind ? setKind(null) : setAuthor(null);

  return (
    <div className="mx-auto max-w-5xl px-3 py-6 sm:px-4 sm:py-8">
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
          <nav aria-label="Araçlar" className="flex flex-wrap gap-2">
            {([["journal", "Dergi dizin kanıtı aracı", Library], ["history", "Önceki işlerim", History]] as const).map(([key, label, Icon]) => (
              <button
                key={key}
                onClick={() => setTool(tool === key ? null : key)}
                className={`flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium ${
                  tool === key ? "bg-maku-500 text-white" : "bg-white text-maku-700 shadow-sm hover:bg-maku-50"
                }`}
              >
                <Icon size={16} /> {tool === key ? "Başvuru adımlarına dön" : label}
              </button>
            ))}
          </nav>
          {!tool && <Stepper current={step} />}
        </div>
      </header>

      {tool === "journal" && <JournalEvidencePanel />}
      {tool === "history" && <HistoryPanel />}

      {!tool && author && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
          <button onClick={back} className="flex items-center gap-1 rounded-lg px-2 py-1 text-slate-600 hover:bg-slate-200">
            <ArrowLeft size={16} /> Geri
          </button>
          <span className="rounded-full bg-white px-3 py-1 shadow-sm">{[author.name, author.affiliation].filter(Boolean).join(" · ")}</span>
          {kind && <span className="rounded-full bg-white px-3 py-1 shadow-sm">{kind === "articles" ? "Makaleler" : "Atıflar"}</span>}
          {year && <span className="rounded-full bg-white px-3 py-1 shadow-sm">{year.data_year} → {year.application_year} başvurusu</span>}
        </div>
      )}

      {!tool && step === 0 && <AuthorStep onSelect={setAuthor} />}
      {!tool && step === 1 && <ActionStep onSelect={setKind} />}
      {!tool && step === 2 && <YearStep onSelect={setYear} />}
      {!tool && step === 3 && (
        <DbLoginStep
          notice={loginNotice}
          onDone={() => {
            setLoginNotice(null);
            setDbReady(true);
          }}
        />
      )}
      {!tool && step === 4 && author && kind && year && (
        <ResultsStep author={author} kind={kind} year={year} onLoginNeeded={loginNeeded} />
      )}
    </div>
  );
}
