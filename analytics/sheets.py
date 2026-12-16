"""
analytics/sheets.py
===================
Google Sheets entegrasyonu — sipariş kuyruğu ve log yönetimi.

Sheets yapısı:
  Queue sheet : Aktif siparişler (henüz Illustrator'a gönderilmemiş)
  Log sheet   : İşlenmiş siparişler (arşiv)

Her iki sheet'te duplicate kontrolü order_item_id üzerinden yapılır.
"""

import io
import os
import time
from datetime import datetime
from pathlib import Path

import gspread
from dotenv import load_dotenv
from gspread.exceptions import APIError, SpreadsheetNotFound

load_dotenv()

# ── Ortam değişkenleri ──────────────────────────────────────────────────────
CREDENTIALS_PATH = os.getenv(
    "GOOGLE_SHEETS_CREDENTIALS",
    str(Path(__file__).parent.parent / "credentials.json"),
)
SPREADSHEET_ID = os.getenv("GOOGLE_SHEETS_SPREADSHEET_ID", "")
QUEUE_SHEET = os.getenv("GOOGLE_SHEETS_QUEUE_SHEET", "Queue")
LOG_SHEET = os.getenv("GOOGLE_SHEETS_LOG_SHEET", "Log")
COSTS_SHEET = os.getenv("GOOGLE_SHEETS_COSTS_SHEET", "Costs")
REPLACEMENTS_SHEET = "Replacements"
REPLACEMENT_LABELS_SHEET = "ReplacementLabels"
SKU_NAMES_SHEET = "SKUNames"
SKU_NAMES_COLUMNS = ["partner_id", "sku", "product_name"]
SKU_FONTS_SHEET = "SKUFonts"
SKU_FONTS_COLUMNS = ["sku", "name", "font"]  # name sadece okuma kolaylığı için, kod kullanmaz

# ── Sütun düzeni ────────────────────────────────────────────────────────────
QUEUE_COLUMNS = [
    "order_id", "order_item_id", "sku", "qty",
    "name", "name2", "name3", "name4", "name5",
    "name6", "name7", "name8", "name9", "name10",
    "year", "message", "font_option", "color_option",
    "gift_box", "item_price", "shipping_fee",
    "seller_name", "order_date", "is_manual", "platform", "source", "added_at",
]

LOG_COLUMNS = QUEUE_COLUMNS + ["processed_at", "has_giftbox"]
COSTS_COLUMNS = ["sku", "cost"]
PARTNERS_COLUMNS = ["partner_id", "partner_name", "active", "created_at"]
REPLACEMENTS_COLUMNS = [
    "replacement_id", "sku", "personalization", "replacement_type",
    "status", "created_at", "label_chunk_count",
]
REPLACEMENT_LABELS_COLUMNS = ["replacement_id", "chunk_index", "chunk_data"]

_CHUNK_SIZE = 45_000  # karakter — Sheets 50K hücre limitinin altında güvenli


def _build_gspread_client() -> gspread.Client:
    # 1. Lokal: credentials.json varsa direkt kullan
    creds_path = Path(CREDENTIALS_PATH)
    if creds_path.exists():
        return gspread.service_account(filename=str(creds_path))

    # 2. Cloud: st.secrets["gcp_service_account"] dict'inden oluştur
    try:
        import streamlit as st
        creds_dict = dict(st.secrets["gcp_service_account"])
        return gspread.service_account_from_dict(creds_dict)
    except Exception as e:
        raise RuntimeError(
            f"Google credentials bulunamadı. "
            f"Lokal için credentials.json yerleştir. "
            f"Cloud için Streamlit Secrets'a [gcp_service_account] ekle. "
            f"Hata: {e}"
        )


def _get_spreadsheet_id() -> str:
    env_id = os.getenv("GOOGLE_SHEETS_SPREADSHEET_ID", "")
    if env_id:
        return env_id
    try:
        import streamlit as st
        return st.secrets["GOOGLE_SHEETS_SPREADSHEET_ID"]
    except Exception:
        return ""


SPREADSHEET_ID = _get_spreadsheet_id()


class SheetsClient:
    def __init__(self):
        spreadsheet_id = SPREADSHEET_ID
        if not spreadsheet_id:
            raise ValueError("GOOGLE_SHEETS_SPREADSHEET_ID tanımlı değil (.env veya Streamlit Secrets)")

        gc = _build_gspread_client()
        try:
            self._spreadsheet = gc.open_by_key(spreadsheet_id)
        except SpreadsheetNotFound:
            raise SpreadsheetNotFound(f"Spreadsheet bulunamadı: {spreadsheet_id}")

        self._queue = self._get_or_create_sheet(QUEUE_SHEET, QUEUE_COLUMNS)
        self._log = self._get_or_create_sheet(LOG_SHEET, LOG_COLUMNS)
        self._costs = self._get_or_create_sheet(COSTS_SHEET, COSTS_COLUMNS)
        self._replacements = self._get_or_create_sheet(REPLACEMENTS_SHEET, REPLACEMENTS_COLUMNS)
        self._replacement_labels = self._get_or_create_sheet(
            REPLACEMENT_LABELS_SHEET, REPLACEMENT_LABELS_COLUMNS
        )
        self._partners = self._get_or_create_sheet("Partners", PARTNERS_COLUMNS)
        self._sku_names = self._get_or_create_sheet(SKU_NAMES_SHEET, SKU_NAMES_COLUMNS)
        self._sku_fonts = self._get_or_create_sheet(SKU_FONTS_SHEET, SKU_FONTS_COLUMNS)

        self._cache: dict = {}  # key → (timestamp, value)

    # ── Sheet yönetimi ───────────────────────────────────────────────────────

    def _get_or_create_sheet(
        self, name: str, columns: list[str]
    ) -> gspread.Worksheet:
        try:
            ws = self._spreadsheet.worksheet(name)
            self._migrate_headers(ws, columns)
        except gspread.WorksheetNotFound:
            ws = self._spreadsheet.add_worksheet(
                title=name, rows=10000, cols=len(columns)
            )
            ws.append_row(columns, value_input_option="RAW", table_range="A1")
        return ws

    def _migrate_headers(self, ws: gspread.Worksheet, expected: list[str]) -> None:
        """Header'ı expected ile tam sıra uyumlu hale getirir. Veri yoksa direkt yazar."""
        try:
            current = ws.row_values(1)
        except Exception:
            return

        # Sondaki boş hücreleri temizle
        while current and current[-1].strip() == "":
            current.pop()

        if current == expected:
            return  # Zaten doğru

        # Veri satırı var mı kontrol et
        try:
            row_count = len(ws.get_all_values())
        except Exception:
            row_count = 1

        if row_count <= 1:
            # Veri yok — header'ı direkt yaz
            if len(expected) > ws.col_count:
                ws.resize(cols=len(expected))
            ws.update([expected], "1:1")
        else:
            # Veri var — sadece eksik sütunları sona ekle (veriyi bozmamak için)
            missing = [c for c in expected if c not in current]
            if missing:
                new_header = current + missing
                if len(new_header) > ws.col_count:
                    ws.resize(cols=len(new_header))
                ws.update([new_header], "1:1")

    # ── Yardımcı ─────────────────────────────────────────────────────────────

    def _order_to_row(self, order: dict, columns: list[str]) -> list:
        row = []
        for col in columns:
            if col == "added_at":
                row.append(order.get("added_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            elif col == "processed_at":
                row.append(order.get("processed_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            elif col == "is_manual":
                row.append("TRUE" if order.get("is_manual") else "FALSE")
            elif col == "gift_box":
                gv = order.get("gift_box", "")
                if isinstance(gv, bool):
                    row.append("TRUE" if gv else "FALSE")
                else:
                    row.append("TRUE" if str(gv).strip().upper() in ("YES", "TRUE", "1") else "FALSE")
            elif col == "qty":
                row.append(str(order.get("qty", 1)))
            elif col in ("item_price", "shipping_fee"):
                row.append(str(order.get(col, 0.0)))
            else:
                row.append(str(order.get(col, "")))
        return row

    def _sheet_to_dicts(self, ws: gspread.Worksheet, expected_headers: list[str] | None = None) -> list[dict]:
        records = ws.get_all_records(default_blank="")
        for r in records:
            if "qty" in r:
                try:
                    r["qty"] = int(r["qty"])
                except (ValueError, TypeError):
                    r["qty"] = 1
            if "is_manual" in r:
                r["is_manual"] = str(r["is_manual"]).upper() == "TRUE"
            if "gift_box" in r:
                r["gift_box"] = str(r["gift_box"]).upper() == "TRUE"
            if "has_giftbox" in r:
                r["has_giftbox"] = str(r["has_giftbox"]).upper() == "TRUE"
            else:
                r["has_giftbox"] = r.get("gift_box", False)
            if "item_price" in r:
                try:
                    r["item_price"] = float(r["item_price"])
                except (ValueError, TypeError):
                    r["item_price"] = 0.0
            if "shipping_fee" in r:
                try:
                    r["shipping_fee"] = float(r["shipping_fee"])
                except (ValueError, TypeError):
                    r["shipping_fee"] = 0.0
        return records

    def _get_sheet_columns(self, ws: gspread.Worksheet) -> list[str]:
        """Sheet'in gerçek başlık satırını döner (boş hücreler temizlenmiş)."""
        try:
            row = ws.row_values(1)
            return [c for c in row if c.strip()]
        except Exception:
            return []

    def _get_all_item_ids(self, ws: gspread.Worksheet) -> set[str]:
        """Bir sheet'teki tüm order_item_id'leri set olarak döner — hızlı duplicate kontrolü."""
        try:
            cols = self._get_sheet_columns(ws)
            col_idx = cols.index("order_item_id") + 1  # 1-indexed
            values = ws.col_values(col_idx)
            return {v.strip() for v in values[1:] if v.strip()}  # başlık satırını atla
        except (ValueError, APIError):
            return set()

    # ── Public API ───────────────────────────────────────────────────────────

    def is_duplicate(self, order_item_id: str) -> bool:
        """order_item_id Queue veya Log sheet'inde varsa True döner."""
        oid = str(order_item_id).strip()
        return (
            oid in self._get_all_item_ids(self._queue)
            or oid in self._get_all_item_ids(self._log)
        )

    def append_queue(self, orders: list[dict]) -> dict:
        """
        Siparişleri Queue sheet'ine ekler.
        Duplicate olanları (order_item_id) atlar.
        Döndürür: {"added": int, "skipped_duplicates": int, "skipped_ids": list}
        """
        existing_queue = self._get_all_item_ids(self._queue)
        existing_log = self._get_all_item_ids(self._log)
        existing = existing_queue | existing_log

        rows_to_add, skipped_ids = [], []
        for order in orders:
            oid = str(order.get("order_item_id", "")).strip()
            if oid in existing:
                skipped_ids.append(oid)
            else:
                rows_to_add.append(self._order_to_row(order, QUEUE_COLUMNS))
                existing.add(oid)

        if rows_to_add:
            self._queue.append_rows(rows_to_add, value_input_option="RAW", table_range="A1")
            self._cache.pop("queue", None)
            self._cache.pop("row_counts", None)

        return {
            "added": len(rows_to_add),
            "skipped_duplicates": len(skipped_ids),
            "skipped_ids": skipped_ids,
        }

    def clear_queue_cache(self) -> None:
        """Sheet'e elle yazılan satırların hemen görünmesi için kuyruk cache'ini siler."""
        self._cache.pop("queue", None)
        self._cache.pop("row_counts", None)

    def get_queue(self) -> list[dict]:
        """Queue sheet'indeki tüm aktif siparişleri döner (2dk cache)."""
        cached = self._cache.get("queue")
        if cached and time.monotonic() - cached[0] < 120:
            return cached[1]
        result = self._sheet_to_dicts(self._queue)
        self._cache["queue"] = (time.monotonic(), result)
        return result

    def mark_processed(self, order_item_id: str) -> bool:
        """Tek siparişi Queue'dan Log'a taşır. Başarılıysa True döner."""
        result = self.mark_processed_batch([order_item_id])
        return result["moved"] == 1

    def mark_processed_batch(self, order_item_ids: list[str]) -> dict:
        """
        Birden fazla siparişi tek seferde Queue'dan Log'a taşır.
        Toplam 3 API çağrısı yapar (get + append_rows + delete).
        Döndürür: {"moved": int, "not_found": list[str]}
        """
        oids = {str(oid).strip() for oid in order_item_ids}
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 1 read: tüm queue satırlarını çek (başlık dahil)
        all_rows = self._queue.get_all_values()
        if len(all_rows) <= 1:
            return {"moved": 0, "not_found": list(oids)}

        header = all_rows[0]
        data_rows = all_rows[1:]  # (row_index_in_sheet = i+2)

        # Gerçek header'daki order_item_id pozisyonu (migration sonrası değişmez ama güvenli)
        try:
            oid_col = header.index("order_item_id")
        except ValueError:
            oid_col = QUEUE_COLUMNS.index("order_item_id")

        log_rows_to_add = []
        sheet_rows_to_delete = []  # sheet satır numaraları (1-indexed, başlık=1)
        found_oids = set()

        log_header = self._get_sheet_columns(self._log)

        for i, row in enumerate(data_rows):
            cell_val = row[oid_col].strip() if oid_col < len(row) else ""
            if cell_val in oids:
                row_dict = {col: (row[j] if j < len(row) else "") for j, col in enumerate(header)}
                # has_giftbox: gift_box Queue alanından (doğrudan extra_fields da kontrol edilir)
                gv = str(row_dict.get("gift_box", "")).strip().upper()
                row_dict["has_giftbox"] = "TRUE" if gv == "TRUE" else "FALSE"
                # Manuel siparişler Log'a yazılmaz — Queue'dan silinir yeterli
                if str(row_dict.get("is_manual", "")).upper() != "TRUE":
                    row_dict["processed_at"] = now
                    log_row = [row_dict.get(col, "") for col in log_header]
                    log_rows_to_add.append(log_row)
                sheet_rows_to_delete.append(i + 2)  # +1 header, +1 1-indexed
                found_oids.add(cell_val)

        if not sheet_rows_to_delete:
            return {"moved": 0, "not_found": list(oids)}

        # 1 write: batch log append
        self._log.append_rows(log_rows_to_add, value_input_option="RAW", table_range="A1")
        self._cache.pop("log", None)

        # 1 write: tüm silmeleri tek batch_update isteğine topla
        # Yüksek satırdan başla → düşük satıra git (index kayması önlemi)
        delete_requests = [
            {
                "deleteDimension": {
                    "range": {
                        "sheetId": self._queue.id,
                        "dimension": "ROWS",
                        "startIndex": row_num - 1,  # 0-indexed
                        "endIndex": row_num,
                    }
                }
            }
            for row_num in sorted(sheet_rows_to_delete, reverse=True)
        ]
        self._spreadsheet.batch_update({"requests": delete_requests})

        self._cache.pop("queue", None)
        self._cache.pop("row_counts", None)

        return {
            "moved": len(found_oids),
            "not_found": list(oids - found_oids),
        }

    def remove_from_queue(self, order_item_id: str) -> bool:
        """Siparişi Queue'dan siler (Log'a taşımaz). Başarılıysa True döner."""
        oid = str(order_item_id).strip()
        try:
            cell = self._queue.find(oid, in_column=QUEUE_COLUMNS.index("order_item_id") + 1)
        except Exception:
            return False
        if cell is None:
            return False
        self._queue.delete_rows(cell.row)
        self._cache.pop("queue", None)
        self._cache.pop("row_counts", None)
        return True

    def get_log(self) -> list[dict]:
        """Log sheet'indeki tüm işlenmiş siparişleri döner (2dk cache; Log'a yazınca silinir).
        Log on binlerce satır: her Streamlit çiziminde baştan indirmek saniyeler sürüyordu."""
        cached = self._cache.get("log")
        if cached and time.monotonic() - cached[0] < 120:
            return cached[1]
        result = self._sheet_to_dicts(self._log)
        self._cache["log"] = (time.monotonic(), result)
        return result

    def backfill_log_fields(self, orders: list[dict], fields: list[str]) -> dict:
        """
        Log sheet'indeki mevcut satırları order_item_id eşleştirmesiyle günceller.
        Sadece belirtilen fields güncellenir. Illustrator'a göndermez.
        Döndürür: {"updated": int, "not_found": int}
        """
        all_rows = self._log.get_all_values()
        if len(all_rows) <= 1:
            return {"updated": 0, "not_found": len(orders)}

        header = all_rows[0]
        try:
            oid_col = header.index("order_item_id")
        except ValueError:
            return {"updated": 0, "not_found": len(orders)}

        # Güncellenecek sütun index'leri
        col_indices = {}
        for f in fields:
            try:
                col_indices[f] = header.index(f)
            except ValueError:
                pass

        if not col_indices:
            return {"updated": 0, "not_found": len(orders)}

        # order_item_id → satır numarası (1-indexed, başlık=1)
        row_map = {}
        for i, row in enumerate(all_rows[1:], start=2):
            oid = row[oid_col].strip() if oid_col < len(row) else ""
            if oid:
                row_map[oid] = (i, row)

        # Batch update hazırla
        updates = []
        updated, not_found = 0, 0
        for order in orders:
            oid = str(order.get("order_item_id", "")).strip()
            if oid not in row_map:
                not_found += 1
                continue
            row_num, row_data = row_map[oid]
            for field, col_idx in col_indices.items():
                val = order.get(field, "")
                if val and str(val) != str(row_data[col_idx] if col_idx < len(row_data) else ""):
                    col_letter = chr(ord('A') + col_idx)
                    updates.append({
                        "range": f"{col_letter}{row_num}",
                        "values": [[str(val)]],
                    })
            updated += 1

        if updates:
            self._log.batch_update(updates, value_input_option="RAW")
            self._cache.pop("log", None)
            self._cache.pop("log", None)

        return {"updated": updated, "not_found": not_found}

    def clear_log(self) -> int:
        """Log sheet'ini temizler (başlık satırı kalır). Silinen satır sayısını döner."""
        all_rows = self._log.get_all_values()
        count = max(0, len(all_rows) - 1)
        if count:
            self._log.delete_rows(2, len(all_rows))
            self._cache.pop("row_counts", None)
            self._cache.pop("log", None)
        return count

    def row_counts(self) -> dict[str, int]:
        """Queue ve Log sheet'lerindeki veri satırı sayılarını döner (5dk cache)."""
        cached = self._cache.get("row_counts")
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        result = {
            "queue": max(0, len(self._queue.get_all_values()) - 1),
            "log": max(0, len(self._log.get_all_values()) - 1),
        }
        self._cache["row_counts"] = (time.monotonic(), result)
        return result

    def clear_queue(self) -> int:
        """Queue sheet'ini temizler (başlık satırı kalır). Silinen satır sayısını döner."""
        all_rows = self._queue.get_all_values()
        count = max(0, len(all_rows) - 1)
        if count:
            self._queue.delete_rows(2, len(all_rows))
            self._cache.pop("queue", None)
            self._cache.pop("row_counts", None)
        return count

    # ── Costs API ────────────────────────────────────────────────────────────

    def get_costs(self) -> dict[str, float]:
        """Costs sheet'inden {sku: cost} dict döner (30s cache)."""
        cached = self._cache.get("costs")
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        records = self._costs.get_all_records(default_blank="")
        result = {}
        for r in records:
            sku = str(r.get("sku", "")).strip()
            if not sku:
                continue
            try:
                result[sku] = float(r.get("cost", 0.0))
            except (ValueError, TypeError):
                result[sku] = 0.0
        self._cache["costs"] = (time.monotonic(), result)
        return result

    def upsert_cost(self, sku: str, cost: float) -> None:
        """SKU için maliyet ekler veya günceller."""
        sku = sku.strip()
        all_rows = self._costs.get_all_values()
        sku_col = 1  # A sütunu (1-indexed)

        for i, row in enumerate(all_rows[1:], start=2):
            if row and row[0].strip() == sku:
                self._costs.update_cell(i, 2, str(cost))
                self._cache.pop("costs", None)
                return

        self._costs.append_row([sku, str(cost)], value_input_option="RAW", table_range="A1")
        self._cache.pop("costs", None)

    # ── Replacements API ─────────────────────────────────────────────────────

    def add_replacement(self, data: dict, pdf_bytes: bytes) -> None:
        """
        pdf_bytes'ı base64'e çevirip 45K'lık chunk'lara böler ve
        ReplacementLabels sheet'ine yazar.
        Ardından Replacements sheet'ine metadata + label_chunk_count yazar.

        data dict'inde olması gerekenler:
          replacement_id, sku, personalization, replacement_type,
          status, created_at
        """
        import base64

        rid = str(data.get("replacement_id", ""))

        b64 = base64.b64encode(pdf_bytes).decode("utf-8")
        chunks = [b64[i : i + _CHUNK_SIZE] for i in range(0, len(b64), _CHUNK_SIZE)]
        chunk_rows = [[rid, str(idx), chunk] for idx, chunk in enumerate(chunks)]
        self._replacement_labels.append_rows(chunk_rows, value_input_option="RAW", table_range="A1")

        row_data = dict(data)
        row_data["label_chunk_count"] = str(len(chunks))
        row = [str(row_data.get(col, "")) for col in REPLACEMENTS_COLUMNS]
        self._replacements.append_row(row, value_input_option="RAW", table_range="A1")

    def get_replacement_label(self, replacement_id: str) -> bytes | None:
        """
        ReplacementLabels sheet'inden chunk'ları toplar, sıraya dizer,
        birleştirir ve base64'ten PDF bytes'a çevirir.
        """
        import base64

        rid = str(replacement_id).strip()
        all_rows = self._replacement_labels.get_all_values()
        if len(all_rows) <= 1:
            return None

        header = all_rows[0]
        try:
            rid_col   = header.index("replacement_id")
            idx_col   = header.index("chunk_index")
            data_col  = header.index("chunk_data")
        except ValueError:
            rid_col, idx_col, data_col = 0, 1, 2

        matched: list[tuple[int, str]] = []
        for row in all_rows[1:]:
            cell_rid = row[rid_col].strip() if rid_col < len(row) else ""
            if cell_rid != rid:
                continue
            try:
                idx = int(row[idx_col]) if idx_col < len(row) else 0
            except (ValueError, TypeError):
                idx = 0
            chunk = row[data_col] if data_col < len(row) else ""
            matched.append((idx, chunk))

        if not matched:
            return None

        matched.sort(key=lambda t: t[0])
        b64 = "".join(c for _, c in matched)
        try:
            return base64.b64decode(b64)
        except Exception:
            return None

    def delete_replacement_label_chunks(self, replacement_id: str) -> None:
        """
        ReplacementLabels'tan o replacement_id'ye ait tüm chunk satırlarını siler.
        Replacements sheet'inde label_chunk_count'u 0 yapar.
        """
        rid = str(replacement_id).strip()

        # 1. Silinecek satır numaralarını bul
        all_rows = self._replacement_labels.get_all_values()
        if len(all_rows) > 1:
            header = all_rows[0]
            rid_col = header.index("replacement_id") if "replacement_id" in header else 0
            rows_to_delete = [
                i + 2  # 1-indexed, başlık=1
                for i, row in enumerate(all_rows[1:])
                if (row[rid_col].strip() if rid_col < len(row) else "") == rid
            ]
            if rows_to_delete:
                requests = [
                    {
                        "deleteDimension": {
                            "range": {
                                "sheetId":    self._replacement_labels.id,
                                "dimension":  "ROWS",
                                "startIndex": row_num - 1,  # 0-indexed
                                "endIndex":   row_num,
                            }
                        }
                    }
                    for row_num in sorted(rows_to_delete, reverse=True)
                ]
                self._spreadsheet.batch_update({"requests": requests})

        # 2. Replacements'ta label_chunk_count = 0
        repl_rows = self._replacements.get_all_values()
        if len(repl_rows) > 1:
            h = repl_rows[0]
            try:
                rid_col_r   = h.index("replacement_id")
                count_col_r = h.index("label_chunk_count")
            except ValueError:
                return
            for i, row in enumerate(repl_rows[1:], start=2):
                if (row[rid_col_r].strip() if rid_col_r < len(row) else "") == rid:
                    self._replacements.update_cell(i, count_col_r + 1, "0")
                    break

    def get_pending_replacements(self) -> list[dict]:
        """Tamamlanmamış replacement'ları döner. Kuyruğa eklenmiş / indirilmiş olanlar
        da listede kalır — sadece 'Tamamlandı' (status='done') listeden düşürür."""
        open_statuses = ("pending", "ready", "queued", "downloaded", "queued_downloaded")
        records = self._replacements.get_all_records(default_blank="")
        return [r for r in records if str(r.get("status", "")).strip() in open_statuses]

    def update_replacement_status(self, replacement_id: str, status: str) -> bool:
        """replacement_id'ye göre status sütununu günceller. Başarılıysa True döner."""
        rid = str(replacement_id).strip()
        try:
            rid_col = REPLACEMENTS_COLUMNS.index("replacement_id") + 1
            cell = self._replacements.find(rid, in_column=rid_col)
        except Exception:
            return False
        if cell is None:
            return False
        status_col = REPLACEMENTS_COLUMNS.index("status") + 1
        self._replacements.update_cell(cell.row, status_col, status)
        return True

    # ── Partners API ─────────────────────────────────────────────────────────

    def get_partners(self) -> list[dict]:
        """active=TRUE olan partnerleri döner (2dk cache)."""
        cached = self._cache.get("partners")
        if cached and time.monotonic() - cached[0] < 120:
            return cached[1]
        records = self._partners.get_all_records(default_blank="")
        result = [r for r in records if str(r.get("active", "")).upper() == "TRUE"]
        self._cache["partners"] = (time.monotonic(), result)
        return result

    def add_partner(self, partner_id: str, partner_name: str) -> None:
        """Yeni partner ekler veya varsa aktive eder."""
        pid = partner_id.strip().lower()
        pname = partner_name.strip()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        all_rows = self._partners.get_all_values()
        if len(all_rows) > 1:
            header = all_rows[0]
            try:
                pid_col    = header.index("partner_id")
                pname_col  = header.index("partner_name")
                active_col = header.index("active")
            except ValueError:
                pid_col, pname_col, active_col = 0, 1, 2
            for i, row in enumerate(all_rows[1:], start=2):
                if (row[pid_col].strip() if pid_col < len(row) else "") == pid:
                    self._partners.update_cell(i, pname_col + 1, pname)
                    self._partners.update_cell(i, active_col + 1, "TRUE")
                    self._cache.pop("partners", None)
                    return
        self._partners.append_row([pid, pname, "TRUE", now], value_input_option="RAW", table_range="A1")
        self._cache.pop("partners", None)

    def deactivate_partner(self, partner_id: str) -> bool:
        """Partner'ı deaktif eder. Başarılıysa True döner."""
        pid = partner_id.strip()
        all_rows = self._partners.get_all_values()
        if len(all_rows) <= 1:
            return False
        header = all_rows[0]
        try:
            pid_col    = header.index("partner_id")
            active_col = header.index("active")
        except ValueError:
            return False
        for i, row in enumerate(all_rows[1:], start=2):
            if (row[pid_col].strip() if pid_col < len(row) else "") == pid:
                self._partners.update_cell(i, active_col + 1, "FALSE")
                self._cache.pop("partners", None)
                return True
        return False


    # ── SKU İsimleri ─────────────────────────────────────────────────────────

    def get_sku_names(self, partner_id: str | None = None) -> dict[str, dict[str, str]]:
        """
        {partner_id: {sku: product_name}} döner.
        partner_id verilirse sadece o partner filtrelenir.
        Sonuç 5dk cache'lenir.
        """
        cache_key = f"sku_names_{partner_id or 'all'}"
        cached = self._cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        records = self._sku_names.get_all_records(default_blank="")
        result: dict[str, dict[str, str]] = {}
        for r in records:
            pid = str(r.get("partner_id", "")).strip().lower()
            sku = str(r.get("sku", "")).strip().upper()
            name = str(r.get("product_name", "")).strip()
            if not pid or not sku:
                continue
            if partner_id and pid != partner_id.strip().lower():
                continue
            result.setdefault(pid, {})[sku] = name
        self._cache[cache_key] = (time.monotonic(), result)
        return result

    def get_sku_fonts(self) -> dict[str, str]:
        """SKUFonts sekmesinden {SKU: font} döner (5dk cache). Etsy siparişlerinde
        slip'te #FONT yoksa bu font kullanılır."""
        cached = self._cache.get("sku_fonts")
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        result: dict[str, str] = {}
        for r in self._sku_fonts.get_all_records(default_blank=""):
            sku = str(r.get("sku", "")).strip().upper()
            font = str(r.get("font", "")).strip()
            if sku and font:
                result[sku] = font
        self._cache["sku_fonts"] = (time.monotonic(), result)
        return result

    def upsert_sku_name(self, partner_id: str, sku: str, product_name: str) -> None:
        """SKU ismi ekler veya günceller."""
        pid = partner_id.strip().lower()
        sku = sku.strip().upper()
        all_rows = self._sku_names.get_all_values()
        if len(all_rows) > 1:
            header = all_rows[0]
            try:
                pid_col  = header.index("partner_id")
                sku_col  = header.index("sku")
                name_col = header.index("product_name")
            except ValueError:
                pid_col, sku_col, name_col = 0, 1, 2
            for i, row in enumerate(all_rows[1:], start=2):
                row_pid = row[pid_col].strip().lower() if pid_col < len(row) else ""
                row_sku = row[sku_col].strip().upper() if sku_col < len(row) else ""
                if row_pid == pid and row_sku == sku:
                    self._sku_names.update_cell(i, name_col + 1, product_name.strip())
                    self._cache = {k: v for k, v in self._cache.items() if not k.startswith("sku_names")}
                    return
        self._sku_names.append_row([pid, sku, product_name.strip()], value_input_option="RAW", table_range="A1")
        self._cache = {k: v for k, v in self._cache.items() if not k.startswith("sku_names")}

    def delete_sku_name(self, partner_id: str, sku: str) -> bool:
        """SKU ismini siler. Başarılıysa True döner."""
        pid = partner_id.strip().lower()
        sku = sku.strip().upper()
        all_rows = self._sku_names.get_all_values()
        if len(all_rows) <= 1:
            return False
        header = all_rows[0]
        try:
            pid_col = header.index("partner_id")
            sku_col = header.index("sku")
        except ValueError:
            return False
        for i, row in enumerate(all_rows[1:], start=2):
            row_pid = row[pid_col].strip().lower() if pid_col < len(row) else ""
            row_sku = row[sku_col].strip().upper() if sku_col < len(row) else ""
            if row_pid == pid and row_sku == sku:
                self._sku_names.delete_rows(i)
                self._cache = {k: v for k, v in self._cache.items() if not k.startswith("sku_names")}
                return True
        return False


# ── Modül düzeyinde yardımcı fonksiyonlar ────────────────────────────────────

def _groupby_stats(
    log_rows: list[dict], group_key: str, default_val: str, days: int | None = None
) -> dict[str, dict]:
    """Log satırlarını group_key sütununa göre gruplar. Manuel siparişleri dahil etmez."""
    from datetime import date, timedelta
    cutoff = (date.today() - timedelta(days=days)) if days else None
    stats: dict[str, dict] = {}
    for r in log_rows:
        if r.get("is_manual"):
            continue
        if cutoff:
            proc = str(r.get("processed_at", "") or "")[:10]
            try:
                if date.fromisoformat(proc) < cutoff:
                    continue
            except ValueError:
                pass
        val = str(r.get(group_key, "") or "").strip() or default_val
        if val not in stats:
            stats[val] = {"orders": 0, "items": 0, "giftboxes": 0}
        stats[val]["orders"] += 1
        stats[val]["items"] += int(r.get("qty", 1) or 1)
        # has_giftbox: yeni kolon; yoksa gift_box'tan fall-back (eski veri uyumu)
        has_gb = r.get("has_giftbox", False)
        if not has_gb:
            has_gb = r.get("gift_box", False)
        if has_gb:
            stats[val]["giftboxes"] += 1
    return stats


def get_partner_stats(log_rows: list[dict], days: int | None = None) -> dict[str, dict]:
    """
    source kolonuna göre partner istatistikleri.
    {"internal": {"orders": N, "items": N, "giftboxes": N}, ...}
    internal ve partner siparişleri kesinlikle ayrı gruplandırılır — kaynaşma riski yok.
    """
    return _groupby_stats(log_rows, "source", "internal", days)


def get_platform_stats(log_rows: list[dict], days: int | None = None) -> dict[str, dict]:
    """platform kolonuna göre istatistikler. {"amazon": {"orders": N, "items": N}, "etsy": {...}}"""
    return _groupby_stats(log_rows, "platform", "amazon", days)
