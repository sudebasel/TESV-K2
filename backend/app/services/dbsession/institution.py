"""Kurum girişi (SAML / SSO): Scopus'a MAKÜ hesabıyla giriş.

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

from playwright.sync_api import Page

from app.services.dbsession.browser import DATABASES, check_page, find_page, remember_tab, save_status, shared_context
from app.services.dbsession.orcid import LoginResult, Outcome
from app.services.journal_evidence.adaptive import detect_challenge, dismiss_overlays

SCOPUS_HOME = "https://www.scopus.com/pages/home"
ELSEVIER_ID = "id.elsevier.com"
EMAIL_INPUT = "input[type='email'], input#bdd-email, input[name='pf.username']"
CONTINUE_BUTTON = re.compile(r"^\s*(Continue|Devam)\s*$", re.I)
ORG_ACCESS = re.compile(r"Access through your organization|Kurumunuz aracılığıyla", re.I)
IDP_USER = "input[name='username'], input[name='j_username'], input[type='email'], input#username"
IDP_PASSWORD = "input[type='password']"
IDP_SUBMIT = re.compile(r"^\s*(Login|Log in|Sign in|Giriş|Giriş Yap|Oturum Aç)\s*$", re.I)
IDP_ERROR = ("incorrect username or password", "wrong username", "hatalı", "geçersiz", "invalid")


def _wait_for(page: Page, predicate, timeout_s: int) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(1)
    return False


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
            if page.locator(IDP_PASSWORD).count():
                if not password:
                    detail = "Kurum kimlik sunucusu şifre istiyor: gömülü tarayıcıda girin ya da kurum formunu kullanın."
                    status = save_status("scopus", False, "institution", detail, page.url)
                    return LoginResult("scopus", Outcome.CREDENTIALS_REQUIRED, detail, status, steps)
                page.locator(IDP_USER).first.fill(email)
                page.locator(IDP_PASSWORD).first.fill(password)
                submit = page.get_by_role("button", name=IDP_SUBMIT)
                (submit.first.click() if submit.count() else page.locator(IDP_PASSWORD).first.press("Enter"))
                steps.append("Kurum giriş formu dolduruldu")
            back = _wait_for(page, lambda: "scopus.com" in page.url and "id.elsevier" not in page.url, 60)
        except Exception as e:  # noqa: BLE001
            return LoginResult("scopus", Outcome.ERROR, f"Kurum girişi sırasında hata: {type(e).__name__}", steps=steps)

        if not back:
            body = page.inner_text("body").lower()
            outcome = (Outcome.CONSENT if "consent" in page.url  # SimpleSAML: bilgilerin Elsevier'e gönderilme onayı
                       else Outcome.CAPTCHA if detect_challenge(page)
                       else Outcome.BAD_CREDENTIALS if any(p in body for p in IDP_ERROR) else Outcome.TIMEOUT)
            detail = {Outcome.BAD_CREDENTIALS: "Kurum kullanıcı adı veya şifresi hatalı (e-posta şifrenizi kullanın).",
                      Outcome.CONSENT: "Kurum, bilgilerinizin (ad, e-posta, kurum) Elsevier'e gönderilmesi için onay istiyor: "
                                       "gömülü tarayıcıda onaylayın, sonra 'Girişi kontrol et'e basın.",
                      }.get(outcome, "Kurum girişi tamamlanamadı: gömülü tarayıcıdan devam edin.")
            status = save_status("scopus", False, "institution", detail, page.url)
            return LoginResult("scopus", outcome, detail, status, steps)
        page.wait_for_load_state("networkidle", timeout=30_000)
        status = check_page(page, "scopus", method="institution")
        return LoginResult("scopus", Outcome.OK if status["logged_in"] else Outcome.ERROR, status["detail"], status, steps)
