"""Tarama -> belge hazırlama -> eksik belgeyi tamamlama akışı (mock veri, SQLite, Celery anında çalışır)."""
import io
import zipfile
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import get_settings
from app.main import app
from app.pipeline import store
from app.pipeline.mock_evidence import draw_article
from app.services.dbsession import browser
from app.services.dbsession.browser import DbLoginRequired
from app.services.scholar.mock_provider import MockProvider
from app.worker import celery_app

AUTHOR = {"scholar_id": "MOCK_AY_MAKU", "author_name": "Ahmet Yılmaz", "data_year": 2026}


@pytest.fixture
def api(isolated, monkeypatch):
    monkeypatch.setattr(isolated, "scholar_provider", "mock")
    monkeypatch.setattr(browser, "browser_available", lambda: False)
    monkeypatch.setattr(celery_app.conf, "task_always_eager", True)
    return TestClient(app)


def _scan(api, kind):
    return api.get(f"/api/scans/{api.post('/api/scans', json={'kind': kind, **AUTHOR}).json()['job_id']}").json()


def _prepare(api, kind, **kw):
    job_id = api.post("/api/jobs", json={"kind": kind, **AUTHOR, **kw}).json()["job_id"]
    return api.get(f"/api/jobs/{job_id}").json()


def _record(job, key):
    return next(r for r in job["result"]["records"] if r["key"] == key)


def _pages(rel):
    with pymupdf.open(get_settings().data_dir / rel) as doc:
        return [p.get_text() for p in doc]


def test_mock_data_has_an_example_for_every_rule(api):
    rows = {(r["cited"]["id"], r["citing"]["id"]): r["evaluation"] for r in _scan(api, "citations")["result"]["citations"]}
    decision = {k: v["decision"] for k, v in rows.items()}
    assert decision["p6", "c3"] == "rejected"  # atıfı yapan bildiri
    assert decision["p7", "c5"] == "accepted" and "bildiri" in rows["p7", "c5"]["reasons"][0]  # bildiriye makale atıfı
    assert decision["p6", "c4"] == decision["p5", "c6"] == decision["p6", "c10"] == decision["p6", "c11"] == "rejected"
    assert decision["p5", "c7"] == decision["p6", "c12"] == decision["p6", "c13"] == "manual_check"
    assert decision["p5", "c14"] == decision["p5", "c15"] == "accepted"
    assert {e["index"] for e in rows.values()} >= {"SCIE", "SSCI", "ESCI", "SCOPUS", "TR_DIZIN", "OTHER_INTERNATIONAL"}


def test_articles_one_pdf_per_record_and_zip(api):
    job = _prepare(api, "articles")
    assert job["state"] == "SUCCESS" and job["progress"] == 100
    p1 = _record(job, "p1")
    assert p1["status"] == "done" and len(_pages(p1["file"])) == 3  # ilk sayfa, dizin, kurul (kılavuz s.4-5)
    with pymupdf.open(get_settings().data_dir / p1["file"]) as doc:
        marked = " ".join(doc[0].get_textbox(a.rect) for a in doc[0].annots())
        assert "2026" in marked and "Yılmaz" in marked
    zipped = api.get(f"/api/files/{job['result']['zip_file']}")
    names = zipfile.ZipFile(io.BytesIO(zipped.content)).namelist()
    assert sorted(names) == sorted(f"makaleler/{Path(r['file']).name}" for r in job["result"]["records"] if r["file"])
    assert "attachment" in zipped.headers["content-disposition"]
    preview = api.get(f"/api/files/{p1['file']}")
    assert preview.headers["content-type"] == "application/pdf" and "content-disposition" not in preview.headers


def test_failed_item_does_not_stop_the_others(api):
    job = _prepare(api, "articles")
    status = {r["key"]: r["status"] for r in job["result"]["records"]}
    assert status["p8"] == status["p3"] == "needs_action" and status["p1"] == status["p2"] == "done"
    assert _record(job, "p8")["file"] is None  # eksik dosya sessizce üretilmez
    assert "bekliyor" in job["message"]


def test_uploaded_article_pdf_completes_the_record(api, tmp_path):
    job = _prepare(api, "articles", item_ids=["p8"])
    p8 = next(p for p in MockProvider().list_publications("MOCK_AY_MAKU") if p.id == "p8")
    pdf = draw_article(p8, None, tmp_path / "x.pdf")
    form = {"job_id": job["job_id"], "record": 1, "item": 1}
    assert api.post("/api/uploads", data=form, files={"file": ("a.pdf", b"%PDF-bozuk")}).status_code == 422
    assert api.post("/api/uploads", data=form, files={"file": ("a.pdf", b"merhaba")}).status_code == 422
    r = api.post("/api/uploads", data=form, files={"file": ("../../makale.pdf", pdf.read_bytes())})
    record = r.json()["result"]["records"][0]
    assert record["status"] == "done" and len(_pages(record["file"])) == 3  # 2 sayfalık PDF'ten yalnızca ilk sayfa
    assert r.json()["result"]["zip_file"]


def test_reference_not_found_then_marked_page_used_as_is(api, tmp_path):
    job = _prepare(api, "citations", item_ids=["p5::c14"])
    record = job["result"]["records"][0]
    assert [i["status"] for i in record["items"]] == ["upload", "done", "done"]
    c14 = next(w for p in MockProvider().list_publications("MOCK_AY_MAKU")
               for w in MockProvider().list_citing_works(p, 2026) if w.id == "c14")
    data = draw_article(c14, None, tmp_path / "x.pdf").read_bytes()
    form = {"job_id": job["job_id"], "record": 1, "item": 1}
    again = api.post("/api/uploads", data=form, files={"file": ("a.pdf", data)}).json()
    assert again["result"]["records"][0]["status"] == "needs_action"  # yayın bu PDF'te yok: tamamlandı sayılmaz
    done = api.post("/api/uploads", data={**form, "as_is": "true"}, files={"file": ("a.pdf", data)}).json()
    assert done["result"]["records"][0]["status"] == "done"
    assert done["result"]["records"][0]["items"][0]["evidence"]["note"] == "Elle yüklenen belge."


def test_guided_step_capture_and_image_upload(api):
    job = _prepare(api, "articles", item_ids=["p3"])
    record = job["result"]["records"][0]
    guided = [i for i in record["items"] if i["status"] == "guided"]
    assert len(guided) == 2 and all(i["instructions"] for i in guided)
    base = f"/api/jobs/{job['job_id']}/records/1/items"
    assert api.post(f"{base}/{guided[0]['id']}/open").json()["opened"] == "https://example.org/"
    r = api.post(f"{base}/{guided[0]['id']}/capture", json={}).json()
    assert r["job"]["result"]["records"][0]["status"] == "needs_action"
    image = io.BytesIO()
    Image.new("RGB", (400, 300), "white").save(image, "JPEG")
    r = api.post("/api/uploads", data={"job_id": job["job_id"], "record": 1, "item": guided[1]["id"]},
                 files={"file": ("kurul.jpg", image.getvalue())}).json()
    record = r["result"]["records"][0]
    assert record["status"] == "done" and len(_pages(record["file"])) == 4


def test_additional_list_page_is_appended(api):
    job = _prepare(api, "articles", item_ids=["p1"])
    url = f"/api/jobs/{job['job_id']}/records/1/items/2/capture"
    r = api.post(url, json={"append": True}).json()
    assert len(_pages(r["job"]["result"]["records"][0]["file"])) == 4


def test_finalize_with_missing_documents_is_marked_partial(api):
    job = _prepare(api, "articles", item_ids=["p3"])
    r = api.post(f"/api/jobs/{job['job_id']}/records/1/finalize").json()
    assert r["result"]["records"][0]["status"] == "partial" and len(_pages(r["result"]["records"][0]["file"])) == 2


def test_same_citing_work_for_two_publications_is_two_records(api):
    job = _prepare(api, "citations", item_ids=["p6::c1", "p7::c1"])
    assert [r["key"] for r in job["result"]["records"]] == ["p6::c1", "p7::c1"]
    files = {r["file"] for r in job["result"]["records"]}
    assert len(files) == 2 and all("/atiflar/" in f for f in files)


def test_rejected_rows_are_never_prepared(api):
    job = _prepare(api, "citations", item_ids=["p6::c3", "p6::c4"])
    assert job["state"] == "FAILURE" and "hazırlanabilecek kayıt yok" in job["message"]


def test_manual_fix_recomputes_decision_with_the_rules(api):
    row = next(r for r in _scan(api, "citations")["result"]["citations"] if r["citing"]["id"] == "c12")
    body = {"citation": row, "author_name": AUTHOR["author_name"], "data_year": 2026}
    r = api.post("/api/evaluate", json={**body, "fix": {"work_type": "journal_article", "index": "SCIE"}}).json()
    assert r["evaluation"]["decision"] == "accepted" and r["citing"]["journal"]["indexes"] == ["SCIE"]
    r = api.post("/api/evaluate", json={**body, "fix": {"work_type": "proceedings"}}).json()
    assert r["evaluation"]["decision"] == "rejected"
    # Düzeltme belge hazırlamada sunucuda yeniden uygulanır
    job = _prepare(api, "citations", item_ids=["p6::c12"],
                   fixes={"p6::c12": {"work_type": "journal_article", "index": "SCIE"}})
    assert job["result"]["records"][0]["status"] == "done"


def test_history_lists_only_own_prepare_jobs(api):
    _scan(api, "articles")
    job = _prepare(api, "articles", item_ids=["p1"])
    history = api.get("/api/jobs", params={"scholar_id": "MOCK_AY_MAKU"}).json()
    assert [(h["job_id"], h["done_count"], h["record_count"]) for h in history] == [(job["job_id"], 1, 1)]
    assert api.get("/api/jobs", params={"scholar_id": "BASKA"}).json() == []


def test_running_job_cannot_be_edited(api):
    job = _prepare(api, "articles", item_ids=["p3"])
    store.save(job["job_id"], state="PROGRESS")
    assert api.post(f"/api/jobs/{job['job_id']}/records/1/finalize").status_code == 409


def test_interrupted_jobs_are_closed_on_worker_start(isolated):
    running, queued = store.create("prepare", "articles"), store.create("prepare", "articles")
    store.save(running.id, state="PROGRESS")
    assert store.fail_interrupted() == 1
    assert store.get(running.id).state == "FAILURE" and store.get(queued.id).state == "PENDING"


def test_queue_down_gives_503_not_a_hanging_job(api, monkeypatch):
    def down(*a, **kw):
        raise ConnectionError("redis")

    monkeypatch.setattr("app.pipeline.tasks.prepare_articles.apply_async", down)
    assert api.post("/api/jobs", json={"kind": "articles", **AUTHOR}).status_code == 503
    assert api.get("/api/jobs").json()[0]["state"] == "FAILURE"


def test_expired_session_fails_job_with_login_code(api, monkeypatch):
    """Redis'te 'giriş var' yazsa da oturum canlı yoklanır; düşmüşse iş başlamaz."""
    monkeypatch.setattr(get_settings(), "scholar_provider", "playwright")
    monkeypatch.setattr(browser, "any_logged_in", lambda: ["mjl"])
    monkeypatch.setattr(browser, "get_status", lambda db: {"logged_in": True, "access": "full"})

    def expired(db):
        raise DbLoginRequired("süre doldu")

    monkeypatch.setattr(browser, "ensure_fresh_session", expired)
    job = _prepare(api, "articles")
    assert job["state"] == "FAILURE" and job["error_code"] == "db_login_required"


def test_unknown_ids_are_404(api):
    assert api.get("/api/jobs/yok").status_code == 404
    assert api.get("/api/scans/yok").status_code == 404
    assert api.post("/api/jobs/yok/records/1/items/1/open").status_code == 404
    assert api.post("/api/uploads", data={"job_id": "yok", "record": 1, "item": 1},
                    files={"file": ("a.pdf", b"%PDF-")}).status_code == 404


def test_goto_accepts_only_the_databases_own_host(api):
    for url in ("https://evil.example/?webofscience.com", "https://webofscience.com.evil.example/", "http://webofscience.com/"):
        assert api.post("/api/db-session/wos/goto", json={"url": url}).status_code == 400


def test_journal_evidence_runs_as_job_with_progress(api, monkeypatch):
    from app.services.journal_evidence.models import JournalEvidenceReport

    seen = []

    def collect(q, on_source=None):
        on_source(1, 5, "Scopus")
        seen.append(api.get("/api/journal-evidence/" + job_id()).json())
        return JournalEvidenceReport(query=q, title="Dergi", indexes=["SCIE"])

    def job_id():
        with store._session() as s:
            return s.query(store.JobRecord).one().id

    monkeypatch.setattr("app.services.journal_evidence.collector.collect_journal_evidence", collect)
    r = api.post("/api/journal-evidence", json={"issn": "0196-8904"}).json()
    assert seen[0]["state"] == "PROGRESS" and "Scopus" in seen[0]["message"] and 0 < seen[0]["progress"] < 100
    done = api.get(f"/api/journal-evidence/{r['job_id']}").json()
    assert done["state"] == "SUCCESS" and done["report"]["title"] == "Dergi"
    assert api.post("/api/journal-evidence", json={}).status_code == 422
