"""ORCID ile tek seferde giriş: DergiPark ve Web of Science (Clarivate hesabı).

Akademisyen ORCID e-posta/şifresini arayüzde BİR kez girer. Sistem paylaşımlı tarayıcıda:
  1. platformun "ORCID ile giriş" düğmesine basar (DergiPark: /oauth/orcid, WoS: Clarivate giriş sayfası),
  2. orcid.org giriş formunu doldurur (ORCID oturumu açıldıktan sonra ikinci platform şifre sormaz),
  3. ORCID "Authorize access" (izin) ekranına gelirse:
       authorize=True  -> sistem onaylar (kullanıcı arayüzde açıkça izin verdiyse),
       authorize=False -> durur; kullanıcı gömülü tarayıcıda kendisi onaylar (varsayılan).
  4. platforma dönüldüğünde giriş + erişim düzeyi değerlendirilir (browser.check_page).

Scopus (Elsevier) ORCID ile girişi DESTEKLEMEZ: Elsevier e-posta alan adından kurumu tanıyıp
MAKÜ kimlik sunucusuna yönlendirir -> institution.py.

Güvenlik kuralları:
  * Şifre diske, Redis'e veya loga YAZILMAZ; yalnızca bu fonksiyon çalışırken bellektedir.
  * CAPTCHA ve iki adımlı doğrulama (2FA) otomatik geçilmeye ÇALIŞILMAZ: sonuç "captcha" / "two_factor"
    döner, kullanıcı adımı gömülü tarayıcıda tamamlar ve "Girişi kontrol et"e basar.
Seçiciler 2026-10'da gerçek hesapla doğrulandı (DergiPark + WoS). Site değişirse yalnızca sabitler güncellenir.
"""
import re
import time
from dataclasses import dataclass, field
from enum import Enum

from playwright.sync_api import Page

from app.services.dbsession.browser import DATABASES, check_page, find_page, remember_tab, save_status, shared_context
from app.services.journal_evidence.adaptive import detect_challenge, dismiss_overlays

ORCID_SIGNIN = "orcid.org/signin"
ORCID_AUTHORIZE = "orcid.org/oauth/authorize"
ORCID_USER_INPUT = "#username-input, input[name='username'], input[autocomplete='username']"
ORCID_PASSWORD_INPUT = "#password, input[type='password']"
ORCID_SUBMIT = re.compile(r"^\s*(Sign in to ORCID|Sign in|Oturum aç|Giriş)\s*$", re.I)
ORCID_AUTHORIZE_BUTTON = re.compile(r"^\s*(Authorize access|Authorize|Yetki ver|İzin ver)\s*$", re.I)
ORCID_BAD_CREDENTIALS = ("incorrect", "couldn't sign you in", "could not sign you in", "invalid email",
                         "invalid username", "hatalı", "geçersiz")
ORCID_TWO_FACTOR = ("two-factor", "2fa", "authentication code", "doğrulama kodu", "verification code")


@dataclass(frozen=True)
class OrcidEntry:
    start_url: str
    orcid_buttons: tuple[str, ...] = ()  # platform sayfasındaki ORCID düğmesi (sırayla denenir)
    landing_url: str | None = None  # girişten sonra erişim değerlendirmesi için açılacak sayfa


ORCID_PLATFORMS = {
    "dergipark": OrcidEntry(start_url="https://dergipark.org.tr/tr/oauth/orcid",
                            landing_url="https://dergipark.org.tr/tr/user/panel"),
    # Hocaların dergi dizinini kontrol ettiği site (Yol 1). Giriş sayfası WoS ile aynı Clarivate ORCID düğmesini kullanır.
    "mjl": OrcidEntry(
        start_url="https://mjl.clarivate.com/login;createAccount=false;referrer=%2Fhome",
        orcid_buttons=("button.share-btn-orcid", "button[title*='ORCID' i]", "a[href*='orcid' i]"),
        landing_url="https://mjl.clarivate.com/home",
    ),
    "wos": OrcidEntry(
        start_url="https://access.clarivate.com/login?app=wos",
        orcid_buttons=("button.share-btn-orcid", "button[title*='ORCID' i]", "a[href*='orcid' i]"),
        landing_url="https://www.webofscience.com/wos/woscc/basic-search",
    ),
}


class Outcome(str, Enum):
    OK = "ok"  # giriş yapıldı (erişim düzeyi status.access'te)
    CONSENT = "consent_required"  # ORCID izin ekranı: kullanıcı gömülü tarayıcıda onaylamalı
    TWO_FACTOR = "two_factor"  # ORCID iki adımlı doğrulama kodu istiyor
    CREDENTIALS_REQUIRED = "credentials_required"  # kimlik sunucusu şifre istedi ama şifre verilmedi
    CAPTCHA = "captcha"  # insan doğrulaması: kullanıcı tamamlamalı
    BAD_CREDENTIALS = "invalid_credentials"
    NOT_SUPPORTED = "not_supported"  # platform ORCID desteklemiyor (Scopus)
    TIMEOUT = "timeout"
    ERROR = "error"


OUTCOME_TEXT = {
    Outcome.CONSENT: "ORCID izin ekranı açık: gömülü tarayıcıda 'Authorize access'e basın, sonra 'Girişi kontrol et'.",
    Outcome.TWO_FACTOR: "ORCID iki adımlı doğrulama kodu istiyor: kodu gömülü tarayıcıda girin.",
    Outcome.CAPTCHA: "İnsan doğrulaması istendi: gömülü tarayıcıda doğrulamayı tamamlayın.",
    Outcome.BAD_CREDENTIALS: "ORCID e-posta/ORCID iD veya şifre hatalı.",
    Outcome.TIMEOUT: "Giriş zaman aşımına uğradı: gömülü tarayıcıdan durumu kontrol edin.",
}


@dataclass
class LoginResult:
    database: str
    outcome: Outcome
    detail: str
    status: dict | None = None
    steps: list[str] = field(default_factory=list)  # hangi adımlar uygulandı (şeffaflık / hata ayıklama)


def _already_in(page: Page, db_key: str) -> bool:
    url = page.url
    return DATABASES[db_key].domain in url and not any(p in url for p in ("/login", "oauth/orcid"))


def _click_first(page: Page, selectors: tuple[str, ...], wait_s: int = 15) -> str | None:
    """ORCID düğmesini bulur; tek sayfa uygulamalarında (Angular) düğme geç çizildiği için bekler."""
    try:
        page.wait_for_selector(", ".join(selectors), state="visible", timeout=wait_s * 1000)
    except Exception:  # noqa: BLE001  rol tabanlı yedek aşağıda denenir
        pass
    for sel in selectors:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            return sel
    loc = page.get_by_role("button", name=re.compile("orcid", re.I))
    if loc.count():
        loc.first.click()
        return "role=button[name~=orcid]"
    return None


def _orcid_signin(page: Page, email: str, password: str) -> None:
    page.locator(ORCID_USER_INPUT).first.fill(email)
    page.locator(ORCID_PASSWORD_INPUT).first.fill(password)
    button = page.get_by_role("button", name=ORCID_SUBMIT)
    if button.count():
        button.first.click()
    else:
        page.locator(ORCID_PASSWORD_INPUT).first.press("Enter")


def _body(page: Page) -> str:
    try:
        return page.inner_text("body", timeout=5_000).lower()
    except Exception:  # noqa: BLE001  sayfa yönlenirken okunamayabilir
        return ""


def _drive(page: Page, db_key: str, email: str, password: str, authorize: bool,
           steps: list[str], timeout_s: int = 120) -> Outcome:
    """Sayfanın o anki durumuna göre bir sonraki adımı uygulayan durum makinesi."""
    submitted = False
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(1.5)
        url = page.url
        if ORCID_SIGNIN in url:
            body = _body(page)
            if submitted:
                if any(p in body for p in ORCID_TWO_FACTOR):
                    return Outcome.TWO_FACTOR
                if any(p in body for p in ORCID_BAD_CREDENTIALS):
                    return Outcome.BAD_CREDENTIALS
                continue
            if page.locator(ORCID_USER_INPUT).count():
                dismiss_overlays(page)
                _orcid_signin(page, email, password)
                submitted = True
                steps.append("orcid.org giriş formu dolduruldu")
        elif ORCID_AUTHORIZE in url:
            if not authorize:
                return Outcome.CONSENT
            button = page.get_by_role("button", name=ORCID_AUTHORIZE_BUTTON)
            if button.count():
                button.first.click()
                steps.append("ORCID izin ekranı kullanıcı onayıyla geçildi")
                time.sleep(3)
        elif detect_challenge(page):
            return Outcome.CAPTCHA
        elif _already_in(page, db_key):
            return Outcome.OK
    return Outcome.TIMEOUT


def login_with_orcid(db_key: str, email: str, password: str, authorize: bool = False) -> LoginResult:
    if db_key not in ORCID_PLATFORMS:
        return LoginResult(db_key, Outcome.NOT_SUPPORTED,
                           f"{DATABASES[db_key].name} ORCID ile girişi desteklemiyor; kurum girişini kullanın.")
    entry, db, steps = ORCID_PLATFORMS[db_key], DATABASES[db_key], []
    with shared_context() as ctx:
        page = find_page(ctx, db) or ctx.new_page()
        remember_tab(ctx, db, page)
        page.bring_to_front()
        try:
            page.goto(entry.start_url, wait_until="domcontentloaded", timeout=60_000)
            time.sleep(3)
            if _already_in(page, db_key):  # oturum çerezi hâlâ geçerli: giriş sayfası doğrudan siteye yönlendi
                steps.append("oturum zaten açık")
                outcome = Outcome.OK
            else:
                if entry.orcid_buttons and ORCID_SIGNIN not in page.url and ORCID_AUTHORIZE not in page.url:
                    dismiss_overlays(page)
                    clicked = _click_first(page, entry.orcid_buttons)
                    if not clicked:
                        return LoginResult(db_key, Outcome.ERROR, "Sayfada ORCID ile giriş düğmesi bulunamadı.",
                                           steps=steps)
                    steps.append(f"ORCID düğmesine basıldı ({clicked})")
                outcome = _drive(page, db_key, email, password, authorize, steps)
        except Exception as e:  # noqa: BLE001
            return LoginResult(db_key, Outcome.ERROR, f"Giriş sırasında hata: {type(e).__name__}", steps=steps)

        if outcome != Outcome.OK:
            status = save_status(db_key, False, "orcid", OUTCOME_TEXT.get(outcome, outcome.value), page.url)
            return LoginResult(db_key, outcome, status["detail"], status, steps)
        if entry.landing_url:
            page.goto(entry.landing_url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_load_state("networkidle", timeout=30_000)
            time.sleep(2)
        status = check_page(page, db_key, method="orcid")
        steps.append(f"erişim değerlendirildi: {status['access'] or 'yok'}")
        return LoginResult(db_key, Outcome.OK if status["logged_in"] else Outcome.ERROR, status["detail"], status, steps)


def login_all(email: str, password: str, databases: list[str], authorize: bool = False) -> list[LoginResult]:
    """Seçilen platformlara sırayla ORCID ile giriş. İlk platformdan sonra ORCID oturumu açık olduğu için
    sonrakiler şifre sormaz; ilk platformda şifre hatalıysa diğerleri denenmez (hesap kilitlenmesin)."""
    results = []
    for key in databases:
        result = login_with_orcid(key, email, password, authorize)
        results.append(result)
        if result.outcome in (Outcome.BAD_CREDENTIALS, Outcome.TWO_FACTOR, Outcome.CAPTCHA):
            break
    return results
