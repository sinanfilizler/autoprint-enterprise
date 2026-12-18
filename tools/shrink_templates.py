"""Şablonlardaki 900 ppi üstü gömülü görselleri Illustrator ile 600 ppi'ye indirir (yerinde).

Kullanım:
    python3 tools/shrink_templates.py <liste.txt> <log.jsonl>

liste.txt: küçültülecek şablonların tam yolları, satır başına bir tane.
Önce şablon klasörünün yedeğini alın; bu script dosyaların üzerine yazar.
Çalışırken AutoPrint gönderim kilidini tutar (Illustrator aynı anda iki iş yapmasın).
Bağlantılı (linked) PNG'lere dokunulmaz, sadece dosyaya gömülü görseller küçülür.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSX = ROOT / "tools" / "Shrink_Templates.jsx"
LOCK = ROOT / "data" / ".illustrator_busy.lock"
CHUNK = 100


def run_chunk(files: list[str], log: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("\n".join(f"{p}\t{p}" for p in files) + "\n")
        pairs = f.name
    script = f'''
with timeout of 7200 seconds
tell application "Adobe Illustrator"
  do javascript "$.global.SHRINK_LIST='{pairs}'; $.global.SHRINK_LOG='{log}';" & (read POSIX file "{JSX}" as «class utf8»)
end tell
end timeout'''
    try:
        r = subprocess.run(["osascript", "-"], input=script, capture_output=True, text=True, timeout=7500)
        return (r.stdout or r.stderr).strip()
    finally:
        os.unlink(pairs)


def main() -> None:
    files = [l.strip() for l in open(sys.argv[1], encoding="utf-8") if l.strip()]
    log = os.path.abspath(sys.argv[2])
    done = set()
    if os.path.exists(log):  # kaldığı yerden devam
        import json
        done = {json.loads(l)["src"] for l in open(log, encoding="utf-8") if l.strip()}
    todo = [f for f in files if f not in done]
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 4000:
        sys.exit("AutoPrint şu an Illustrator'ı kullanıyor (lock var), sonra tekrar deneyin.")
    LOCK.write_text(f"shrink_templates {os.getpid()}")
    t0 = time.time()
    try:
        for i in range(0, len(todo), CHUNK):
            LOCK.touch()
            res = run_chunk(todo[i:i + CHUNK], log)
            n = min(i + CHUNK, len(todo))
            print(f"[{n}/{len(todo)}] {res}  ({(time.time() - t0) / 60:.1f} dk)", flush=True)
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
