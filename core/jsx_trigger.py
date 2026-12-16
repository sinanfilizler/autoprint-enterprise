import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

JSX_SCRIPT_PATH = os.getenv(
    "JSX_SCRIPT_PATH",
    str(Path.home() / "Desktop/autoprint-enterprise/data/Render_Sheet.jsx"),
)

ORDERS_JSON_PATH = os.getenv(
    "ORDERS_JSON_PATH",
    str(Path.home() / "Desktop/autoprint-enterprise/data/orders.json"),
)

TEMPLATE_BASE = os.getenv(
    "TEMPLATE_BASE",
    str(Path.home() / "Desktop/AutoPrint/templates"),
)

COLOR_RGB = {
    "BLACK":  (0, 0, 0),
    "WHITE":  (240, 240, 240),
    "IVORY":  (255, 255, 240),
    "RED":    (180, 30, 40),
    "GOLD":   (198, 141, 37),
    "SILVER": (180, 180, 180),
    "GREEN":  (0, 134, 79),
    "BLUE":   (0, 3, 216),
}

OSASCRIPT_TIMEOUT = int(os.getenv("OSASCRIPT_TIMEOUT", "3600"))

# AppleEvent'in kendi varsayılan ~120s timeout'u yerine OSASCRIPT_TIMEOUT'u
# kullanması için lock dosyası. "do javascript" süresi bu değeri aşarsa
# macOS -1712 (AppleEvent timed out) hatası döner — script Illustrator'da
# ARKA PLANDA ÇALIŞMAYA DEVAM EDER. Lock, bu durumda yeni bir tetiklemenin
# (watchdog veya Streamlit butonu üzerinden) üst üste binip aynı siparişleri
# ikinci kez işlemesini (duplicate sheet) engeller.
LOCK_FILE = Path(
    os.getenv(
        "JSX_LOCK_FILE",
        str(Path.home() / "Desktop/autoprint-enterprise/data/.illustrator_busy.lock"),
    )
)
LOCK_STALE_SECONDS = OSASCRIPT_TIMEOUT + 300


def illustrator_busy() -> bool:
    """Başka bir gönderim Illustrator'ı hâlâ kullanıyor mu (taze lock dosyası var mı)."""
    try:
        return time.time() - LOCK_FILE.stat().st_mtime < LOCK_STALE_SECONDS
    except OSError:
        return False

# Tek seferlik render seçenekleri (ör. toplu baskıda PDF kaydet). Sadece istenen
# gönderimde yazılır, iş bitince silinir; yoksa JSX her zamanki gibi .ai kaydeder.
RENDER_OPTIONS_FILE = Path(JSX_SCRIPT_PATH).parent / "render_options.json"


# shape → (klasör mtime, {"<sku>.ai" dosya adları}, {"<sku>_template*.ai" SKU'ları}).
# Her sipariş için klasörü glob'lamak binlerce siparişlik kuyrukta sayfa çizimini dakikalara
# çıkarıyordu. Klasöre dosya eklenip silinince mtime değişir, liste yeniden okunur.
_TEMPLATE_INDEX: dict[str, tuple[float, frozenset, frozenset]] = {}
_TEMPLATE_CHECKED: dict[str, float] = {}  # shape → son mtime kontrolü (monotonic)
_TEMPLATE_RECHECK_SEC = 5


def _template_index(shape: str) -> tuple[frozenset, frozenset]:
    cached = _TEMPLATE_INDEX.get(shape)
    now = time.monotonic()
    if cached and now - _TEMPLATE_CHECKED.get(shape, 0) < _TEMPLATE_RECHECK_SEC:
        return cached[1], cached[2]
    _TEMPLATE_CHECKED[shape] = now
    folder = Path(TEMPLATE_BASE) / shape
    try:
        mtime = folder.stat().st_mtime
    except OSError:
        return frozenset(), frozenset()
    cached = _TEMPLATE_INDEX.get(shape)
    if cached and cached[0] == mtime:
        return cached[1], cached[2]
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".ai") and not n.startswith(".")]
    except OSError:
        return frozenset(), frozenset()
    plain = frozenset(names)
    templated = frozenset(n.split("_template", 1)[0] for n in names if "_template" in n)
    _TEMPLATE_INDEX[shape] = (mtime, plain, templated)
    return plain, templated


def detect_product_type(sku: str) -> str:
    if sku.startswith("ACRY2"):
        return "dog_round"

    # Template klasör kontrolü (klasör listesi önbellekte, bkz. _template_index)
    for shape in ("snowglobe", "heart_ceramic", "round_ceramic"):
        plain, templated = _template_index(shape)
        if f"{sku}.ai" in plain or sku in templated:
            return shape

    # Template yok — prefix'e göre etiketle
    if sku.startswith("ACRY"):
        return "acrylic"

    if sku.startswith(("OR", "PO-", "RM", "RO-")):
        return "polarx"

    if sku.startswith("EX"):
        return "initial"

    if sku.startswith("CRMC"):
        return "round_ceramic"

    return "unknown"


_FONT_MAP: dict[str, str] = {
    # Kodlar → Illustrator
    "serif":              "MonotypeCorsiva",
    "sans":               "MonotypeCorsiva",
    "script":             "MonotypeCorsiva",
    "welcome":            "WelcomeChristmas",
    "monotype corsiva":   "MonotypeCorsiva",
    "welcome christmas":  "WelcomeChristmas",
    "joseph sophia":      "josephsophia",
    "dancing_script":     "DancingScript-Regular",
    "dancing script":     "DancingScript-Regular",
    # Sipariş font adları → Illustrator (case-insensitive arama için küçük harf)
    "cookie":             "Cookie-Regular",
    "chewy":              "Chewy-Regular",
    "cormorant garamond": "CormorantGaramond-Light",
    "josephsophia":       "josephsophia",
    "playfairdisplay":    "PlayfairDisplay-Regular",
    "playfair display":   "PlayfairDisplay-Regular",
    "all star resort":    "Allstar-Regular",
    "allstar":            "Allstar-Regular",
    "grinched":           "Grinched",
    "allura":             "Allura-Regular",
    "bad script":         "BadScript-Regular",
    "great vibes":        "GreatVibes-Regular",
}


def resolve_font(
    product_type: str,
    font_option: str,
    font_map: dict[str, str] | None = None,
) -> str:
    if product_type == "dog_round":
        return "WelcomeChristmas"
    if product_type == "snowglobe":
        return "JosephSophia"
    if not font_option:
        return "MonotypeCorsiva"
    key = font_option.strip().lower()
    # Önce ek mapping (varsa), sonra yerleşik tablo
    if font_map:
        result = font_map.get(font_option) or font_map.get(key)
        if result:
            return result
    return _FONT_MAP.get(key, font_option.strip())


def resolve_color_rgb(product_type: str, color_option: str) -> tuple[int, int, int]:
    if product_type == "dog_round":
        return COLOR_RGB["IVORY"]
    return COLOR_RGB.get(color_option, COLOR_RGB["BLACK"])


def parse_jsx_summary(output: str) -> dict:
    """Render_Sheet.jsx'in döndürdüğü 'AUTOPRINT_RESULT sheets=N skipped=N failed=a,b | hatalar'
    satırını çözer. Eski JSX (özet döndürmeyen) için boş dict döner."""
    import re
    m = re.search(r"AUTOPRINT_RESULT sheets=(\d+) skipped=(\d+) failed=([^ |]*)\s*\|?\s*(.*)",
                  output or "", re.DOTALL)
    if not m:
        return {}
    return {
        "sheets":     int(m.group(1)),
        "skipped":    int(m.group(2)),
        "failed_ids": [x for x in m.group(3).split(",") if x],
        "jsx_errors": m.group(4).strip(" ;"),
    }


BATCHES_DIR = Path(os.getenv(
    "BATCHES_DIR", str(Path.home() / "Desktop/autoprint-enterprise/data/batches")))
BATCH_KEEP_DAYS = int(os.getenv("BATCH_KEEP_DAYS", "10"))
MIN_FREE_GB = float(os.getenv("MIN_FREE_GB", "20"))
_BATCH_DIR_RE = re.compile(r"^\d{4}-\d+-\d+_\d+$")  # Render_Sheet.jsx getTimestamp() klasörleri


def cleanup_old_batches(keep_days: int = BATCH_KEEP_DAYS, base: Path | None = None) -> tuple[int, int]:
    """keep_days günden eski batch klasörlerini siler (son değişiklik zamanına göre).
    Sadece JSX'in oluşturduğu tarih adlı klasörlere dokunur. (silinen klasör, açılan byte) döner."""
    base = base or BATCHES_DIR
    cutoff = time.time() - keep_days * 86400
    removed = freed = 0
    try:
        entries = list(os.scandir(base))
    except OSError:
        return 0, 0
    for e in entries:
        if not (e.is_dir(follow_symlinks=False) and _BATCH_DIR_RE.match(e.name)):
            continue
        try:
            if e.stat(follow_symlinks=False).st_mtime >= cutoff:
                continue
            size = sum(f.stat().st_size for f in Path(e.path).rglob("*") if f.is_file())
            shutil.rmtree(e.path)
        except OSError:
            continue
        removed += 1
        freed += size
    return removed, freed


def free_disk_gb(path: Path | None = None) -> float:
    return shutil.disk_usage(path or BATCHES_DIR).free / 1e9


class JSXTrigger:
    def __init__(self):
        self.jsx_path = Path(JSX_SCRIPT_PATH)
        self._check_osascript()

    def _check_osascript(self) -> None:
        result = subprocess.run(["which", "osascript"], capture_output=True)
        if result.returncode != 0:
            print("[UYARI] osascript bulunamadı — macOS dışında çalışıyor olabilirsiniz.")

    def trigger_batch(self, orders: list[dict], save_pdf: bool = False) -> dict:
        if not self.jsx_path.exists():
            return {
                "success": False,
                "returncode": None,
                "output": "",
                "error": f"JSX script bulunamadı: {self.jsx_path}",
            }
        if not self._acquire_lock():
            return {
                "success": False,
                "returncode": None,
                "output": "",
                "error": (
                    "Illustrator şu anda başka bir batch işliyor gibi görünüyor "
                    f"(lock: {LOCK_FILE}). Önceki işlem bitmeden tekrar tetiklemek "
                    "duplicate sayfalara yol açar — lütfen bekleyin. Eğer önceki "
                    f"işlem gerçekten çökmüşse ve {LOCK_STALE_SECONDS // 60} dakikadan eskiyse "
                    "lock otomatik temizlenir, ya da dosyayı elle silebilirsiniz."
                ),
            }
        try:
            # Disk dolarsa Illustrator sheet kaydederken "Error 8700" ile yarıda kalıyor:
            # önce eski batch'leri temizle, yine yer yoksa hiç başlama.
            removed, freed = cleanup_old_batches()
            if removed:
                print(f"[AutoPrint] {removed} eski batch klasörü silindi ({freed / 1e9:.1f} GB)")
            free_gb = free_disk_gb()
            if free_gb < MIN_FREE_GB:
                return {
                    "success": False,
                    "returncode": None,
                    "output": "",
                    "error": (
                        f"Diskte yeterli yer yok: {free_gb:.1f} GB boş, en az {MIN_FREE_GB:.0f} GB "
                        f"gerekli ({BATCH_KEEP_DAYS} günden eski batch'ler zaten silindi). "
                        "Illustrator yarıda kalmasın diye gönderim başlatılmadı. "
                        "Yer açıp tekrar gönderin."
                    ),
                }
            RENDER_OPTIONS_FILE.unlink(missing_ok=True)
            if save_pdf:
                RENDER_OPTIONS_FILE.write_text('{"save_pdf": true}', encoding="utf-8")
            success, returncode, out, err = self._run_osascript()
        finally:
            RENDER_OPTIONS_FILE.unlink(missing_ok=True)
            self._release_lock()
        result = {"success": success, "returncode": returncode, "output": out, "error": err,
                  "sheets": None, "skipped": 0, "failed_ids": [], "jsx_errors": ""}
        result.update(parse_jsx_summary(out))
        # JSX çalıştı ama hiç sheet üretmedi ve atlanan da yok → başarı sayma
        if success and result["sheets"] == 0 and not result["skipped"]:
            result["success"] = False
            result["error"] = "Hiç sheet oluşturulmadı. " + (result["jsx_errors"] or "")
        return result

    def trigger_single(self, order: dict) -> dict:
        return self.trigger_batch([order])

    def _acquire_lock(self) -> bool:
        if LOCK_FILE.exists():
            age = time.time() - LOCK_FILE.stat().st_mtime
            if age < LOCK_STALE_SECONDS:
                return False
            LOCK_FILE.unlink(missing_ok=True)
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
        return True

    def _release_lock(self) -> None:
        LOCK_FILE.unlink(missing_ok=True)

    def _run_osascript(self) -> tuple[bool, int | None, str, str]:
        # "with timeout of" olmadan AppleEvent'ler macOS'un varsayılan ~120s
        # limitinde -1712 ile zaman aşımına uğrar — Illustrator script'i
        # arka planda bitirmeye devam ederken Python tarafı "başarısız" sanır.
        # Render_Sheet.jsx copies/pastes between documents; Illustrator refuses
        # that (Error 9002) unless it is the front application, so bring it forward.
        script = (
            f"with timeout of {OSASCRIPT_TIMEOUT} seconds\n"
            f'    tell application "Adobe Illustrator" to activate\n'
            f"    delay 1\n"
            f'    tell application "Adobe Illustrator" to do javascript file "{self.jsx_path}"\n'
            f"end timeout"
        )
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=OSASCRIPT_TIMEOUT + 30,
            )
            return (
                result.returncode == 0,
                result.returncode,
                result.stdout.strip(),
                result.stderr.strip(),
            )
        except subprocess.TimeoutExpired:
            return False, None, "", f"osascript timeout ({OSASCRIPT_TIMEOUT}s) aşıldı"
        except FileNotFoundError:
            return False, None, "", "osascript bulunamadı — sadece macOS'ta çalışır"
