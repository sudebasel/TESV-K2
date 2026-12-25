"""Uyarlanabilir (adaptive) web kazıma araçları.

Sabit CSS seçicilerine bağımlı kalmamak için her bilgi birden fazla stratejiyle aranır ve hangisinin
işe yaradığı rapora yazılır (site değişince hangi adımın kırıldığı hemen görülür):
  1. Yapısal kaynak: URL parametresiyle doğrudan sonuç sayfası (ör. MJL ?issn=), bilinen sabit yollar.
  2. Anlamsal bulma: bağlantı/düğme METNİ (TR + EN eş anlamlılar) ile puanlama -> find_link.
  3. Metin ayrıştırma: görünen metinde "Etiket: değer" kalıpları -> labeled_value.
  4. Yönlendirmeli adım: hiçbiri olmazsa / CAPTCHA çıkarsa GuidedStepRequired -> kullanıcı gömülü
     tarayıcıda tamamlar. CAPTCHA ve bot korumaları ASLA otomatik geçilmeye çalışılmaz.

Kanıt görüntüsü (snap): çerez/popup katmanları kaldırılır, terimler sarı vurgulanıp kırmızı çerçevelenir,
ilk vurguya kaydırılır, ekran görüntüsünün üstüne kılavuz etiketi + URL + tarih damgalanır (kılavuz s.10/13).
"""
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import Page

from app.services.evidence.screenshot import stamp_header

# --------------------------------------------------------------------------- sayfa hazırlığı
# Önce "yalnızca gerekli / reddet" (gizlilik dostu), yoksa "kabul et"
CONSENT_SELECTORS = (
    "#onetrust-reject-all-handler",
    "button:has-text('Accept only necessary cookies')",
    "button:has-text('Reject Unnecessary Cookies')",
    "button:has-text('Yalnızca gerekli')",
    "button:has-text('Reddet')",
    "#usercentrics-root button:has-text('Deny')",
    "#usercentrics-cmp-ui button:has-text('Deny')",
    "#onetrust-accept-btn-handler",
    "button:has-text('Accept all cookies')",
    "button:has-text('Kabul Et')",
    "button:has-text('Kabul Ediyorum')",
)
# Kanıt görüntüsünü kirleten katmanlar (yalnızca görüntü için gizlenir, sayfaya başka müdahale yok)
OVERLAY_CSS = """
#onetrust-consent-sdk, #onetrust-banner-sdk, .onetrust-pc-dark-filter, #CybotCookiebotDialog,
.cc-window, .cookie-banner, [id*='cookie-consent' i], [class*='cookie-consent' i],
#usercentrics-root, #usercentrics-cmp-ui,
#_pendo-badge, [id^='pendo-'], ._pendo-step-container, .pendo-resource-center-badge-notification-bubble
{ display: none !important; }
"""
POPUP_CLOSE = ("[role='dialog'] button[aria-label*='close' i]", "[role='dialog'] button[aria-label*='kapat' i]",
               "button[title='Close']", "button[aria-label='Close']")
CHALLENGE_TEXT = ("gerçek kişi olduğunuzu doğrula", "verify you are human", "verifying you are human",
                  "checking your browser", "are you a robot", "robot olmadığınızı")
CHALLENGE_FRAMES = ("challenges.cloudflare.com", "recaptcha", "hcaptcha.com", "turnstile")


def settle(page: Page, idle_ms: int = 15_000, extra_s: float = 1.5) -> None:
    """Dinamik (SPA) sayfaların yüklenmesini bekler; networkidle gelmezse süre dolunca devam eder."""
    try:
        page.wait_for_load_state("networkidle", timeout=idle_ms)
    except Exception:  # noqa: BLE001  sürekli istek atan sayfalarda networkidle hiç gelmeyebilir
        pass
    time.sleep(extra_s)


def dismiss_overlays(page: Page) -> None:
    for sel in CONSENT_SELECTORS:
        try:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click(timeout=2_000)
                time.sleep(0.5)
                break
        except Exception:  # noqa: BLE001
            continue
    for sel in POPUP_CLOSE:
        try:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                loc.first.click(timeout=2_000)
        except Exception:  # noqa: BLE001
            continue
    try:
        page.add_style_tag(content=OVERLAY_CSS)
    except Exception:  # noqa: BLE001
        pass


def detect_challenge(page: Page) -> bool:
    """CAPTCHA / bot doğrulaması var mı? (Varsa otomasyon durur, kullanıcı tamamlar.)"""
    if any(k in f.url for f in page.frames for k in CHALLENGE_FRAMES):
        return True
    try:
        text = page.inner_text("body", timeout=3_000).lower()
    except Exception:  # noqa: BLE001
        return False
    return any(t in text for t in CHALLENGE_TEXT)


# --------------------------------------------------------------------------- metin yardımcıları
def fold(text: str) -> str:
    """Büyük/küçük harf ve Türkçe karakterden bağımsız karşılaştırma: 'Dizinler' == 'DİZİNLER' == 'dizinler'.

    Dergi adlarında "&" ile "and" birbirinin yerine kullanılır ("Information Processing & Management"
    Scopus'ta "Information Processing and Management" olarak geçer); bu yüzden "&" -> " and " çevrilir.
    """
    text = text.replace("&", " and ")
    text = text.replace("İ", "i").replace("I", "ı").lower()
    text = text.replace("ı", "i")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(text.split())


def labeled_value(text: str, labels: list[str]) -> str | None:
    """'Etiket: değer' ya da 'Etiket\\ndeğer' kalıbından değeri döndürür (ilk eşleşen etiket)."""
    for label in labels:
        m = re.search(rf"(?im)^\s*{re.escape(label)}\s*:?[ \t]*(.*)$", text)
        if not m:
            continue
        value = m.group(1).strip()
        if not value:  # değer bir sonraki boş olmayan satırda
            rest = text[m.end():].lstrip("\n")
            value = next((ln.strip() for ln in rest.splitlines() if ln.strip()), "")
        if value:
            return value
    return None


def issn_key(value: str | None) -> str:
    """'1300-0527' / '13000527' / '1300-052x' -> karşılaştırılabilir biçim; ISSN değilse ''."""
    key = re.sub(r"[^0-9Xx]", "", value or "").upper()
    return key if len(key) == 8 else ""


def year_ranges(text: str | None) -> list[tuple[int, int | None]]:
    """Kapsam metnindeki TÜM yıl aralıkları; bitişi açık olan (günümüz) aralığın sonu None'dır.

    'from 1996 to 2004, from 2018 to Present' -> [(1996, 2004), (2018, None)]; '2010, 2013-2015' -> [(2010, 2010), ...]
    """
    year = r"(?:19|20)\d{2}"
    pattern = rf"\b({year})\b(?:\s*(?:-|–|to)\s*(\b{year}\b|present|günümüz))?"
    return [(int(a), int(a) if not b else int(b) if b.isdigit() else None)
            for a, b in re.findall(pattern, text or "", re.I)]


def in_ranges(year: int, ranges: list[tuple[int, int | None]]) -> bool:
    return any(start <= year and (end is None or year <= end) for start, end in ranges)


def full_url(url: str | None) -> str | None:
    """Ekranda kısaltılarak yazılmış adres ('https://dergipark.org.tr/tr/pub/oku...') adres değildir -> None."""
    url = (url or "").strip()
    return None if not url or url.endswith(("...", "…")) else url


def find_link(page: Page, keywords: list[str], must_contain: str | None = None) -> str | None:
    """Sayfadaki bağlantıları METİN ve adresle puanlayıp en iyi eşleşeni döndürür.

    Tam metin eşleşmesi > metin içinde geçme > adreste geçme. Menü yapısı değişse de çalışır.
    """
    links = page.evaluate(
        "() => [...document.querySelectorAll('a[href]')].map(a => [a.innerText || a.textContent || a.title || '', a.href])"
    )
    keys = [fold(k) for k in keywords]
    best, best_score = None, 0
    for text, href in links:
        if must_contain and must_contain not in href:
            continue
        t, h = fold(text), fold(href)
        score = max((3 if t == k else 2 if k in t else 1 if k.replace(" ", "-") in h else 0) for k in keys)
        if score > best_score:
            best, best_score = href, score
    return best


_CLICK_MENU_JS = """
(words) => {
  const clean = s => (s || "").replace(/\\s+/g, " ").trim().toLowerCase();
  const items = [...document.querySelectorAll("a:not([href]), a[href='#'], a[href^='javascript:'], [role=menuitem]")];
  for (const word of words) {
    const hit = items.find(e => clean(e.textContent) === clean(word));
    if (hit) { hit.click(); return true; }
  }
  return false;
}
"""


_EXPAND_JS = """
() => {
  const closed = [...document.querySelectorAll(".collapse:not(.show), .panel-collapse:not(.in), details:not([open])")]
    .filter(e => !e.closest("nav, header, aside, [role=navigation]"));
  for (const e of closed) {
    if (e.tagName === "DETAILS") e.open = true;
    else { e.classList.add("show", "in"); e.style.display = "block"; e.style.height = "auto"; }
  }
  return closed.length;
}
"""


def expand_panels(page: Page) -> int:
    """Sayfanın kapalı bölümlerini (akordeon) açar: kapalı kurul listesinin görüntüsünde üye adı görünmez."""
    return page.evaluate(_EXPAND_JS)


def click_menu(page: Page, keywords: list[str], wait_s: float = 6) -> str | None:
    """Adresi olmayan (JavaScript ile çalışan) menü öğesine tıklar; açılan sayfanın adresini döndürür.

    Yalnızca metni TAM eşleşen öğeye tıklanır. Adres değişmezse None.
    """
    before = page.url
    if not page.evaluate(_CLICK_MENU_JS, keywords):
        return None
    end = time.monotonic() + wait_s
    while page.url.split("#")[0] == before.split("#")[0]:
        if time.monotonic() > end:
            return None
        page.wait_for_timeout(200)
    return page.url


# --------------------------------------------------------------------------- işaretleme + ekran görüntüsü
_MARK_JS = r"""
({terms, maxPerTerm}) => {
  const norm = s => s.toLocaleLowerCase('tr');  // Türkçe I/İ doğru küçülür, uzunluk korunur
  const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // Tam kelime: "Iran" eşleşir, "DEMİRKIRAN" eşleşmez (harf/rakam sınırı)
  const wordRe = needle => new RegExp(String.raw`(?<![\p{L}\p{N}])` + esc(needle) + String.raw`(?![\p{L}\p{N}])`, "u");
  const found = {};
  let anchor = null;  // görüntü, listedeki İLK bulunan terimin ilk vurgusuna kaydırılır
  // Kanıt vurgusu filtre/menü/form denetimlerine düşmesin (ör. MJL sol paneldeki dizin onay kutuları)
  const SKIP = "label, nav, aside, button, select, option, [role=navigation], [role=checkbox], mat-checkbox, input";
  const skip = el => el.closest(SKIP);
  const style = "background:#ffeb3b;color:inherit;outline:2px solid #e53935;outline-offset:1px;border-radius:2px";
  for (const term of terms) {
    found[term] = 0;
    if (!term) continue;
    const needle = norm(term), re = wordRe(needle);
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const hits = [];
    while (walker.nextNode() && hits.length < maxPerTerm) {
      const node = walker.currentNode, p = node.parentElement;
      if (!p || ["SCRIPT","STYLE","NOSCRIPT"].includes(p.tagName) || p.closest("mark[data-ev]") || skip(p)) continue;
      if (!p.offsetParent && getComputedStyle(p).position !== "fixed") continue;  // görünmeyen metin
      const m = re.exec(norm(node.nodeValue));
      if (m) hits.push([node, m.index]);
    }
    for (const [node, idx] of hits) {
      const r = document.createRange();
      r.setStart(node, idx); r.setEnd(node, idx + term.length);
      const m = document.createElement("mark"); m.dataset.ev = "1"; m.style.cssText = style;
      try { r.surroundContents(m); found[term]++; anchor = anchor || m; } catch (e) {}
    }
    if (!found[term]) {
      // Terim birden fazla öğeye bölünmüşse: terimi içeren EN KÜÇÜK öğeyi işaretle
      let best = null;
      for (const el of document.body.querySelectorAll("*")) {
        if (!el.offsetParent || ["SCRIPT","STYLE"].includes(el.tagName) || skip(el)) continue;
        const t = norm(el.innerText || "");
        if (re.test(t) && (!best || t.length < norm(best.innerText).length)) best = el;
      }
      // sınır: terimi içeren küçük bir kutu (ör. Scopus sorgu kutusu), sayfanın büyük bölümü değil
      if (best && norm(best.innerText).length < Math.max(needle.length * 4 + 40, 200)) {
        best.style.cssText += ";" + style; best.dataset.ev = "1"; found[term] = 1;
        anchor = anchor || best;
      }
    }
  }
  if (anchor) anchor.scrollIntoView({block: "center"});
  return found;
}
"""


def mark(page: Page, terms: list[str], max_per_term: int = 3) -> dict[str, int]:
    """Terimleri sarı vurgu + kırmızı çerçeveyle işaretler; {terim: adet} döndürür."""
    terms = [t for t in dict.fromkeys(t.strip() for t in terms if t and t.strip())]
    if not terms:
        return {}
    try:
        return page.evaluate(_MARK_JS, {"terms": terms, "maxPerTerm": max_per_term})
    except Exception:  # noqa: BLE001  işaretleme hatası kanıt görüntüsünü engellemez; rapor 'işaretlenemedi' der
        return {t: 0 for t in terms}


@dataclass
class Shot:
    file: str  # data_dir'e göre göreli yol
    label: str  # belge üzerindeki kırmızı açıklama (kılavuz ifadesi)
    url: str
    evidence: str  # EvidenceKind değeri
    highlighted: dict[str, int] = field(default_factory=dict)

    @property
    def missing(self) -> list[str]:
        return [t for t, n in self.highlighted.items() if not n]


_MARKED_SPAN_JS = """
() => {
  const r = [...document.querySelectorAll("[data-ev]")].map(e => e.getBoundingClientRect())
    .filter(b => b.height > 0).map(b => [b.top + window.scrollY, b.bottom + window.scrollY]);
  return r.length ? [Math.min(...r.map(x => x[0])), Math.max(...r.map(x => x[1]))] : null;
}
"""


def snap(page: Page, out_png: Path, data_dir: Path, label: str, evidence: str, terms: list[str],
         full_page: bool = False, max_height: int = 4_500, margin: int = 220, url: str | None = None) -> Shot:
    """İşaretle -> ekran görüntüsü -> URL/tarih/etiket damgası.

    full_page=False: ilk terimin vurgusuna kaydırılmış ekran görüntüsü.
    full_page=True : sayfanın TÜM işaretli bölgesi (en üst - en alt vurgu, + pay) tek görüntüde; vurgu
                     yoksa sayfanın üstü (url: site adres çubuğundan arama parametresini siliyorsa açılan adres). Yapışkan başlıklar içeriğe binmesin diye önce başa kaydırılır.
    """
    dismiss_overlays(page)
    found = mark(page, terms)
    time.sleep(0.4)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if full_page:
        page.evaluate("window.scrollTo(0, 0)")
        time.sleep(0.6)
        doc_h = page.evaluate("document.documentElement.scrollHeight")
        span = page.evaluate(_MARKED_SPAN_JS)
        top, bottom = (max(0, span[0] - margin), min(doc_h, span[1] + margin)) if span else (0, doc_h)
        height = min(bottom - top, max_height)
        width = page.viewport_size["width"] if page.viewport_size else 1440
        page.screenshot(path=str(out_png), full_page=True, clip={"x": 0, "y": top, "width": width, "height": height})
    else:
        page.screenshot(path=str(out_png))
    url = url or page.url
    stamp_header(out_png, url, label)
    return Shot(file=str(out_png.relative_to(data_dir)), label=label, url=url, evidence=evidence,
                highlighted=found)
