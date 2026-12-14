"""
Tek seferlik düzeltme: Log sheet'te is_manual ve added_at sütunlarının
yanlış yazıldığı satırları düzeltir.

Sorun: 474. satırdan itibaren Queue→Log kopyalamada sütun kayması yaşandı.
is_manual değeri added_at sütununa, added_at değeri is_manual sütununa yazıldı.

Tespit: is_manual sütununda "TRUE"/"FALSE" yerine tarih string'i olan satırlar.
Düzeltme: bu satırlarda iki sütunun değerini birbiriyle değiştir.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from analytics.sheets import SheetsClient, _build_gspread_client, _get_spreadsheet_id
import gspread


def fix_swapped_columns():
    gc = _build_gspread_client()
    spreadsheet_id = _get_spreadsheet_id()
    spreadsheet = gc.open_by_key(spreadsheet_id)

    try:
        log_ws = spreadsheet.worksheet("Log")
    except gspread.WorksheetNotFound:
        print("Log sheet bulunamadı.")
        return

    all_values = log_ws.get_all_values()
    if len(all_values) <= 1:
        print("Log sheet boş.")
        return

    header = all_values[0]

    try:
        is_manual_col = header.index("is_manual")   # 0-indexed
        added_at_col  = header.index("added_at")    # 0-indexed
    except ValueError as e:
        print(f"Sütun bulunamadı: {e}")
        return

    print(f"is_manual sütunu: {chr(65 + is_manual_col)} (index {is_manual_col})")
    print(f"added_at sütunu:  {chr(65 + added_at_col)} (index {added_at_col})")

    # Bozuk satırları tespit et: is_manual sütununda tarih string var (TRUE/FALSE değil)
    updates = []
    fixed_count = 0

    for row_idx, row in enumerate(all_values[1:], start=2):  # row 2 = ilk veri satırı
        is_manual_val = row[is_manual_col] if is_manual_col < len(row) else ""
        added_at_val  = row[added_at_col]  if added_at_col  < len(row) else ""

        # is_manual sütununda tarih varsa → yer değiştirmiş
        is_date = (len(is_manual_val) >= 10 and is_manual_val[:4].isdigit()
                   and is_manual_val[4] in ("-", "/"))

        if is_date:
            # Değerleri birbiriyle değiştir
            col_is_manual = chr(65 + is_manual_col)
            col_added_at  = chr(65 + added_at_col)
            updates.append({"range": f"{col_is_manual}{row_idx}", "values": [[added_at_val]]})
            updates.append({"range": f"{col_added_at}{row_idx}",  "values": [[is_manual_val]]})
            fixed_count += 1

    if not updates:
        print("Düzeltilecek satır bulunamadı.")
        return

    print(f"{fixed_count} satır düzeltilecek. Güncelleniyor...")

    # Batch update — 500'er parçaya böl (Sheets API limiti)
    chunk = 500
    for i in range(0, len(updates), chunk):
        log_ws.batch_update(updates[i:i+chunk], value_input_option="RAW")
        print(f"  {min(i+chunk, len(updates))}/{len(updates)} güncelleme yapıldı.")

    print(f"Tamamlandı. {fixed_count} satır düzeltildi.")


if __name__ == "__main__":
    fix_swapped_columns()
