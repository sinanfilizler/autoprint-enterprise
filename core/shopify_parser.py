"""
core/shopify_parser.py
======================
Shopify (Ornament Village) packing slip PDF'lerini parse eder.

Slip formatı (sipariş başına, "Order #<N>" ile başlar):
  ORNAMENT VILLAGE Order #1003
  December 12, 2026
  SHIP TO / BILL TO adres blokları
  ITEMS QUANTITY
  <ürün başlığı, 1+ satır>
  CRMC2644
  Name: Mom's Brew            (veya First name / Second name)
  Year: 2026
  GIFT BOX: YES               (isteğe bağlı)
  1 of 1                      (X of Y: Y sipariş adedi)
  ...
  Thank you for shopping with us!  → footer

Shopify sipariş numaraları kısa (1001, 1002...), Amazon/Etsy ID'leriyle çakışmasın ve
duplicate kontrolü çalışsın diye order_id "SHOP-1003", order_item_id "SHOP-1003-1" olur.
Font slip'te yok: Yükle sekmesi SKUFonts'tan atar (Etsy ile aynı).
"""

import re
from datetime import datetime
from pathlib import Path

_ORDER_RE = re.compile(r'Order\s*#\s*(\d+)')
_SKU_RE = re.compile(r'^[A-Z]{2,6}\d{2,6}[A-Z0-9-]*$')
_QTY_RE = re.compile(r'^(\d+)\s+of\s+(\d+)$')
_FIELD_RE = re.compile(r'^([A-Za-z][A-Za-z0-9 _\'/-]{0,30}):\s*(.*)$')
_DATE_RE = re.compile(r'^([A-Z][a-z]+ \d{1,2}, \d{4})$', re.M)
_FOOTER_START = "Thank you for shopping"

# Slip alan adı (küçük harf) → sipariş alanı
_NAME_KEYS = {
    "name": 1, "first name": 1, "name 1": 1, "name1": 1,
    "second name": 2, "name 2": 2, "name2": 2,
    "third name": 3, "name 3": 3, "name3": 3,
    "fourth name": 4, "name 4": 4, "name4": 4,
    "fifth name": 5, "name 5": 5, "name5": 5,
}


class ShopifyParser:
    def __init__(self, filepath: str):
        self.filepath = Path(filepath)
        if not self.filepath.exists():
            raise FileNotFoundError(f"Dosya bulunamadı: {filepath}")

    def parse(self) -> tuple[list[dict], list[str]]:
        """(orders, warnings) döner."""
        return self.parse_text(self._extract_text())

    def _extract_text(self) -> str:
        # pypdf: pdfplumber iki sütunu (ürün / adet, SHIP TO / BILL TO) aynı satıra karıştırıyor
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(self.filepath)).pages)

    # ── Ana parse ─────────────────────────────────────────────────────────────

    def parse_text(self, text: str) -> tuple[list[dict], list[str]]:
        text = text.replace("ﬀ", "ff").replace("ﬁ", "fi").replace("ﬂ", "fl")
        parts = _ORDER_RE.split(text)
        if len(parts) < 3:
            return [], ["PDF'de 'Order #' bulunamadı. Shopify packing slip mi?"]

        # Aynı sipariş sonraki sayfada tekrar başlık alırsa bloklar birleştirilir
        blocks: dict[str, str] = {}
        for i in range(1, len(parts) - 1, 2):
            oid = parts[i].strip()
            blocks[oid] = blocks.get(oid, "") + "\n" + parts[i + 1]

        orders: list[dict] = []
        warnings: list[str] = []
        for oid, block in blocks.items():
            items, warns = self._parse_order_block(oid, block)
            orders.extend(items)
            warnings.extend(f"Order #{oid}: {w}" for w in warns)
        return orders, warnings

    def _parse_order_block(self, oid: str, block: str) -> tuple[list[dict], list[str]]:
        warnings: list[str] = []

        order_date = ""
        dm = _DATE_RE.search(block)
        if dm:
            try:
                order_date = datetime.strptime(dm.group(1), "%B %d, %Y").strftime("%Y-%m-%d")
            except ValueError:
                pass

        ship_name, ship_address = self._extract_ship_to(block)

        if "ITEMS" not in block:
            return [], ["ITEMS bölümü bulunamadı, sipariş atlandı"]
        items_text = block.split("ITEMS", 1)[1]
        lines = [l.strip() for l in items_text.splitlines()]
        if lines and lines[0].upper().startswith("QUANTITY"):
            lines = lines[1:]

        # Sıradan bağımsız: ürün bir sonraki SKU'ya (veya footer'a) kadar sürer. "X of Y" adet satırı
        # SKU ile aynı satırda, alanlardan önce ya da sonra gelebilir. Alanlardan sonra gelen
        # alan olmayan satır bir sonraki ürünün başlığıdır.
        orders: list[dict] = []
        title_lines: list[str] = []
        cur: dict | None = None

        def finish(item: dict) -> None:
            if not item["qty_seen"]:
                warnings.append(f"{item['sku']}: adet satırı ('X of Y') bulunamadı, 1 kabul edildi")
            if not item["names"]:
                warnings.append(f"{item['sku']}: isim alanı yok")
            orders.append(self._build_order(oid, len(orders) + 1, item, order_date, ship_name, ship_address))

        for line in lines:
            if not line:
                continue
            if line.startswith(_FOOTER_START):
                break
            first, _, rest = line.partition(" ")
            if _SKU_RE.match(first) and (not rest or _QTY_RE.match(rest.strip())):
                if cur:
                    finish(cur)
                cur = {"sku": first.upper(), "title": " ".join(title_lines), "names": {},
                       "fields": {}, "qty": 1, "qty_seen": False, "gift_box": False}
                title_lines = []
                line = rest.strip()
                if not line:
                    continue
            qm = _QTY_RE.match(line)
            if qm:
                if cur is not None:
                    cur["qty"] = int(qm.group(2))
                    cur["qty_seen"] = True
                continue
            fm = _FIELD_RE.match(line)
            if cur is not None and fm and not title_lines:
                key, val = fm.group(1).strip().lower(), fm.group(2).strip()
                if key in _NAME_KEYS:
                    cur["names"][_NAME_KEYS[key]] = val
                elif key == "year":
                    cur["fields"]["year"] = val
                elif key in ("message", "text", "custom message"):
                    cur["fields"]["message"] = val
                elif key in ("gift box", "giftbox"):
                    cur["gift_box"] = val.strip().upper() in ("YES", "Y", "TRUE")
                else:
                    cur["fields"].setdefault("extra", {})[fm.group(1).strip()] = val
                continue
            title_lines.append(line)
        if cur:
            finish(cur)
        if title_lines:
            warnings.append(f"SKU'su olmayan satırlar atlandı: '{' '.join(title_lines)[:80]}'")

        if not orders:
            warnings.append("ürün (SKU) bulunamadı")
        return orders, warnings

    def _extract_ship_to(self, block: str) -> tuple[str, str]:
        m = re.search(r'SHIP TO\s*\n(.*?)\n\s*(?:BILL TO|ITEMS)', block, re.S)
        if not m:
            return "", ""
        lines = [l.strip() for l in m.group(1).splitlines() if l.strip()]
        lines = [l for l in lines if not re.fullmatch(r'\+?[\d\s()-]{7,}', l)]  # telefon
        return (lines[0] if lines else ""), ", ".join(lines[1:])

    def _build_order(self, oid: str, idx: int, item: dict, order_date: str,
                     ship_name: str, ship_address: str) -> dict:
        names = item["names"]
        f = item["fields"]
        order = {
            "order_id":      f"SHOP-{oid}",
            "order_item_id": f"SHOP-{oid}-{idx}",
            "sku":           item["sku"],
            "qty":           item["qty"],
            "name":          names.get(1, ""),
            "year":          f.get("year", ""),
            "message":       f.get("message", ""),
            "gift_box":      item["gift_box"],
            "font_option":   "",
            "color_option":  "BLACK",
            "is_manual":     False,
            "platform":      "shopify",
            "order_date":    order_date,
            "ship_name":     ship_name,
            "ship_address":  ship_address,
            "product_title": item.get("title", ""),
        }
        for n in range(2, 11):
            if names.get(n):
                order[f"name{n}"] = names[n]
        if f.get("extra"):
            order["extra_fields"] = f["extra"]
        return order
