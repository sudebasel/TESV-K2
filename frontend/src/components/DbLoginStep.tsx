import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Building2,
  CheckCircle2,
  CircleAlert,
  Database,
  KeyRound,
  Loader2,
  LogIn,
  MonitorSmartphone,
  RefreshCw,
  TriangleAlert,
} from "lucide-react";
import { api, type DbKey, type DbStatus, type LoginOutcome, type LoginResult } from "../lib/api";
import { EmbeddedBrowser } from "./EmbeddedBrowser";
import { Card, ErrorCard, Skeleton } from "./ui";

const DB_INFO: Record<DbKey, { title: string; uses: string; via: string }> = {
  mjl: {
    title: "Master Journal List",
    uses: "Yol 1: atıf yapan derginin WoS dizini (SCIE/SSCI/AHCI/ESCI)",
    via: "ORCID ile",
  },
  wos: {
    title: "Web of Science",
    uses: "Yol 2: filtreli atıf listeleri (kampüs ağı/VPN gerekir)",
    via: "ORCID ile",
  },
  scopus: {
    title: "Scopus",
    uses: "Yol 2: Scopus atıf listeleri (kurum girişi)",
    via: "Kurum girişi ile",
  },
  dergipark: {
    title: "DergiPark",
    uses: "Dergi dizinleri, yayın kurulu ve arşiv (5 yıl) kanıtları",
    via: "ORCID ile",
  },
};

const OUTCOME_TEXT: Record<LoginOutcome, string> = {
  ok: "Giriş yapıldı",
  consent_required: "ORCID izni bekleniyor",
  two_factor: "Doğrulama kodu gerekli",
  credentials_required: "Şifre gerekli",
  captcha: "İnsan doğrulaması gerekli",
  invalid_credentials: "Bilgiler hatalı",
  not_supported: "ORCID desteklenmiyor",
  timeout: "Zaman aşımı",
  error: "Hata",
};
/** Bu sonuçlarda kullanıcı adımı gömülü tarayıcıda kendisi tamamlar */
const NEEDS_BROWSER: LoginOutcome[] = ["consent_required", "two_factor", "captcha", "timeout", "credentials_required"];

/** Veri tabanı girişleri. En az bir WoS/Scopus oturumu KURUM ERİŞİMİYLE doğrulanmadan atıf taraması başlamaz. */
export function DbLoginStep({ onDone, notice }: { onDone: () => void; notice?: string | null }) {
  const qc = useQueryClient();
  const { data, error, refetch } = useQuery({ queryKey: ["db-session"], queryFn: api.dbOverview, refetchInterval: 15_000 });
  const [active, setActive] = useState<DbKey | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["db-session"] });

  const open = useMutation({
    mutationFn: (db: DbKey) => api.dbOpen(db),
    onSuccess: (_, db) => setActive(db),
  });
  const check = useMutation({ mutationFn: api.dbCheck, onSettled: refresh });
  const confirm = useMutation({ mutationFn: api.dbConfirm, onSettled: refresh });
  const logout = useMutation({ mutationFn: api.dbLogout, onSettled: refresh });

  if (error) return <ErrorCard message={(error as Error).message} onRetry={() => refetch()} />;
  if (!data) return <Skeleton />;

  // Yol 1 (Scholar atıfları + MJL dergi kanıtı) için herhangi bir oturum yeterli; Yol 2 kurum erişimi ister
  const anyLoggedIn = data.databases.some((d) => d.logged_in);
  const citationReady = data.databases.some((d) => d.citation_source && d.logged_in && d.access !== "limited");
  const canContinue = anyLoggedIn || !data.login_required;
  const lastCheck = check.data ?? confirm.data;
  const actionError = open.error ?? check.error ?? confirm.error ?? logout.error;

  return (
    <div className="space-y-4">
      {notice && (
        <p role="alert" className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">{notice}</p>
      )}
      <Card>
        <h2 className="text-xl font-semibold text-slate-900">Veri tabanı girişleri</h2>
        <p className="mt-1 text-sm text-slate-600">
          Dizin kanıtları ve kılavuzdaki atıf listeleri bu platformlardan alınır. <b>ORCID</b> bilgilerinizle DergiPark ve Web of
          Science'a tek seferde giriş yapılır. Scopus ORCID'i desteklemediği için <b>kurum girişi</b> kullanılır. Şifreleriniz bu
          uygulamaya kaydedilmez; oturum yalnızca bu bilgisayardaki tarayıcıda kalır.
        </p>
        {!data.browser_ready && (
          <p className="mt-3 rounded-lg bg-rose-50 px-4 py-2 text-sm text-rose-800">
            Gömülü tarayıcı çalışmıyor. <code>docker compose up -d browser</code> komutunu çalıştırın.
          </p>
        )}
        <div className="mt-5 grid gap-4 lg:grid-cols-2">
          <OrcidLoginForm onDone={refresh} onNeedsBrowser={setActive} />
          <InstitutionLoginForm onDone={refresh} onNeedsBrowser={setActive} />
        </div>
      </Card>

      <Card>
        <h3 className="font-semibold text-slate-900">Durum</h3>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          {data.databases.map((d) => (
            <DbCard
              key={d.database}
              status={d}
              busy={open.isPending || check.isPending}
              onOpen={() => open.mutate(d.database)}
              onCheck={() => {
                setActive(d.database);
                check.mutate(d.database);
              }}
              onLogout={() => logout.mutate(d.database)}
            />
          ))}
        </div>
      </Card>

      {actionError && <ErrorCard message={(actionError as Error).message} />}

      {active && (
        <Card padded={false} className="overflow-hidden">
          <div className="flex flex-col gap-3 border-b border-slate-100 px-5 py-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="text-sm">
              <span className="font-semibold text-slate-900">{DB_INFO[active].title}</span>
              <span className="text-slate-500"> — adımı tarayıcıda tamamlayın, sonra "Girişi kontrol et"e basın</span>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => check.mutate(active)}
                className="flex items-center gap-1.5 rounded-lg bg-maku-500 px-3 py-2 text-sm font-semibold text-white hover:bg-maku-600"
              >
                {check.isPending ? <Loader2 size={16} className="animate-spin" /> : <RefreshCw size={16} />} Girişi kontrol et
              </button>
              {lastCheck && !lastCheck.logged_in && (
                <button
                  onClick={() => confirm.mutate(active)}
                  className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                >
                  Girişi yaptım, onaylıyorum
                </button>
              )}
            </div>
          </div>
          {lastCheck && (
            <p className={`px-5 py-2 text-sm ${lastCheck.logged_in ? "bg-emerald-50 text-emerald-800" : "bg-amber-50 text-amber-900"}`}>
              {lastCheck.detail}
            </p>
          )}
          <EmbeddedBrowser novncUrl={data.novnc_url} />
        </Card>
      )}

      <Card className="flex flex-col items-start gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-slate-600">
          {citationReady
            ? "Yol 1 ve Yol 2 hazır: kurum erişimli WoS/Scopus oturumu da açık."
            : anyLoggedIn
              ? "Yol 1 hazır (Scholar atıfları + Master Journal List). WoS/Scopus atıf listeleri (Yol 2) için kampüs ağı/VPN gerekir."
              : data.login_required
                ? "Devam etmek için ORCID ile giriş yapın."
                : "Geliştirici (mock) modu: giriş yapmadan devam edebilirsiniz."}
        </p>
        <button
          disabled={!canContinue}
          onClick={onDone}
          className="flex items-center gap-2 rounded-xl bg-maku-500 px-5 py-3 font-semibold text-white hover:bg-maku-600 disabled:opacity-50"
        >
          Taramaya geç <ArrowRight size={18} />
        </button>
      </Card>
    </div>
  );
}

const inputCls =
  "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-maku-500 focus:outline-none focus:ring-2 focus:ring-maku-100";

function OrcidLoginForm({ onDone, onNeedsBrowser }: { onDone: () => void; onNeedsBrowser: (db: DbKey) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authorize, setAuthorize] = useState(false);
  const login = useMutation({
    mutationFn: api.orcidLogin,
    onSuccess: ({ results }) => {
      const pending = results.find((r) => NEEDS_BROWSER.includes(r.outcome));
      if (pending) onNeedsBrowser(pending.database);
    },
    onSettled: () => {
      setPassword(""); // şifre bellekte tutulmaz
      onDone();
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    login.mutate({ email, password, authorize });
  };

  return (
    <form onSubmit={submit} className="rounded-xl border-2 border-lime-200 bg-lime-50/40 p-4">
      <div className="flex items-center gap-2 font-semibold text-slate-900">
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-lime-500 text-xs font-bold text-white">iD</span>
        ORCID ile giriş <span className="text-xs font-normal text-slate-500">· Master Journal List + DergiPark + WoS</span>
      </div>
      <div className="mt-3 space-y-2">
        <input
          className={inputCls}
          placeholder="ORCID e-posta ya da ORCID iD"
          autoComplete="username"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
        />
        <input
          className={inputCls}
          type="password"
          placeholder="ORCID şifresi"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
        <label className="flex items-start gap-2 text-xs text-slate-600">
          <input type="checkbox" className="mt-0.5" checked={authorize} onChange={(e) => setAuthorize(e.target.checked)} />
          <span>
            ORCID'in "Authorize access" izin ekranını benim adıma onayla. İşaretlemezseniz izin ekranı gömülü tarayıcıda size
            gösterilir. İzinleri orcid.org → Trusted parties bölümünden geri alabilirsiniz.
          </span>
        </label>
      </div>
      <button
        disabled={login.isPending}
        className="mt-3 flex w-full items-center justify-center gap-2 rounded-lg bg-lime-600 px-3 py-2 text-sm font-semibold text-white hover:bg-lime-700 disabled:opacity-60"
      >
        {login.isPending ? <Loader2 size={16} className="animate-spin" /> : <KeyRound size={16} />}
        {login.isPending ? "Giriş yapılıyor (1-2 dk)..." : "ORCID ile giriş yap"}
      </button>
      {login.error && <p className="mt-2 text-sm text-rose-700">{(login.error as Error).message}</p>}
      {login.data && <ResultList results={login.data.results} onNeedsBrowser={onNeedsBrowser} />}
    </form>
  );
}

function InstitutionLoginForm({ onDone, onNeedsBrowser }: { onDone: () => void; onNeedsBrowser: (db: DbKey) => void }) {
  const [db, setDb] = useState<"scopus" | "wos">("scopus");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useMutation({
    mutationFn: api.institutionLogin,
    onSuccess: (r) => NEEDS_BROWSER.includes(r.outcome) && onNeedsBrowser(r.database),
    onSettled: () => {
      setPassword("");
      onDone();
    },
  });

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        login.mutate({ db, email, password });
      }}
      className="rounded-xl border-2 border-orange-200 bg-orange-50/40 p-4"
    >
      <div className="flex items-center gap-2 font-semibold text-slate-900">
        <Building2 size={18} className="text-orange-600" /> Kurum girişi
      </div>
      <div className="mt-3 space-y-2">
        <select
          className={inputCls}
          aria-label="Veri tabanı"
          value={db}
          onChange={(e) => setDb(e.target.value as "scopus" | "wos")}
        >
          <option value="scopus">Scopus</option>
          <option value="wos">Web of Science</option>
        </select>
        <input
          className={inputCls}
          type="email"
          placeholder="ad.soyad@mehmetakif.edu.tr"
          autoComplete="username"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
        />
        <input
          className={inputCls}
          type="password"
          placeholder="Kurumsal e-posta şifresi (ORCID şifresi değil)"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
        <p className="text-xs text-slate-500">
          {db === "scopus"
            ? "Elsevier, e-posta alan adınızdan üniversitenizi tanır ve sizi kurum kimlik sunucusuna yönlendirir."
            : "Clarivate, YETKİM üzerinden sizi üniversitenizin kimlik sunucusuna yönlendirir."}
        </p>
      </div>
      <button
        disabled={login.isPending}
        className="mt-3 flex w-full items-center justify-center gap-2 rounded-lg bg-orange-600 px-3 py-2 text-sm font-semibold text-white hover:bg-orange-700 disabled:opacity-60"
      >
        {login.isPending ? <Loader2 size={16} className="animate-spin" /> : <LogIn size={16} />}
        {login.isPending ? "Giriş yapılıyor..." : `${db === "scopus" ? "Scopus'a" : "Web of Science'a"} kurum hesabıyla giriş`}
      </button>
      {login.error && <p className="mt-2 text-sm text-rose-700">{(login.error as Error).message}</p>}
      {login.data && <ResultList results={[login.data]} onNeedsBrowser={onNeedsBrowser} />}
    </form>
  );
}

function ResultList({ results, onNeedsBrowser }: { results: LoginResult[]; onNeedsBrowser: (db: DbKey) => void }) {
  return (
    <ul className="mt-3 space-y-2">
      {results.map((r) => {
        const ok = r.outcome === "ok";
        const limited = ok && r.status?.access === "limited";
        return (
          <li key={r.database} className="rounded-lg bg-white px-3 py-2 text-sm shadow-sm">
            <div className="flex items-center gap-2 font-medium">
              {ok && !limited ? (
                <CheckCircle2 size={15} className="text-emerald-600" />
              ) : (
                <TriangleAlert size={15} className="text-amber-600" />
              )}
              {DB_INFO[r.database].title}: {limited ? "Giriş yapıldı · sınırlı erişim" : OUTCOME_TEXT[r.outcome]}
            </div>
            <p className="mt-0.5 text-xs text-slate-600">{r.detail}</p>
            {NEEDS_BROWSER.includes(r.outcome) && (
              <button
                type="button"
                onClick={() => onNeedsBrowser(r.database)}
                className="mt-1 flex items-center gap-1 text-xs font-semibold text-maku-600 underline"
              >
                <MonitorSmartphone size={13} /> Gömülü tarayıcıda tamamla
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function DbCard(props: { status: DbStatus; busy: boolean; onOpen: () => void; onCheck: () => void; onLogout: () => void }) {
  const { status: s } = props;
  const info = DB_INFO[s.database];
  const limited = s.logged_in && s.access === "limited";
  const border = !s.logged_in ? "border-slate-200" : limited ? "border-amber-300 bg-amber-50/50" : "border-emerald-400 bg-emerald-50/50";
  return (
    <div className={`rounded-xl border-2 p-4 ${border}`}>
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 font-semibold text-slate-900">
          <Database size={18} className="text-maku-500" /> {info.title}
        </div>
        {s.logged_in ? (
          <span className={`flex items-center gap-1 text-xs font-semibold ${limited ? "text-amber-700" : "text-emerald-700"}`}>
            {limited ? <TriangleAlert size={14} /> : <CheckCircle2 size={14} />} {limited ? "Sınırlı erişim" : "Giriş yapıldı"}
          </span>
        ) : (
          <span className="flex items-center gap-1 text-xs font-semibold text-slate-500">
            <CircleAlert size={14} /> Giriş yok
          </span>
        )}
      </div>
      <p className="mt-1 text-xs text-slate-500">
        {info.via} · {info.uses}
      </p>
      {limited && <p className="mt-2 text-xs text-amber-800">{s.detail}</p>}
      <div className="mt-3 flex gap-2">
        {s.logged_in ? (
          <button onClick={props.onLogout} className="text-xs font-medium text-slate-500 underline">
            Oturumu unut
          </button>
        ) : (
          <>
            <button
              disabled={props.busy}
              onClick={props.onOpen}
              className="flex items-center gap-1.5 rounded-lg border border-maku-500 px-3 py-1.5 text-sm font-semibold text-maku-600 hover:bg-maku-50 disabled:opacity-50"
            >
              <MonitorSmartphone size={15} /> Elle giriş
            </button>
            <button onClick={props.onCheck} className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-100">
              Kontrol et
            </button>
          </>
        )}
      </div>
    </div>
  );
}
