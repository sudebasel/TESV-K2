"""WoS / Scopus / DergiPark girişi: paylaşımlı tarayıcı üzerinden oturum açma.

Üç yol: ORCID ile otomatik giriş (DergiPark + WoS), kurum girişi (Scopus), gömülü tarayıcıda elle giriş.
Şifreler istek gövdesinde gelir, yalnızca giriş süresince bellekte tutulur; kaydedilmez ve loglanmaz.
"""
import re
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, SecretStr

from app.config import get_settings
from app.services.dbsession import browser
from app.services.dbsession import institution, orcid, validate
from app.services.dbsession.browser import DbLoginRequired

router = APIRouter(prefix="/db-session", tags=["WoS / Scopus girişi"])
DbKey = Literal["wos", "scopus", "dergipark", "mjl"]


def login_gate_active() -> bool:
    s = get_settings()
    return s.require_db_login and s.scholar_provider != "mock"


def ensure_db_session() -> None:
    """Yayın/atıf taraması ve kanıt üretimi öncesi çağrılır (mock modda atlanır)."""
    if login_gate_active():
        browser.require_login()


def _call(fn, *args):
    try:
        return fn(*args)
    except DbLoginRequired as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:  # noqa: BLE001  tarayıcıya ulaşılamadı vb.
        raise HTTPException(503, f"Paylaşımlı tarayıcıya ulaşılamadı: {e}") from e


@router.get("")
def overview():
    s = get_settings()
    return {
        "novnc_url": s.novnc_public_url,
        "login_required": login_gate_active(),
        "mock_mode": s.scholar_provider == "mock",
        "browser_ready": browser.browser_available(),
        "databases": [browser.get_status(k) for k in browser.DATABASES],
    }


class OrcidLoginRequest(BaseModel):
    email: str = Field(..., description="ORCID'e kayıtlı e-posta ya da ORCID iD (0000-0000-0000-0000)")
    password: SecretStr  # loglarda/hata mesajlarında '**********' görünür
    databases: list[Literal["mjl", "dergipark", "wos"]] = ["mjl", "dergipark", "wos"]
    authorize: bool = Field(False, description="ORCID 'Authorize access' izin ekranını kullanıcı adına onayla")


class InstitutionLoginRequest(BaseModel):
    email: str = Field(..., description="Kurumsal e-posta (ör. ad.soyad@mehmetakif.edu.tr)")
    password: SecretStr  # kurumsal E-POSTA şifresi (ORCID şifresi değil)


def _login_out(r: orcid.LoginResult) -> dict:
    return {"database": r.database, "outcome": r.outcome.value, "detail": r.detail, "status": r.status,
            "steps": r.steps}


@router.post("/orcid-login")
def orcid_login(req: OrcidLoginRequest):
    """ORCID bilgileriyle DergiPark ve Web of Science'a sırayla giriş (paylaşımlı tarayıcıda)."""
    results = _call(orcid.login_all, req.email, req.password.get_secret_value(), list(req.databases), req.authorize)
    return {"results": [_login_out(r) for r in results]}


@router.post("/scopus/institution-login")
def scopus_institution_login(req: InstitutionLoginRequest):
    """Scopus ORCID desteklemez: Elsevier -> kurum kimlik sunucusu (SSO) üzerinden giriş."""
    return _login_out(_call(institution.login_scopus, req.email, req.password.get_secret_value()))


@router.post("/wos/institution-login")
def wos_institution_login(req: InstitutionLoginRequest):
    """Web of Science: Clarivate -> YETKİM -> kurum kimlik sunucusu (SSO) üzerinden giriş."""
    return _login_out(_call(institution.login_wos, req.email, req.password.get_secret_value()))


@router.post("/{db}/open")
def open_login(db: DbKey):
    return _call(browser.open_login, db)


@router.post("/{db}/check")
def check_login(db: DbKey):
    return _call(browser.check_login, db)


@router.post("/{db}/confirm")
def confirm_login(db: DbKey):
    return _call(browser.confirm_login, db)


@router.post("/{db}/logout")
def logout(db: DbKey):
    return browser.logout(db)


class GotoRequest(BaseModel):
    url: str


@router.post("/{db}/goto")
def goto(db: DbKey, req: GotoRequest):
    if browser.DATABASES[db].domain not in req.url:
        raise HTTPException(400, "Yalnızca ilgili veri tabanı adresleri açılabilir.")
    return _call(browser.goto, db, req.url)


class CaptureRequest(BaseModel):
    label: str
    name: str = "kanit"
    data_year: int | None = Field(None, description="Verilirse filtreler görüntüde OCR ile kontrol edilir (WoS/Scopus)")
    author_surname: str | None = Field(None, description="Başvuru sahibinin soyadı (kendine atıf filtresi kontrolü)")


@router.post("/{db}/capture")
def capture(db: DbKey, req: CaptureRequest):
    """Yönlendirmeli adım: kullanıcının tarayıcıda ulaştığı ekranı URL damgalı kanıt olarak kaydeder.

    ``data_year`` + ``author_surname`` verilirse yanıttaki ``check`` alanı kılavuzun istediği filtrelerden hangilerinin
    görüntüde okunduğunu bildirir. Kontrol uyarı niteliğindedir (OCR yanılabilir); görüntü her durumda kaydedilir.
    """
    if not browser.get_status(db)["logged_in"]:
        raise HTTPException(409, "Önce giriş yapılmalı.")
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", req.name)[:60]
    out = Path(get_settings().data_dir) / "captures" / f"{db}_{safe}_{datetime.now():%Y%m%d_%H%M%S}.png"
    path = _call(browser.capture_current, db, out, req.label)
    return {"file": str(path.relative_to(get_settings().data_dir)), "check": _check_capture(db, path, req)}


def _check_capture(db: str, path: Path, req: CaptureRequest) -> dict | None:
    if db not in browser.CITATION_DATABASES or not (req.data_year and req.author_surname):
        return None
    try:
        result = validate.validate_citation_report(path, db, req.data_year, req.author_surname)
    except Exception as e:  # noqa: BLE001  OCR çalışmasa da kaydedilen görüntü geçerlidir
        return {"ok": None, "found": [], "missing": [], "detail": f"OCR kontrolü yapılamadı ({type(e).__name__})."}
    return {"ok": result.ok, "found": result.found, "missing": result.missing, "detail": result.summary()}
