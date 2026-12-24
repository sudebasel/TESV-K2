"""Kurum girişi (SAML / SSO): Scopus ve Web of Science'a MAKÜ hesabıyla giriş.

Neden ayrı: Scopus (Elsevier) ORCID ile girişi desteklemez. 2026-10'da doğrulanan akış:
  scopus.com -> "Sign in" -> id.elsevier.com e-posta sorar -> @mehmetakif.edu.tr alan adından kurumu
  tanır -> "Access through your organization" -> kimlik.mehmetakif.edu.tr (SimpleSAMLphp) giriş formu
  -> (kurumsal e-posta + E-POSTA şifresi; ORCID şifresi DEĞİL) -> scopus.com'a tam erişimle dönüş.

Kimlik sunucusu formu genel seçicilerle bulunur (kullanıcı adı + şifre alanı); başka kurumlarda da
çoğunlukla çalışır. Şifre kaydedilmez/loglanmaz. CAPTCHA/2FA çıkarsa kullanıcı gömülü tarayıcıda tamamlar.

2026-10'da gerçek hesapla doğrulandı: e-posta -> kurum yönlendirmesi -> MAKÜ girişi -> SimpleSAML bilgi paylaşım
onayı (consent) -> Scopus tam erişim. Webmail oturumu bu kimlik sunucusuyla PAYLAŞILMAZ (ayrı giriş).
password=None ile çağrılırsa kurum oturumu açıksa şifresiz geçer, değilse CREDENTIALS_REQUIRED döner.
"""
import re
import time
from urllib.parse import urlparse

from playwright.sync_api import Page

from app.services.dbsession.browser import DATABASES, check_page, find_page, remember_tab, save_status, shared_context
from app.services.dbsession.orcid import LoginResult, Outcome
from app.services.journal_evidence.adaptive import detect_challenge, dismiss_overlays, settle

SCOPUS_HOME = "https://www.scopus.com/pages/home"
ELSEVIER_ID = "id.elsevier.com"
EMAIL_INPUT = "input[type='email'], input#bdd-email, input[name='pf.username']"
CONTINUE_BUTTON = re.compile(r"^\s*(Continue|Devam)\s*$", re.I)
ORG_ACCESS = re.compile(r"Access through your organization|Kurumunuz aracılığıyla", re.I)
IDP_USER = "input[name='username'], input[name='j_username'], input[type='email'], input#username"
IDP_PASSWORD = "input[type='password']"
IDP_SUBMIT = re.compile(r"^\s*(Login|Log in|Sign in|Giriş|Giriş Yap|Oturum Aç)\s*$", re.I)
YETKIM = re.compile(r"YETK[Iİ]M", re.I)
YETKIM_HOST = "ds.yetkim.org.tr"
WOS_FEDERATION = "mat-select[formcontrolname='federationName']"
GO_TO_INSTITUTION = re.compile(r"Go to institution|Kuruma git", re.I)
MAKU = "Burdur Mehmet Akif Ersoy"
IDP_ERROR = ("incorrect username or password", "wrong username", "hatalı", "geçersiz", "invalid")


def _wait_for(page: Page, predicate, timeout_s: int) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(1)
    return False


def _same_org(email: str, host: str) -> bool:
    """Şifre yalnızca e-postanın ait olduğu kurumun sunucusuna yazılır (ogr.x.edu.tr ~ kimlik.x.edu.tr)."""
    labels = email.rsplit("@", 1)[-1].lower().split(".")
    base = ".".join(labels[-3:] if len(labels) > 2 and len(labels[-1]) == 2 else labels[-2:])
    return "@" in email and (host == base or host.endswith("." + base))


def _submit_idp(page: Page, db_key: str, email: str, password: str | None, steps: list[str]) -> LoginResult | None:
    """Kurum kimlik sunucusu formu. Form yoksa (SSO oturumu açık) ya da gönderildiyse None döner."""
    if not page.locator(IDP_PASSWORD).count():
        return None
    host = urlparse(page.url).hostname or ""
    detail = None
    if not password:
        detail = "Kurum kimlik sunucusu şifre istiyor: gömülü tarayıcıda girin ya da kurum formunu kullanın."
    elif not page.url.startswith("https://") or not _same_org(email, host):
        detail = f"Giriş sayfası ({host}) e-postanızın kurumuna ait değil: şifre yazılmadı, gömülü tarayıcıda kontrol edin."
    if detail:
        status = save_status(db_key, False, "institution", detail, page.url)
        return LoginResult(db_key, Outcome.CREDENTIALS_REQUIRED, detail, status, steps)
    page.locator(IDP_USER).first.fill(email)
    page.locator(IDP_PASSWORD).first.fill(password)
    submit = page.get_by_role("button", name=IDP_SUBMIT)
    (submit.first.click() if submit.count() else page.locator(IDP_PASSWORD).first.press("Enter"))
    steps.append("Kurum giriş formu dolduruldu")
    return None


def _not_back(page: Page, db_key: str, steps: list[str]) -> LoginResult:
    """Siteye dönülemedi: nedeni sayfadan anlaşılır, kullanıcı gömülü tarayıcıda tamamlar."""
    body = page.inner_text("body").lower()
    outcome = (Outcome.CONSENT if "consent" in page.url  # SimpleSAML: bilgilerin yayıncıya gönderilme onayı
               else Outcome.CAPTCHA if detect_challenge(page)
               else Outcome.BAD_CREDENTIALS if any(p in body for p in IDP_ERROR) else Outcome.TIMEOUT)
    detail = {Outcome.BAD_CREDENTIALS: "Kurum kullanıcı adı veya şifresi hatalı (e-posta şifrenizi kullanın).",
              Outcome.CONSENT: "Kurum, bilgilerinizin (ad, e-posta, kurum) yayıncıya gönderilmesi için onay istiyor: "
                               "gömülü tarayıcıda onaylayın, sonra 'Girişi kontrol et'e basın.",
              }.get(outcome, "Kurum girişi tamamlanamadı: gömülü tarayıcıdan devam edin.")
    status = save_status(db_key, False, "institution", detail, page.url)
    return LoginResult(db_key, outcome, detail, status, steps)


def _finish(page: Page, db_key: str, steps: list[str]) -> LoginResult:
    settle(page, idle_ms=30_000, extra_s=2)
    status = check_page(page, db_key, method="institution")
    return LoginResult(db_key, Outcome.OK if status["logged_in"] else Outcome.ERROR, status["detail"], status, steps)


def login_scopus(email: str, password: str | None = None) -> LoginResult:
    """password=None: kurum oturumu (SSO) zaten açıksa (ör. webmail'e girilmişse) şifresiz geçilir;
    kimlik sunucusu şifre isterse CREDENTIALS_REQUIRED döner, kullanıcı gömülü tarayıcıda tamamlar."""
    db, steps = DATABASES["scopus"], []
    with shared_context() as ctx:
        page = find_page(ctx, db) or ctx.new_page()
        remember_tab(ctx, db, page)
        page.bring_to_front()
        try:
            page.goto(SCOPUS_HOME, wait_until="domcontentloaded", timeout=60_000)
            time.sleep(4)
            dismiss_overlays(page)
            page.get_by_text("Sign in", exact=True).first.click()
            _wait_for(page, lambda: ELSEVIER_ID in page.url, 30)
            dismiss_overlays(page)
            page.locator(EMAIL_INPUT).first.fill(email)
            page.get_by_role("button", name=CONTINUE_BUTTON).first.click()
            steps.append("Elsevier: kurumsal e-posta girildi")
            if not _wait_for(page, lambda: page.get_by_text(ORG_ACCESS).count() > 0, 30):
                return LoginResult("scopus", Outcome.ERROR,
                                   "Elsevier e-postanızdan kurumunuzu tanımadı; gömülü tarayıcıdan kurum girişi yapın.",
                                   steps=steps)
            page.get_by_text(ORG_ACCESS).last.click()
            steps.append("Kurum kimlik sunucusuna yönlendirildi")
            _wait_for(page, lambda: page.locator(IDP_PASSWORD).count() > 0 or "scopus.com" in page.url, 45)
            if stopped := _submit_idp(page, "scopus", email, password, steps):
                return stopped
            back = _wait_for(page, lambda: "scopus.com" in page.url and "id.elsevier" not in page.url, 60)
        except Exception as e:  # noqa: BLE001
            return LoginResult("scopus", Outcome.ERROR, f"Kurum girişi sırasında hata: {type(e).__name__}", steps=steps)

        return _finish(page, "scopus", steps) if back else _not_back(page, "scopus", steps)


def _choose_yetkim(page: Page, steps: list[str]) -> bool:
    """Clarivate giriş sayfasındaki federasyon listesinden YETKİM'i seçer."""
    select = page.locator(WOS_FEDERATION)
    try:
        select.first.wait_for(state="visible", timeout=30_000)
    except Exception:  # noqa: BLE001  sayfa kurum seçimi göstermiyor
        return False
    dismiss_overlays(page)
    select.first.click()
    page.locator("mat-option").filter(has_text=YETKIM).first.click(timeout=15_000)
    page.get_by_role("button", name=GO_TO_INSTITUTION).first.click()
    steps.append("Clarivate: 'YETKİM - Turkish Federation' seçildi")
    return True


def _choose_university(page: Page, institution: str, steps: list[str]) -> None:
    """YETKİM "Kurumunuzu seçin" sayfası (select2 arama kutusu)."""
    page.locator(".select2-selection").first.click(timeout=20_000)
    page.locator(".select2-search__field").last.press_sequentially(institution, delay=40)
    page.locator("li.select2-results__option[role='option']").filter(has_text=institution).first.click(timeout=20_000)
    page.locator("input[name='Select']").first.click()
    steps.append(f"YETKİM: {institution} seçildi")


def login_wos(email: str, password: str | None = None, institution: str = MAKU) -> LoginResult:
    """Web of Science'a kurum girişi: Clarivate -> YETKİM -> MAKÜ kimlik sunucusu -> webofscience.com.

    2026-12'de şifre girilmeden kimlik.mehmetakif.edu.tr giriş formuna kadar doğrulandı. Clarivate, kurum seçimini
    yalnızca webofscience.com'dan yönlendirilince gösterir (access.clarivate.com doğrudan açılırsa göstermez).
    """
    db, steps = DATABASES["wos"], []

    def on_wos() -> bool:
        return db.domain in (urlparse(page.url).hostname or "")

    with shared_context() as ctx:
        page = find_page(ctx, db) or ctx.new_page()
        remember_tab(ctx, db, page)
        page.bring_to_front()
        try:
            page.goto(db.login_url, wait_until="domcontentloaded", timeout=60_000)
            settle(page, extra_s=2)
            if on_wos() and check_page(page, "wos", method="institution")["access"] == "full":
                steps.append("oturum zaten açık")
                return _finish(page, "wos", steps)
            if not _choose_yetkim(page, steps):
                outcome = Outcome.CAPTCHA if detect_challenge(page) else Outcome.ERROR
                detail = "Clarivate sayfasında kurum seçimi bulunamadı: gömülü tarayıcıda 'Institutional Sign In' ile girin."
                return LoginResult("wos", outcome, detail, save_status("wos", False, "institution", detail, page.url), steps)
            _wait_for(page, lambda: YETKIM_HOST in page.url or page.locator(IDP_PASSWORD).count() > 0 or on_wos(), 45)
            if YETKIM_HOST in page.url:
                _choose_university(page, institution, steps)
                _wait_for(page, lambda: page.locator(IDP_PASSWORD).count() > 0 or on_wos(), 45)
            if stopped := _submit_idp(page, "wos", email, password, steps):
                return stopped
            back = _wait_for(page, on_wos, 90)
        except Exception as e:  # noqa: BLE001
            return LoginResult("wos", Outcome.ERROR, f"Kurum girişi sırasında hata: {type(e).__name__}", steps=steps)
        return _finish(page, "wos", steps) if back else _not_back(page, "wos", steps)
