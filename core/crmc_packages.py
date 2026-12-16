"""
core/crmc_packages.py
=====================
Workstation'dan inen CRMC paket ZIP'lerini (/Volumes/CRMC_Inbox) okur, slips.pdf'leri
sipariş bloklarına ayırır, SKU'ya göre sıralar ve damgalı tek PDF (100 blokta bir dosya) üretir.

Inbox'a sadece okuma yapılır: hiçbir dosya silinmez, taşınmaz, yazılmaz.
Illustrator / sheet akışıyla ve Google Sheets ile ilgisi yoktur.
"""

from __future__ import annotations

import io
import json
import os
import pickle
import copy
import functools
import re
import threading
import time
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field, fields as dc_fields
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_INBOX = "/Volumes/CRMC_Inbox"
DEFAULT_PREFIXES = "crm,acry"
PRINTED_FILE = Path(__file__).parent.parent / "data" / "crmc_printed.json"
SHAPES_FILE = Path(__file__).parent.parent / "data" / "crmc_shapes.json"   # elle atanan SKU şekilleri
BRANDING_FILE = Path(__file__).parent.parent / "data" / "crmc_branding.json"   # markalama ayarları (sekmeden)
DEFAULT_LOGO = Path(__file__).parent.parent / "data" / "brand" / "ornament-village-logo.png"
DEFAULT_FOOTER_FONT = Path(__file__).parent.parent / "data" / "brand" / "Monotype-Corsiva-Bold.ttf"

SKIP_SUFFIXES = (".crdownload", ".tmp", ".part")
MIN_AGE_SEC = 10            # son 10 sn'de değişen ZIP henüz yazılıyor olabilir
STALE_MIN = 30              # en yeni ZIP bundan eskiyse "indirme duruyor olabilir"
ARCHIVE_DIR = "_basildi"    # bütün blokları basılmış ZIP'ler inbox içinde buraya taşınır (silinmez)
ARCHIVE_MIN_AGE_DAYS = 2    # bundan yeni ZIP'ler basılmış olsa da yerinde kalır
REPRINT_ARCHIVE_DAYS = 14   # "Tekrar bas": arşivden sadece bu kadar günlük ZIP'ler taranır (hepsi ~6 dk, 4 GB)
BLOCKS_PER_FILE = 100
OTHER_LABEL = "DİĞER SKU'LU BLOKLAR"

_ORDER_RE = re.compile(r"\b\d{3}-\d{7}-\d{7}\b")
# Kalem satırı "crmc2471 - (QTY: 1) - New Orleans". Adet 1'den büyükse Amazon yıldızla sarar:
# "(QTY: *4*)", "(QTY:*4*)", "(QTY: * 4 *)". Sadece parse_item_line kullanır.
_ITEM_RE = re.compile(r"^\s*(\S+?)\s*-\s*\(\s*QTY\s*:\s*\**\s*(\d+)\s*\**\s*\)\s*(?:-\s*)?(.*)$", re.IGNORECASE)
# Sayfa/satır sonunda bölünmüş kalem başı: "crmc2471 - (QTY:" veya "crmc2471 - (QTY: *4"
_ITEM_HEAD_RE = re.compile(r"^\s*\S+?\s*-\s*\(\s*QTY\b[^)]*$", re.IGNORECASE)
_QTY_WORD_RE = re.compile(r"\(\s*QTY\b", re.IGNORECASE)
# "N. ANAHTAR: değer"; aynı satırda birden çok alan olabilir: "1. NAME: Quin 2. YEAR: 2026"
_FIELD_RE = re.compile(r"(?:^|(?<=\s))(\d+)\.\s*([A-Z][A-Z0-9 /&'()-]*?)\s*:\s*")
_CHROME_SUFFIX_RE = re.compile(r"\s*\(\d+\)$")
_ZIP_DATE_RE = re.compile(r"^(\d{2})---(\d{2})\.(\d{2})---(\d{2})\.(\d{2})")
_NUM_SPLIT_RE = re.compile(r"(\d+)")


# ── Ayarlar ───────────────────────────────────────────────────────────────────

def inbox_path() -> Path:
    return Path(os.getenv("CRMC_INBOX_PATH") or DEFAULT_INBOX)


def sku_prefixes() -> tuple[str, ...]:
    raw = os.getenv("CRMC_SKU_PREFIXES") or DEFAULT_PREFIXES
    return tuple(p.strip().lower() for p in raw.split(",") if p.strip())


def is_listed_sku(sku: str, prefixes: tuple[str, ...]) -> bool:
    return str(sku).strip().lower().startswith(prefixes) if prefixes else False


def natural_key(text: str) -> tuple:
    """'crmc1246' → ('crmc', 1246, ''): sayısal kısımlar sayı olarak karşılaştırılır."""
    parts = _NUM_SPLIT_RE.split(str(text).lower())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p != "")


def package_id_from_name(filename: str) -> str:
    """'26---11.11---03.05---abc (1).zip' → '26---11.11---03.05---abc'"""
    stem = filename[:-4] if filename.lower().endswith(".zip") else filename
    return _CHROME_SUFFIX_RE.sub("", stem).strip()


def zip_datetime(filename: str) -> datetime | None:
    """ZIP adındaki 'YY---MM.DD---HH.MM' tarih-saatini okur."""
    m = _ZIP_DATE_RE.match(filename)
    if not m:
        return None
    yy, mo, dd, hh, mi = (int(g) for g in m.groups())
    try:
        return datetime(2000 + yy, mo, dd, hh, mi)
    except ValueError:
        return None


# ── Veri yapıları ─────────────────────────────────────────────────────────────

@dataclass
class Item:
    sku: str
    qty: int
    title: str = ""
    fields: dict = field(default_factory=dict)   # {"NAME": "Emily", "GIFT BOX": "Yes, ..."}

    @property
    def gift_box(self) -> bool:
        return str(self.fields.get("GIFT BOX", "")).strip().lower().startswith("yes")

    @property
    def personalization(self) -> dict:
        return {k: v for k, v in self.fields.items() if k != "GIFT BOX" and str(v).strip()}


@dataclass
class Block:
    package_id: str
    zip_name: str
    order_id: str | None
    pages: list[int]                 # slips.pdf içindeki 0 tabanlı sayfa indeksleri (bitişik)
    items: list[Item] = field(default_factory=list)
    ambiguous: bool = False          # label'sız sayfadan başlayan blok
    is_other: bool = False           # listede olmayan SKU içeriyor
    shape: str | None = None         # ROUND/HEART/MIXED/UNKNOWN; None = şekil atanmadı / sadece yabancı SKU
    shape_skus: dict = field(default_factory=dict)   # {"ROUND": [...], "HEART": [...], "UNKNOWN": [...]}

    @property
    def key(self) -> str:
        oid = self.order_id or f"?p{self.pages[0] + 1}"
        return f"{oid}|{self.package_id}"

    @property
    def skus(self) -> list[str]:
        return [i.sku for i in self.items]

    @property
    def first_sku(self) -> str:
        return self.items[0].sku if self.items else ""

    @property
    def sort_sku(self) -> str:
        """Sıralama SKU'su: en küçük SKU. Sheet'te (Render_Sheet.jsx) mix SKU sipariş en küçük SKU'sunun
        yerine toplu konuyor; slip de oraya düşsün (slipte ilk yazılan SKU olmayabilir)."""
        return min(self.skus, key=natural_key) if self.items else ""

    @property
    def has_personalization(self) -> bool:
        return any(i.personalization for i in self.items)

    @property
    def gift_box(self) -> bool:
        return any(i.gift_box for i in self.items)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def qty_total(self) -> int:
        return sum(i.qty for i in self.items)

    @property
    def multi_qty(self) -> str:
        """Adedi 1'den büyük kalemler: 'crmc2471 x4, crmc1 x3'; yoksa ''. Elle eşlemede dikkat ister."""
        return ", ".join(f"{i.sku} x{i.qty}" for i in self.items if i.qty > 1)


@dataclass
class Package:
    package_id: str
    zip_name: str
    mtime: float
    zip_path: Path
    blocks: list[Block] = field(default_factory=list)

    @property
    def slips(self) -> bytes:
        """slips.pdf hafızada tutulmaz (inbox 500 MB, arşivle 3.6 GB ediyordu); gerektiğinde ZIP'ten okunur."""
        return load_slips(self.zip_path)

    @property
    def dt(self) -> datetime:
        return zip_datetime(self.zip_name) or datetime.fromtimestamp(self.mtime)


@dataclass
class ScanResult:
    reachable: bool
    packages: list[Package] = field(default_factory=list)
    retry: list[dict] = field(default_factory=list)          # {"zip", "neden"}
    skipped: list[dict] = field(default_factory=list)        # bilgi: atlanan paketler
    warnings: list[dict] = field(default_factory=list)       # {"tür", "paket", "order_id", "detay"}
    newest_mtime: float | None = None
    error: str = ""

    @property
    def blocks(self) -> list[Block]:
        return [b for p in self.packages for b in p.blocks]


def _warn(kind: str, package: str = "", order_id: str | None = "", detail: str = "") -> dict:
    return {"tür": kind, "paket": package, "order_id": order_id or "", "detay": detail}


# ── slips.pdf ayrıştırma ──────────────────────────────────────────────────────

def _has_label(page) -> bool:
    """Sağ yarıda kargo label görseli var mı (gerçekte x0 ~411, genişlik ~340)."""
    half = float(page.width) / 2
    for img in page.images:
        x0 = float(img.get("x0", 0))
        width = float(img.get("x1", x0)) - x0
        if x0 >= half - 20 and width >= float(page.width) * 0.25:
            return True
    return False


def _left_lines(page) -> list[dict]:
    left = page.crop((0, 0, float(page.width) / 2, float(page.height)))
    return [ln for ln in left.extract_text_lines(strip=True, return_chars=False) if ln["text"]]


def parse_item_line(text: str) -> tuple[str, int, str] | None:
    """Kalem satırı → (sku, adet, başlık); kalem satırı değilse None. Yıldızlı adet de okunur."""
    m = _ITEM_RE.match(text or "")
    if not m:
        return None
    return m.group(1).strip(), int(m.group(2)), m.group(3).strip()


def _parse_items(pages_lines: list[list[dict]]) -> tuple[list[Item], list[str]]:
    """
    Kalem satırlarını ve 'N. ANAHTAR: değer' satırlarını sayfalar boyunca okur.
    Satıra kayan başlık/değer, hemen altındaki (araya boşluk girmeyen) satırlardan eklenir.
    Bölünmüş kalem başı ("crmc2471 - (QTY:") kalanını sonraki satırda (sayfa değişse de) arar.
    Dönüş: (kalemler, QTY içerip okunamayan satırlar).
    """
    items: list[Item] = []
    unread: list[str] = []
    head = None                # bölünmüş kalem başı, kalanı bekleniyor
    for lines in pages_lines:
        target = None          # ("title", item) | ("field", item, key) — devam satırı nereye
        prev = None
        for ln in lines:
            text = ln["text"]
            close = prev is not None and (ln["top"] - prev["bottom"]) <= max(6.0, (prev["bottom"] - prev["top"]) * 0.9)
            prev = ln
            parsed = parse_item_line(text)
            if parsed is None and head is not None:
                parsed = parse_item_line(f"{head} {text}")
                if parsed is not None:
                    head = None
            if parsed is None and _ITEM_HEAD_RE.match(text):
                if head is not None:
                    unread.append(head)
                head, target = text, None
                continue
            if parsed:
                item = Item(sku=parsed[0], qty=parsed[1], title=parsed[2])
                items.append(item)
                target = ("title", item)
                continue
            if _QTY_WORD_RE.search(text):
                unread.append(text)
            fields = list(_FIELD_RE.finditer(text))
            if fields and fields[0].start() == 0 and items:
                for f, nxt in zip(fields, fields[1:] + [None]):
                    key = f.group(2).strip()
                    items[-1].fields[key] = text[f.end():nxt.start() if nxt else None].strip()
                target = ("field", items[-1], key)
                continue
            if target and close:
                if target[0] == "title":
                    target[1].title = f"{target[1].title} {text}".strip()
                else:
                    _, it, key = target
                    it.fields[key] = f"{it.fields[key]} {text}".strip()
            else:
                target = None
    if head is not None:
        unread.append(head)
    return items, unread


def parse_slips(pdf_bytes: bytes, package_id: str, zip_name: str) -> tuple[list[Block], list[dict]]:
    """slips.pdf → bloklar. Label'lı sayfa blok başlatır, label'sız aynı order ID'li sayfa devamdır."""
    import pdfplumber

    blocks: list[Block] = []
    warnings: list[dict] = []
    block_lines: dict[int, list[list[dict]]] = {}

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for idx, page in enumerate(pdf.pages):
            lines = _left_lines(page)
            ids = list(dict.fromkeys(_ORDER_RE.findall("\n".join(ln["text"] for ln in lines))))
            oid = ids[0] if ids else None
            pno = f"sayfa {idx + 1}"
            if len(ids) > 1:
                warnings.append(_warn("Birden fazla order ID", package_id, oid, f"{pno}: {', '.join(ids)}"))
            if oid is None:
                warnings.append(_warn("Okunamayan order ID", package_id, "", pno))

            if _has_label(page):
                blocks.append(Block(package_id, zip_name, oid, [idx]))
            else:
                last = blocks[-1] if blocks else None
                if last and last.pages[-1] == idx - 1 and oid and last.order_id == oid:
                    last.pages.append(idx)
                else:
                    why = ("ilk sayfa label'sız" if not last
                           else f"label'sız, order ID önceki bloktan farklı ({last.order_id or '?'})")
                    warnings.append(_warn("Belirsiz sayfa", package_id, oid, f"{pno}: {why}; ayrı blok yapıldı"))
                    blocks.append(Block(package_id, zip_name, oid, [idx], ambiguous=True))
            block_lines.setdefault(id(blocks[-1]), []).append(lines)

    for b in blocks:
        b.items, unread = _parse_items(block_lines.get(id(b), []))
        for text in unread:
            warnings.append(_warn("Okunamayan SKU satırı", package_id, b.order_id, f"sayfa {b.pages[0] + 1}: {text}"))
        if not b.items:
            warnings.append(_warn("SKU okunamadı", package_id, b.order_id, f"sayfa {b.pages[0] + 1}"))
    return blocks, warnings


def _read_slips(raw: bytes) -> bytes | None:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for name in zf.namelist():
            if Path(name).name.lower() == "slips.pdf":
                return zf.read(name)
    return None


# ── Inbox tarama ──────────────────────────────────────────────────────────────

# Ağ paylaşımındaki her ZIP'i her taramada baştan okumak dakikalar sürüyordu (1700 ZIP ≈ 2 dk);
# her yeni panel oturumu da tarama başlattığı için taramalar üst üste biniyordu.
# Ayrıştırma sonucu (ad, boyut, tarih) anahtarıyla süreç içinde tutulur, sadece yeni/değişen ZIP okunur.
# Önbellekte sadece bloklar/uyarılar var, slips.pdf'in kendisi yok (Package.slips diskten okur).
_ZIP_CACHE: dict[tuple, tuple] = {}
_ZIP_CACHE_LOCK = threading.Lock()
# Aynı anda açılan iki oturum aynı ZIP'leri iki kez ayrıştırmasın: ikinci tarama birinciyi bekler
_SCAN_LOCK = threading.Lock()

# Önbellek diske de yazılır: panel yeniden başlayınca 450 inbox + 2500 arşiv ZIP'i baştan okumak dakikalar sürüyordu.
# Block/Item alanları değişirse imza tutmaz, dosya yok sayılır ve baştan ayrıştırılır.
PARSE_CACHE_FILE = Path(__file__).parent.parent / "data" / "crmc_parse_cache.pkl"
PARSE_CACHE_KEEP_DAYS = 45      # daha eski ZIP'lerin kaydı dosyadan atılır
_disk_cache_loaded = False
_disk_cache_dirty = False


def _cache_signature() -> tuple:
    return ("v1", tuple(f.name for f in dc_fields(Item)), tuple(f.name for f in dc_fields(Block)))


def _load_disk_cache() -> None:
    global _disk_cache_loaded
    if _disk_cache_loaded:
        return
    _disk_cache_loaded = True
    try:
        with open(PARSE_CACHE_FILE, "rb") as f:
            data = pickle.load(f)
        if data.get("sig") == _cache_signature():
            with _ZIP_CACHE_LOCK:
                for k, v in data["entries"].items():
                    _ZIP_CACHE.setdefault(k, v)
    except FileNotFoundError:
        pass
    except Exception:  # bozuk / eski biçim: yok say, baştan ayrıştırılır
        pass


def _save_disk_cache(now: float) -> None:
    global _disk_cache_dirty
    if not _disk_cache_dirty:
        return
    cutoff = now - PARSE_CACHE_KEEP_DAYS * 86400
    with _ZIP_CACHE_LOCK:
        entries = {k: v for k, v in _ZIP_CACHE.items() if k[2] >= cutoff}
        _disk_cache_dirty = False
    try:
        PARSE_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = PARSE_CACHE_FILE.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            pickle.dump({"sig": _cache_signature(), "entries": entries}, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, PARSE_CACHE_FILE)
    except OSError:
        pass  # önbellek yazılamazsa tarama yine çalışır


@functools.lru_cache(maxsize=8)
def _load_slips_cached(path: str, mtime: float) -> bytes | None:
    return _read_slips(Path(path).read_bytes())


def load_slips(zip_path: Path) -> bytes:
    """ZIP'teki slips.pdf. Bu arada arşive taşındıysa (_basildi) oradan okunur."""
    p = Path(zip_path)
    if not p.exists():
        alt = (p.parent.parent / p.name) if p.parent.name == ARCHIVE_DIR else (p.parent / ARCHIVE_DIR / p.name)
        if alt.exists():
            p = alt
    data = _load_slips_cached(str(p), p.stat().st_mtime)
    if data is None:
        raise FileNotFoundError(f"slips.pdf yok: {p.name}")
    return data


class SlipsByPackage(Mapping):
    """{package_id: slips.pdf bytes}; her paket sadece istendiğinde diskten okunur."""

    def __init__(self, packages):
        self._pkgs = {p.package_id: p for p in packages}

    def __getitem__(self, pid: str) -> bytes:
        return self._pkgs[pid].slips

    def __iter__(self):
        return iter(self._pkgs)

    def __len__(self) -> int:
        return len(self._pkgs)


def _parse_zip(p: Path, pkg_id: str, mtime: float):
    """(blocks, warns) ya da tekrar denenecekse neden metni. Bloklar kopya döner (sonradan değiştiriliyor)."""
    try:
        size = p.stat().st_size
    except OSError as e:
        return f"okunamadı ({e})"
    key = (p.name, size, mtime)
    with _ZIP_CACHE_LOCK:
        hit = _ZIP_CACHE.get(key)
    if hit is None:
        try:
            slips = _read_slips(p.read_bytes())
        except (zipfile.BadZipFile, OSError, EOFError) as e:
            return f"ZIP açılamadı ({type(e).__name__})"
        if slips is None:
            return "slips.pdf yok"
        try:
            blocks, warns = parse_slips(slips, pkg_id, p.name)
        except Exception as e:  # bozuk / yarım PDF
            return f"slips.pdf okunamadı ({type(e).__name__})"
        hit = (blocks, warns)
        global _disk_cache_dirty
        with _ZIP_CACHE_LOCK:
            _ZIP_CACHE[key] = hit
            _disk_cache_dirty = True
    blocks, warns = hit
    return copy.deepcopy(blocks), copy.deepcopy(warns)


def scan_inbox(path: Path | str | None = None, prefixes: tuple[str, ...] | None = None,
               now: float | None = None, include_archive: bool = False) -> ScanResult:
    """Inbox'ı okur (sadece okuma). Paketleri ayrıştırır, kopya order ID'lerde ilkini tutar.
    include_archive: basılıp taşınmış ZIP'lere (ARCHIVE_DIR) de bakar, tekrar baskı için; sadece son
    REPRINT_ARCHIVE_DAYS günün ZIP'leri (tarih dosya adından, eskilerine hiç dokunulmaz)."""
    path = Path(path) if path else inbox_path()
    prefixes = sku_prefixes() if prefixes is None else prefixes
    now = time.time() if now is None else now

    try:
        if not path.is_dir():
            return ScanResult(False, error=f"Inbox bulunamadı: {path}")
        # Orijinal 'x.zip', Chrome kopyası 'x (1).zip'den önce gelsin
        entries = list(path.iterdir())
        if include_archive and (path / ARCHIVE_DIR).is_dir():
            cutoff = datetime.fromtimestamp(now) - timedelta(days=REPRINT_ARCHIVE_DAYS)
            for a in (path / ARCHIVE_DIR).iterdir():
                adt = zip_datetime(a.name)
                if adt is None:
                    try:
                        adt = datetime.fromtimestamp(a.stat().st_mtime)
                    except OSError:
                        continue
                if adt >= cutoff:
                    entries.append(a)
        entries = sorted(entries, key=lambda p: (package_id_from_name(p.name), len(p.name), p.name))
    except OSError as e:
        return ScanResult(False, error=f"Inbox okunamadı: {path} ({e})")

    with _SCAN_LOCK:
        _load_disk_cache()
        try:
            return _scan_entries(entries, prefixes, now)
        finally:
            _save_disk_cache(now)


def _scan_entries(entries: list[Path], prefixes: tuple[str, ...], now: float) -> ScanResult:
    res = ScanResult(True)
    seen_pkg: set[str] = set()
    seen_orders: dict[str, str] = {}

    for p in entries:
        name = p.name
        low = name.lower()
        if name.startswith(".") or low.endswith(SKIP_SUFFIXES) or not low.endswith(".zip"):
            continue
        try:
            mtime = p.stat().st_mtime
        except OSError as e:
            res.retry.append({"zip": name, "neden": f"okunamadı ({e})"})
            continue
        res.newest_mtime = max(res.newest_mtime or mtime, mtime)
        if now - mtime < MIN_AGE_SEC:
            res.retry.append({"zip": name, "neden": "henüz yazılıyor olabilir"})
            continue

        pkg_id = package_id_from_name(name)
        if pkg_id in seen_pkg:
            res.skipped.append({"zip": name, "neden": "aynı paketin kopya indirmesi"})
            continue

        parsed = _parse_zip(p, pkg_id, mtime)
        if isinstance(parsed, str):
            res.retry.append({"zip": name, "neden": parsed})
            continue
        blocks, warns = parsed

        all_skus = [s for b in blocks for s in b.skus]
        if not any(is_listed_sku(s, prefixes) for s in all_skus):
            res.skipped.append({"zip": name, "neden": "listede SKU yok"})
            continue

        seen_pkg.add(pkg_id)
        res.warnings.extend(warns)
        pkg = Package(pkg_id, name, mtime, p)
        for b in blocks:
            b.is_other = not b.items or not all(is_listed_sku(s, prefixes) for s in b.skus)
            if b.order_id:
                if b.order_id in seen_orders:
                    res.warnings.append(_warn("Kopya order ID", pkg_id, b.order_id,
                                              f"ilk görüldüğü paket: {seen_orders[b.order_id]}; bu blok atlandı"))
                    continue
                seen_orders[b.order_id] = pkg_id
            pkg.blocks.append(b)
        res.packages.append(pkg)

    if res.newest_mtime and now - res.newest_mtime > STALE_MIN * 60:
        mins = int((now - res.newest_mtime) // 60)
        res.warnings.append(_warn("İndirme duruyor olabilir", "", "",
                                  f"en yeni ZIP {mins} dk önce geldi"))
    return res


# ── Şekil (ROUND / HEART) ─────────────────────────────────────────────────────
# Kaynak: AutoPrint template klasörleri (sadece okunur). <SKU>_template.ai veya <SKU>.ai.

ROUND, HEART, SNOWGLOBE, MIXED, UNKNOWN = "ROUND", "HEART", "SNOWGLOBE", "MIXED", "UNKNOWN"
SKU_SHAPES = (ROUND, HEART, SNOWGLOBE)          # tek SKU'nun alabileceği şekiller (elle atama dahil)
SHAPE_FOLDERS = {"round_ceramic": ROUND, "heart_ceramic": HEART, "snowglobe": SNOWGLOBE}
SHAPE_ORDER = {ROUND: 0, HEART: 1, MIXED: 2, SNOWGLOBE: 3, UNKNOWN: 4, None: 5}
SHAPE_LABEL = {ROUND: "R", HEART: "H", SNOWGLOBE: "SG", MIXED: "MIX", UNKNOWN: "?"}
SCOPES = {"all": "Hepsi", ROUND: "Sadece ROUND", HEART: "Sadece HEART"}
_TEMPLATE_SUFFIX_RE = re.compile(r"_template.*$", re.IGNORECASE)


def template_base() -> Path:
    """Sheet akışının kullandığı template kökü (TEMPLATE_BASE, core/jsx_trigger.py)."""
    from core.jsx_trigger import TEMPLATE_BASE
    return Path(TEMPLATE_BASE)


def template_sku(filename: str) -> str:
    """'CRMC1714 _template.ai' → 'crmc1714' (uzantısız, büyük/küçük harf duyarsız)."""
    stem = filename[:-3] if filename.lower().endswith(".ai") else filename
    return _TEMPLATE_SUFFIX_RE.sub("", stem).strip().lower()


def build_template_index(base: Path | str | None = None) -> dict[str, set[str]] | None:
    """{sku: {klasör adı, ...}}. Template kökü yoksa None (şekil özelliği kapalı)."""
    base = Path(base) if base else template_base()
    try:
        if not base.is_dir():
            return None
        index: dict[str, set[str]] = {}
        for folder in base.iterdir():
            if not folder.is_dir():
                continue
            for f in folder.iterdir():
                if f.suffix.lower() == ".ai" and not f.name.startswith("."):
                    index.setdefault(template_sku(f.name), set()).add(folder.name)
        return index
    except OSError:
        return None


@dataclass
class SkuShape:
    shape: str        # ROUND / HEART / UNKNOWN
    source: str       # klasör / elle / başlık / çakışma / yok
    detail: str = ""


def resolve_sku_shape(sku: str, title: str, index: dict[str, set[str]], manual: dict[str, str]) -> SkuShape:
    """Elle atama > template klasörü > slip başlığı ('başlıktan tahmin'). İki klasörde birden = çakışma."""
    key = sku.strip().lower()
    if manual.get(key) in SKU_SHAPES:
        return SkuShape(manual[key], "elle")
    folders = index.get(key, set())
    shapes = sorted({SHAPE_FOLDERS[f] for f in folders if f in SHAPE_FOLDERS})
    if len(shapes) > 1:
        return SkuShape(UNKNOWN, "çakışma", " + ".join(sorted(f for f in folders if f in SHAPE_FOLDERS)))
    if shapes:
        return SkuShape(shapes[0], "klasör")
    t = (title or "").lower()
    guesses = [sh for sh, word in ((ROUND, r"round"), (HEART, r"heart"), (SNOWGLOBE, r"snow\s?globe"))
               if re.search(rf"\b{word}\b", t)]
    if len(guesses) == 1:
        return SkuShape(guesses[0], "başlık", title)
    other = ", ".join(sorted(folders))
    return SkuShape(UNKNOWN, "yok", f"{other} klasöründe" if other else "template yok")


def assign_shapes(blocks: list[Block], prefixes: tuple[str, ...], index: dict[str, set[str]],
                  manual: dict[str, str]) -> dict[str, SkuShape]:
    """
    Her bloğa şekil sınıfı atar (sadece listedeki SKU'lar bakılır, yabancılar sınıfı etkilemez):
    UNKNOWN (en az biri belirsiz) > MIXED (birden çok şekil) > ROUND / HEART / SNOWGLOBE.
    Dönüş: {sku: SkuShape} (sekmedeki şekil kaynakları tablosu için).
    """
    seen: dict[str, SkuShape] = {}
    for b in blocks:
        groups: dict[str, list[str]] = {}
        for it in b.items:
            if not is_listed_sku(it.sku, prefixes):
                continue
            key = it.sku.lower()
            if key not in seen:
                seen[key] = resolve_sku_shape(it.sku, it.title, index, manual)
            lst = groups.setdefault(seen[key].shape, [])
            if key not in lst:
                lst.append(key)
        b.shape_skus = groups
        if not groups:
            b.shape = None
        elif UNKNOWN in groups:
            b.shape = UNKNOWN
        elif len(groups) > 1:
            b.shape = MIXED
        else:
            b.shape = next(iter(groups))
    return seen


def select_blocks(blocks: list[Block], scope: str) -> list[Block]:
    """'Sadece ROUND/HEART': karşı şekil dışarıda kalır; MIXED, SNOWGLOBE, UNKNOWN ve şekilsiz bloklar hep girer."""
    if scope not in (ROUND, HEART):
        return list(blocks)
    return [b for b in blocks if b.shape not in (ROUND, HEART) or b.shape == scope]


def load_manual_shapes(path: Path | None = None) -> dict[str, str]:
    try:
        data = json.loads(Path(path or SHAPES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k).lower(): v for k, v in data.items() if v in SKU_SHAPES}


def save_manual_shapes(shapes: dict[str, str], path: Path | None = None) -> None:
    path = Path(path or SHAPES_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k.lower(): v for k, v in sorted(shapes.items()) if v in SKU_SHAPES}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


# ── Sıralama ve uyarılar ──────────────────────────────────────────────────────

def sort_blocks(blocks: list[Block]) -> list[Block]:
    """
    Normal bloklar şekil bölümüne göre (ROUND, HEART, MIXED, SNOWGLOBE, UNKNOWN), bölüm içinde en küçük SKU
    (doğal) + order_id; 'diğer' bloklar aynı SKU kuralıyla en sonda. Şekil atanmadıysa sadece SKU sırası.
    """
    def k(b: Block):
        section = 0 if b.is_other else SHAPE_ORDER.get(b.shape, 5) if b.shape else 0
        return (b.is_other, section, natural_key(b.sort_sku), b.order_id or "", b.package_id, b.pages[0])
    return sorted(blocks, key=k)


def queue_warnings(scan_blocks: list[Block], candidate_blocks: list[Block],
                   queue: list[dict], prefixes: tuple[str, ...],
                   printed: dict | None = None) -> list[dict]:
    """
    - Kuyrukta olup hiçbir ZIP'te görünmeyen (listedeki SKU'lu) sipariş.
    - ZIP'te olup kuyrukta olmayan, kişiselleştirmeli blok (sadece basılacak adaylar).
    """
    warns = []
    zip_orders = {b.order_id for b in scan_blocks if b.order_id}
    # Basılıp ARCHIVE_DIR'e taşınan ZIP'lerin siparişleri taramada yok ama ZIP'i var
    zip_orders |= {k.split("|", 1)[0] for k in (printed or {})}
    queue_orders = {str(r.get("order_id", "")).strip() for r in queue}
    missing: dict[str, set] = {}
    for r in queue:
        oid = str(r.get("order_id", "")).strip()
        sku = str(r.get("sku", "")).strip()
        if oid and is_listed_sku(sku, prefixes) and oid not in zip_orders:
            missing.setdefault(oid, set()).add(sku)
    for oid, skus in sorted(missing.items()):
        warns.append(_warn("Kuyrukta var, ZIP yok", "", oid,
                           f"{', '.join(sorted(skus))}: bekliyor veya elle indirilecek olabilir"))
    for b in candidate_blocks:
        if b.order_id and b.has_personalization and b.order_id not in queue_orders:
            warns.append(_warn("ZIP'te var, kuyrukta yok", b.package_id, b.order_id,
                               f"{', '.join(b.skus)}: slip henüz yüklenmemiş olabilir"))
    return warns


def archive_printed(res: ScanResult, printed: dict, path: Path | str | None = None,
                    now: float | None = None) -> tuple[int, list[str]]:
    """
    Bütün blokları basılmış ve ARCHIVE_MIN_AGE_DAYS'ten eski ZIP'leri (Chrome kopyalarıyla birlikte)
    inbox/ARCHIVE_DIR klasörüne taşır. Hiçbir dosya silinmez; hedefte aynı ad varsa dokunulmaz.
    Dönüş: (taşınan ZIP sayısı, hata metinleri).
    """
    path = Path(path) if path else inbox_path()
    now = time.time() if now is None else now
    done = {p.package_id for p in res.packages
            if p.blocks and all(b.key in printed for b in p.blocks)
            and now - p.mtime > ARCHIVE_MIN_AGE_DAYS * 86400}
    if not done:
        return 0, []
    dest = path / ARCHIVE_DIR
    moved, errors = 0, []
    try:
        dest.mkdir(exist_ok=True)
        entries = list(path.iterdir())
    except OSError as e:
        return 0, [f"{ARCHIVE_DIR} klasörü açılamadı ({e})"]
    for f in entries:
        if not f.is_file() or not f.name.lower().endswith(".zip") or package_id_from_name(f.name) not in done:
            continue
        target = dest / f.name
        if target.exists():
            continue
        try:
            f.rename(target)
            moved += 1
        except OSError as e:
            errors.append(f"{f.name}: taşınamadı ({e})")
    # Önbellek girdileri kalır (küçük, PDF yok): "Tekrar bas" arşivi taradığında yeniden ayrıştırılmaz
    return moved, errors


# ── Basıldı kaydı ─────────────────────────────────────────────────────────────

def load_printed(path: Path | None = None) -> dict:
    try:
        return json.loads(Path(path or PRINTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def mark_printed(keys: list[str], run_id: str, path: Path | None = None) -> int:
    path = Path(path or PRINTED_FILE)
    data = load_printed(path)
    stamp = datetime.now().isoformat(timespec="seconds")
    for k in keys:
        data[k] = {"printed_at": stamp, "run_id": run_id}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return len(keys)


# ── PDF üretimi ───────────────────────────────────────────────────────────────

_FONT_CANDIDATES = [
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]
_fonts: tuple[str, str, bool] | None = None
_TR_ASCII = str.maketrans("İıĞğŞşÇçÖöÜü·", "IiGgSsCcOoUu-")


def _font() -> tuple[str, str, bool]:
    """(normal, bold, unicode_ok). Türkçe karakter için TTF; yoksa Helvetica + ASCII."""
    global _fonts
    if _fonts:
        return _fonts
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for reg, bold in _FONT_CANDIDATES:
        if os.path.exists(reg):
            try:
                pdfmetrics.registerFont(TTFont("CRMC", reg))
                pdfmetrics.registerFont(TTFont("CRMC-Bold", bold if os.path.exists(bold) else reg))
                _fonts = ("CRMC", "CRMC-Bold", True)
                return _fonts
            except Exception:
                continue
    _fonts = ("Helvetica", "Helvetica-Bold", False)
    return _fonts


def _t(text: str) -> str:
    return text if _font()[2] else text.translate(_TR_ASCII)


def stamp_text(run_id: str, num: int, page_no: int, block: Block) -> str:
    """'<run> · #037 · 1/2 · R' ; MIXED: '... · MIX R: crmc1320 | H: crm1228' ; yabancı: '... · DİĞER' ;
    adet>1: '... · ADET crmc2471 x4'"""
    text = f"{run_id} · #{num:03d} · {page_no}/{block.page_count}"
    if block.shape:
        text += f" · {SHAPE_LABEL[block.shape]}"
        if block.shape == MIXED:
            text += " " + " | ".join(f"{SHAPE_LABEL[sh]}: {', '.join(block.shape_skus[sh])}"
                                     for sh in SKU_SHAPES if block.shape_skus.get(sh))
    if block.is_other:
        text += " · DİĞER"
    if block.multi_qty:
        text += f" · ADET {block.multi_qty}"
    return text


# ── Sayfa geometrisi, damga ve markalama ─────────────────────────────────────
# pdfplumber koordinatları (top/bottom üstten); çizim reportlab'da alttan (y = H - top).

STAMP_SIZE, STAMP_MIN_SIZE = 13.0, 6.0
STAMP_GAP = 17.0                 # label alt kenarından damga taban çizgisine
STAMP_MIN_Y = 9.0                # damganın sayfa altından en az boşluğu
CONT_STAMP_X, CONT_STAMP_Y = 752.0, 12.0   # label'sız devam sayfası: sağ alt
STAMP_LEFT_LIMIT = 405.0         # damga bunun soluna taşmasın (sol taraf ürün/marka alanı)
LEFT_X1 = 400.0                  # çakışma kontrolünde "sol taraf"
LOGO_X, LOGO_Y, LOGO_H = 8.0, 10.0, 44.0
FOOTER_GAP, FOOTER_MAX_X = 12.0, 395.0
# (ayar anahtarı, taban y, stil, punto): iki satır el yazısı fontuyla, site adı kalın + altı çizili
FOOTER_ROWS = (("CRMC_FOOTER_LINE1", 40.0, "script", 12.5), ("CRMC_FOOTER_LINE2", 26.0, "script", 12.5),
               ("CRMC_FOOTER_URL", 11.0, "url", 11.0))
URL_UNDERLINE_GAP, URL_UNDERLINE_W = 1.6, 0.7
COLLIDE_MARGIN = 18.0
RULE_MAX_THICK, RULE_PAD = 4.0, 2.0
QR_SIZE, QR_Y = 66.0, 8.0         # ~2.3 cm; 44 pt telefonla okunmuyordu

BRANDING_DEFAULTS = {
    "CRMC_BRANDING": False,
    "CRMC_LOGO_PATH": str(DEFAULT_LOGO),
    "CRMC_FOOTER_FONT": str(DEFAULT_FOOTER_FONT),
    "CRMC_FOOTER_LINE1": "Made with love, just for you.",
    "CRMC_FOOTER_LINE2": "Wishing you a joyful holiday season!",
    "CRMC_FOOTER_URL": "www.ornamentvillage.com",
    "CRMC_QR_URL": "",
}


def load_branding(path: Path | None = None) -> dict:
    """Varsayılanlar < .env (aynı anahtar adları) < data/crmc_branding.json (sekmeden kaydedilen)."""
    cfg = dict(BRANDING_DEFAULTS)
    for k in cfg:
        if os.getenv(k) is not None:
            cfg[k] = os.getenv(k)
    p = path or BRANDING_FILE
    if p.exists():
        try:
            cfg.update({k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if k in cfg})
        except (OSError, ValueError):
            pass
    cfg["CRMC_BRANDING"] = str(cfg["CRMC_BRANDING"]).strip().lower() in ("1", "true", "yes", "on")
    return cfg


def save_branding(cfg: dict, path: Path | None = None) -> None:
    p = path or BRANDING_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: cfg.get(k, v) for k, v in BRANDING_DEFAULTS.items()},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


@dataclass
class PageGeom:
    width: float
    height: float
    label: tuple | None = None   # (x0, top, x1, bottom)
    left_bottom: float = 0.0     # sol taraftaki (x1 < 400) en alt kelime/görsel
    rule: tuple | None = None    # label altındaki tam genişlik ince çizgi bandı (x0, top, x1, bottom)


def page_geometry(page) -> PageGeom:
    """pdfplumber sayfasından label kutusu, sol içerik alt sınırı ve label altı çizgi."""
    w, h = float(page.width), float(page.height)
    g = PageGeom(w, h)
    labels = [im for im in page.images
              if float(im["x0"]) >= w / 2 - 20 and float(im["x1"]) - float(im["x0"]) >= w * 0.25]
    if labels:
        g.label = (min(float(i["x0"]) for i in labels), min(float(i["top"]) for i in labels),
                   max(float(i["x1"]) for i in labels), max(float(i["bottom"]) for i in labels))
    left = [float(o["bottom"]) for o in page.extract_words() + list(page.images) if float(o["x1"]) < LEFT_X1]
    g.left_bottom = max(left, default=0.0)
    if g.label:
        rules = [c for c in list(page.curves) + list(page.lines)
                 if float(c["x0"]) <= 10 and float(c["x1"]) >= w - 10
                 and float(c["bottom"]) - float(c["top"]) < RULE_MAX_THICK
                 and float(c["top"]) >= g.label[3]]
        if rules:
            g.rule = (min(float(c["x0"]) for c in rules) - RULE_PAD, min(float(c["top"]) for c in rules) - RULE_PAD,
                      max(float(c["x1"]) for c in rules) + RULE_PAD, max(float(c["bottom"]) for c in rules) + RULE_PAD)
    return g


def stamp_position(g: PageGeom | None) -> tuple[float, float]:
    """Damganın sağ kenar x'i ve taban çizgisi y'si (alttan). Label varsa label'ın sağ altı."""
    if g is None or g.label is None:
        return CONT_STAMP_X, CONT_STAMP_Y
    y = g.height - (g.label[3] + STAMP_GAP)
    return g.label[2], min(max(y, STAMP_MIN_Y), g.height - STAMP_SIZE)


def brand_height(brand: dict | None = None) -> float:
    """Markalamanın sayfa altından kapladığı yükseklik (QR açıksa logodan uzun)."""
    h = LOGO_H
    if brand and str(brand.get("CRMC_QR_URL") or "").strip():
        h = max(h, QR_Y + QR_SIZE - LOGO_Y)
    return h


def brand_fits(g: PageGeom, brand: dict | None = None) -> bool:
    return g.left_bottom <= g.height - brand_height(brand) - COLLIDE_MARGIN


_footer_fonts: dict[str, str | None] = {}


def _footer_font(path: str) -> str | None:
    """Alt yazı satırları için TTF'i kaydeder; yüklenemezse None (kalın Arial'e düşülür)."""
    if path in _footer_fonts:
        return _footer_fonts[path]
    name = None
    if path and os.path.exists(path):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        try:
            name = f"CRMC-Footer-{len(_footer_fonts)}"
            pdfmetrics.registerFont(TTFont(name, path))
        except Exception:
            name = None
    _footer_fonts[path] = name
    return name


LOGO_DPI = 300                   # logo her sayfaya gömülür; baskı çözünürlüğüne küçültülür (PDF boyutu)


def _logo_reader(path: str):
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    if not path or not os.path.exists(path):
        return None
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            h = round(LOGO_H / 72 * LOGO_DPI)
            if im.height > h:
                im = im.resize((round(im.width * h / im.height), h), Image.LANCZOS)
            return ImageReader(im)
    except Exception:
        return None


def _page_overlay(text: str, g: PageGeom | None, box: tuple):
    """Sayfaya özel katman: label altı çizgi kapatma + damga (markalamadan bağımsız)."""
    from pypdf import PdfReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    llx, lly, urx, ury = box
    bold = _font()[1]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(urx, ury))

    if g is not None and g.rule:   # label altındaki ince çizgi her zaman beyazla kapatılır (damgaya değiyordu)
        x0, top, x1, bottom = g.rule
        c.setFillColorRGB(1, 1, 1)
        c.rect(llx + x0, lly + g.height - bottom, x1 - x0, bottom - top, stroke=0, fill=1)

    right, y = stamp_position(g)
    stamp = _t(text)
    size = STAMP_SIZE
    while size > STAMP_MIN_SIZE and right - stringWidth(stamp, bold, size) < STAMP_LEFT_LIMIT:
        size -= 0.5
    c.setFont(bold, size)
    c.setFillGray(0)
    c.drawRightString(llx + right, lly + y, stamp)
    c.save()
    return PdfReader(io.BytesIO(buf.getvalue())).pages[0]


def _brand_overlay(brand: dict, logo, box: tuple):
    """Sol alt logo + yazı katmanı ve sorunları. Her sayfada aynı olduğu için bir kez üretilir;
    aynı nesne birleştirildiğinden logo PDF'e tek kez gömülür."""
    from pypdf import PdfReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    llx, lly, urx, ury = box
    reg, bold, _ = _font()
    issues: list[str] = []
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(urx, ury))
    tx = LOGO_X
    if logo is not None:
        iw, ih = logo.getSize()
        lw = LOGO_H * iw / ih
        c.drawImage(logo, llx + LOGO_X, lly + LOGO_Y, width=lw, height=LOGO_H, mask="auto")
        tx = LOGO_X + lw + FOOTER_GAP
    c.setFillGray(0)
    c.setStrokeGray(0)
    script = _footer_font(str(brand.get("CRMC_FOOTER_FONT") or "")) or bold
    end = tx
    for key, y, style, size in FOOTER_ROWS:
        line = _t(str(brand.get(key) or "").strip())
        if not line:
            continue
        font = script if style == "script" else bold
        if tx + stringWidth(line, font, size) > FOOTER_MAX_X:
            size -= 0.5
            if tx + stringWidth(line, font, size) > FOOTER_MAX_X:
                issues.append("alt yazı taştı")
        width = stringWidth(line, font, size)
        c.setFont(font, size)
        c.drawString(llx + tx, lly + y, line)
        if style == "url":
            c.setLineWidth(URL_UNDERLINE_W)
            c.line(llx + tx, lly + y - URL_UNDERLINE_GAP, llx + tx + width, lly + y - URL_UNDERLINE_GAP)
        end = max(end, tx + width)
    qr = str(brand.get("CRMC_QR_URL") or "").strip()
    if qr:
        qx = end + FOOTER_GAP
        if qx + QR_SIZE > STAMP_LEFT_LIMIT:
            issues.append("QR sığmadı")
        else:
            _draw_qr(c, qr, llx + qx, lly + QR_Y, QR_SIZE)
    c.save()
    return PdfReader(io.BytesIO(buf.getvalue())).pages[0], issues


def _draw_qr(c, data: str, x: float, y: float, size: float) -> None:
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    w = QrCodeWidget(data, barLevel="M")   # orta hata düzeltme: baskı lekelerine dayanıklı
    bx0, by0, bx1, by1 = w.getBounds()
    d = Drawing(size, size, transform=[size / (bx1 - bx0), 0, 0, size / (by1 - by0), 0, 0])
    d.add(w)
    renderPDF.draw(d, c, x, y)


def summary_rows(blocks: list[Block]) -> list[dict]:
    """SKU bazlı özet: blok sayısı, toplam adet, gift box adedi."""
    rows: dict[str, dict] = {}
    for b in blocks:
        shape_of = {sku: sh for sh, skus in b.shape_skus.items() for sku in skus}
        for sku in dict.fromkeys(s.lower() for s in b.skus):
            rows.setdefault(sku, {"sku": sku, "blok": 0, "adet": 0, "gift_box": 0, "diğer": b.is_other,
                                  "şekil": SHAPE_LABEL.get(shape_of.get(sku), "")})
            rows[sku]["blok"] += 1
        for it in b.items:
            r = rows[it.sku.lower()]
            r["adet"] += it.qty
            if it.gift_box:
                r["gift_box"] += it.qty
    return sorted(rows.values(), key=lambda r: (r["diğer"], natural_key(r["sku"])))


def _section_ranges(blocks: list[Block]) -> list[str]:
    """Sıralı bloklarda bölüm aralıkları: 'ROUND 12 blok (#001-#012)'."""
    out, start, cur = [], 0, None
    names = {ROUND: "ROUND", HEART: "HEART", MIXED: "MIXED", SNOWGLOBE: "SNOWGLOBE", UNKNOWN: "ŞEKLİ BELİRSİZ (?)"}
    def label(b):
        return OTHER_LABEL if b.is_other else names.get(b.shape)
    for i, b in enumerate(blocks + [None]):
        lab = label(b) if b else "__end__"
        if lab != cur:
            if cur is not None and cur and i > start:
                out.append(f"{cur}: {i - start} blok (#{start + 1:03d}-#{i:03d})")
            cur, start = lab, i
    return out


def _render_block_pages(w, b: Block, num: int, run_id: str, src, plumber, brand: dict | None, logo,
                        warnings_out: list | None, max_pages: int | None = None,
                        brand_cache: dict | None = None) -> None:
    on = bool(brand and brand.get("CRMC_BRANDING"))
    cache = {} if brand_cache is None else brand_cache
    for j, pidx in enumerate(b.pages[:max_pages], 1):
        page = w.add_page(src.pages[pidx])
        rotated = bool(page.get("/Rotate"))
        if rotated:
            page.transfer_rotation_to_content()
        mb = page.mediabox
        box = (float(mb.left), float(mb.bottom), float(mb.right), float(mb.top))
        # Döndürülmüş sayfada pdfplumber koordinatları tutmaz: sağ alt damga, markalama yok
        g = None if rotated or plumber is None else page_geometry(plumber.pages[pidx])
        issues: list[str] = []
        page.merge_page(_page_overlay(stamp_text(run_id, num, j, b), g, box))
        if on and g is not None:
            if not brand_fits(g, brand):
                issues.append("alt marka sığmadı")
            else:
                if box not in cache:
                    cache[box] = _brand_overlay(brand, logo, box)
                overlay, brand_issues = cache[box]
                page.merge_page(overlay)
                issues += brand_issues
        if warnings_out is not None:
            for kind in issues:
                warnings_out.append(_warn(kind, b.package_id, b.order_id, f"#{num:03d} sayfa {j}/{b.page_count}"))


def build_pdfs(blocks: list[Block], slips_by_package: dict[str, bytes], run_id: str,
               warn_counts: dict[str, int] | None = None,
               per_file: int = BLOCKS_PER_FILE, scope_label: str = "",
               branding: dict | None = None, warnings_out: list | None = None) -> list[tuple[str, bytes]]:
    """
    Sıralı bloklardan damgalı PDF'ler üretir (bellekte). Sadece slip sayfaları; özet/ayraç sayfası yok
    (kullanıcı istemedi, 2026-12). Dönüş: [(dosya_adı, bytes), ...]
    branding None ise data/crmc_branding.json okunur; markalama uyarıları warnings_out'a eklenir.
    """
    import pdfplumber
    from pypdf import PdfReader, PdfWriter

    brand = load_branding() if branding is None else branding
    logo = _logo_reader(brand.get("CRMC_LOGO_PATH", "")) if brand.get("CRMC_BRANDING") else None
    if brand.get("CRMC_BRANDING") and warnings_out is not None:
        if logo is None:
            warnings_out.append(_warn("logo bulunamadı", detail=str(brand.get("CRMC_LOGO_PATH", ""))))
        if _footer_font(str(brand.get("CRMC_FOOTER_FONT") or "")) is None:
            warnings_out.append(_warn("yazı fontu bulunamadı", detail=str(brand.get("CRMC_FOOTER_FONT", ""))))

    blocks = sort_blocks(blocks)
    # Sadece bu bloklarda geçen paketler okunur (slips_by_package tembel olabilir: SlipsByPackage)
    used = list(dict.fromkeys(b.package_id for b in blocks))
    datas = {pid: slips_by_package[pid] for pid in used if pid in slips_by_package}
    readers = {pid: PdfReader(io.BytesIO(data)) for pid, data in datas.items()}
    plumbers = {pid: pdfplumber.open(io.BytesIO(data)) for pid, data in datas.items()}
    chunks = [blocks[i:i + per_file] for i in range(0, len(blocks), per_file)] or [[]]
    out = []
    num = 0
    brand_cache: dict = {}

    try:
        for ci, chunk in enumerate(chunks, 1):
            w = PdfWriter()
            for b in chunk:
                num += 1
                _render_block_pages(w, b, num, run_id, readers[b.package_id], plumbers.get(b.package_id),
                                    brand, logo, warnings_out, brand_cache=brand_cache)
            buf = io.BytesIO()
            w.write(buf)
            out.append((f"CRMC_{run_id}_{ci:03d}.pdf", buf.getvalue()))
    finally:
        for pl in plumbers.values():
            pl.close()
    return out


def preview_page(block: Block, slips: bytes, branding: dict, run_id: str = "ÖNİZLEME",
                 num: int = 1) -> tuple[bytes, list[dict]]:
    """Bir bloğun ilk sayfasını damga + markalama ile tek sayfalık PDF olarak döner."""
    import pdfplumber
    from pypdf import PdfReader, PdfWriter
    warns: list[dict] = []
    logo = _logo_reader(branding.get("CRMC_LOGO_PATH", "")) if branding.get("CRMC_BRANDING") else None
    w = PdfWriter()
    with pdfplumber.open(io.BytesIO(slips)) as pl:
        _render_block_pages(w, block, num, run_id, PdfReader(io.BytesIO(slips)), pl, branding, logo, warns, max_pages=1)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue(), warns


def new_run_id() -> str:
    return datetime.now().strftime("%y%m%d-%H%M")
