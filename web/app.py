import faulthandler
import os
import signal
import sys
import tempfile

# Takılma teşhisi: `kill -USR1 <pid>` tüm thread'lerin Python yığınını stderr'e (log) yazar
faulthandler.register(signal.SIGUSR1, all_threads=True)
from datetime import datetime
from pathlib import Path

import pandas as pd
from collections import Counter
import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
load_dotenv()

from core.order_manager import OrderManager
from core.parser import AmazonParser, ParseError
from core.jsx_trigger import JSXTrigger, detect_product_type, illustrator_busy, resolve_font
from core.parse_utils import parse_uploaded_files, apply_sku_fonts
from listing_approval import render_listing_approval
from replacement import render_replacement, _FONT_OPTIONS as REPL_FONT_OPTIONS, _COLOR_OPTIONS as REPL_COLOR_OPTIONS
from partner_upload import render_partner_upload
from crmc_package import render_crmc_package

st.set_page_config(
    page_title="AutoPrint Enterprise",
    page_icon="🖨️",
    layout="wide",
)

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

# Ana Mac'teki local Streamlit mi? (cloud Linux'ta çalışır). CRMC Paket gibi ağ paylaşımına
# bağlı sekmeler sadece local'de görünür; gerekirse AUTOPRINT_LOCAL=0/1 ile zorlanır.
IS_LOCAL = os.getenv("AUTOPRINT_LOCAL", "1" if sys.platform == "darwin" else "0") == "1"

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

/* ── Base ── */
html, body, [class*="css"], .stApp {
    font-family: 'Inter', sans-serif !important;
    background-color: #0e1117 !important;
}
.block-container {
    padding-top: 1.8rem !important;
    padding-bottom: 2rem !important;
    max-width: 1200px;
}

/* ── Sidebar ── */
section[data-testid="stSidebar"] > div:first-child {
    background: linear-gradient(180deg, #111827 0%, #0e1117 100%) !important;
    border-right: 1px solid #1f2937 !important;
}
section[data-testid="stSidebar"] .stButton > button {
    background: #1f2937 !important;
    color: #d1d5db !important;
    border: 1px solid #374151 !important;
    border-radius: 8px !important;
    font-size: 0.85rem !important;
    padding: 0.45rem 1rem !important;
    transition: all 0.2s !important;
    width: 100% !important;
}
section[data-testid="stSidebar"] .stButton > button:hover {
    background: #374151 !important;
    border-color: #4a90d9 !important;
    color: #fff !important;
}

/* ── Tab'lar ── */
.stTabs [data-baseweb="tab-list"] {
    background: #161b27 !important;
    border-radius: 10px !important;
    padding: 4px !important;
    gap: 2px !important;
    border: 1px solid #1f2937 !important;
}
.stTabs [data-baseweb="tab"] {
    border-radius: 8px !important;
    font-weight: 500 !important;
    font-size: 0.88rem !important;
    color: #9ca3af !important;
    padding: 0.5rem 1.2rem !important;
    transition: all 0.2s !important;
    border: none !important;
}
.stTabs [aria-selected="true"] {
    background: linear-gradient(135deg, #1d4ed8, #4a90d9) !important;
    color: #fff !important;
    box-shadow: 0 2px 8px rgba(74,144,217,0.4) !important;
}

/* ── Primary buton ── */
.stButton > button[kind="primary"],
button[data-testid="baseButton-primary"] {
    background: linear-gradient(135deg, #1d4ed8, #4a90d9) !important;
    color: #fff !important;
    border: none !important;
    border-radius: 8px !important;
    font-weight: 600 !important;
    font-size: 0.9rem !important;
    padding: 0.55rem 1.4rem !important;
    box-shadow: 0 2px 8px rgba(74,144,217,0.3) !important;
    transition: all 0.2s !important;
}
.stButton > button[kind="primary"]:hover,
button[data-testid="baseButton-primary"]:hover {
    transform: translateY(-2px) !important;
    box-shadow: 0 6px 16px rgba(74,144,217,0.45) !important;
    background: linear-gradient(135deg, #2563eb, #60a5fa) !important;
}

/* ── Secondary buton ── */
.stButton > button[kind="secondary"],
button[data-testid="baseButton-secondary"] {
    background: #1f2937 !important;
    color: #d1d5db !important;
    border: 1px solid #374151 !important;
    border-radius: 8px !important;
    font-weight: 500 !important;
    transition: all 0.2s !important;
}
.stButton > button[kind="secondary"]:hover {
    background: #374151 !important;
    border-color: #6b7280 !important;
    color: #fff !important;
}

/* ── Metric kartları ── */
[data-testid="stMetric"] {
    background: linear-gradient(135deg, #161b27, #1a2035) !important;
    border: 1px solid #1f2937 !important;
    border-radius: 12px !important;
    padding: 1.2rem 1.4rem !important;
    box-shadow: 0 2px 12px rgba(0,0,0,0.3) !important;
    transition: transform 0.2s !important;
}
[data-testid="stMetric"]:hover { transform: translateY(-2px) !important; }
[data-testid="stMetricValue"] {
    font-size: 2.2rem !important;
    font-weight: 700 !important;
    background: linear-gradient(135deg, #60a5fa, #4a90d9);
    -webkit-background-clip: text !important;
    -webkit-text-fill-color: transparent !important;
}
[data-testid="stMetricLabel"] {
    font-size: 0.75rem !important;
    color: #6b7280 !important;
    text-transform: uppercase !important;
    letter-spacing: 0.8px !important;
    font-weight: 600 !important;
}

/* ── Dataframe ── */
[data-testid="stDataFrame"] {
    border-radius: 10px !important;
    overflow: hidden !important;
    border: 1px solid #1f2937 !important;
}

/* ── File uploader ── */
[data-testid="stFileUploader"] > div {
    border: 2px dashed #374151 !important;
    border-radius: 12px !important;
    background: #161b27 !important;
    transition: all 0.25s !important;
}
[data-testid="stFileUploader"] > div:hover {
    border-color: #4a90d9 !important;
    background: #1a2035 !important;
}

/* ── Expander ── */
[data-testid="stExpander"] {
    border: 1px solid #1f2937 !important;
    border-radius: 10px !important;
    background: #161b27 !important;
    overflow: hidden !important;
}
[data-testid="stExpander"] summary {
    font-weight: 500 !important;
    color: #d1d5db !important;
}

/* ── Input alanları ── */
.stTextInput > div > div > input,
.stTextArea > div > div > textarea,
.stSelectbox > div > div {
    background: #1f2937 !important;
    border: 1px solid #374151 !important;
    border-radius: 8px !important;
    color: #f3f4f6 !important;
    transition: border-color 0.2s !important;
}
.stTextInput > div > div > input:focus,
.stTextArea > div > div > textarea:focus {
    border-color: #4a90d9 !important;
    box-shadow: 0 0 0 2px rgba(74,144,217,0.2) !important;
}

/* ── Divider ── */
hr { border-color: #1f2937 !important; margin: 1rem 0 !important; }

/* ── Success/Error/Info ── */
[data-testid="stAlert"] { border-radius: 10px !important; border-left-width: 4px !important; }

/* ── Spinner ── */
.stSpinner > div { border-top-color: #4a90d9 !important; }

/* ── Scrollbar ── */
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: #0e1117; }
::-webkit-scrollbar-thumb { background: #374151; border-radius: 3px; }
::-webkit-scrollbar-thumb:hover { background: #4a90d9; }
</style>
""", unsafe_allow_html=True)


# ── Şifre kontrolü ───────────────────────────────────────────────────────────
def _check_auth() -> bool:
    return st.session_state.get("authenticated", False)


def _render_login_sidebar() -> None:
    st.sidebar.markdown("### 🔐 Giriş")
    with st.sidebar.form("sidebar_login_form"):
        pwd = st.text_input("Şifre", type="password", placeholder="Şifrenizi girin", label_visibility="collapsed")
        submitted = st.form_submit_button("Giriş Yap", use_container_width=True)
        if submitted:
            if not ADMIN_PASSWORD:
                st.error("ADMIN_PASSWORD yapılandırılmamış.")
            elif pwd == ADMIN_PASSWORD:
                st.session_state["authenticated"] = True
                st.rerun()
            else:
                st.error("Hatalı şifre.")


def _render_login_page() -> None:
    """Giriş yapılmamışsa sayfa ortasında login kartı göster."""
    _, col, _ = st.columns([1, 2, 1])
    with col:
        st.markdown("""
        <div style="
            background: #1a1d2e;
            border: 1px solid #2d3147;
            border-radius: 14px;
            padding: 2rem 2rem 1rem 2rem;
            text-align: center;
            box-shadow: 0 8px 32px rgba(0,0,0,0.4);
            margin-top: 4rem;
            margin-bottom: 1rem;
        ">
            <div style="font-size: 2.5rem; margin-bottom: 0.5rem;">🖨️</div>
            <div style="font-size: 1.4rem; font-weight: 700; color: #f0f2f6; margin-bottom: 0.3rem;">AutoPrint Enterprise</div>
            <div style="font-size: 0.85rem; color: #8b92a5;">Yönetim Paneli</div>
        </div>
        """, unsafe_allow_html=True)
        with st.form("main_login_form"):
            pwd = st.text_input("Yönetici Şifresi", type="password", placeholder="Şifrenizi girin")
            submitted = st.form_submit_button("Giriş Yap", type="primary", use_container_width=True)
            if submitted:
                if not ADMIN_PASSWORD:
                    st.error("Sunucuda ADMIN_PASSWORD yapılandırılmamış.")
                elif pwd == ADMIN_PASSWORD:
                    st.session_state["authenticated"] = True
                    st.rerun()
                else:
                    st.error("Hatalı şifre.")


# ── Google Sheets bağlantısı (uygulama ömrü boyunca tek instance) ────────────
@st.cache_resource
def _get_sheets_client():
    from analytics.sheets import SheetsClient
    return SheetsClient()


def _sheets() -> "SheetsClient | None":
    """SheetsClient döner. Bağlantı yoksa None + sidebar uyarısı."""
    try:
        return _get_sheets_client()
    except Exception as e:
        st.session_state["sheets_error"] = str(e)
        return None


# ── Yardımcı fonksiyonlar ────────────────────────────────────────────────────
order_mgr = OrderManager()
LAST_SEND_FILE = Path(__file__).parent.parent / "data" / "last_send.json"


def _send_and_record(sc, orders: list[dict], send_pdf: bool) -> dict:
    """Illustrator'a gönderir ve sonucu hemen Sheets'e (Queue → Log) işler.
    İçinde Streamlit çağrısı yok: sayfa yenilenir/bağlantı koparsa Streamlit script'i bir
    sonraki st çağrısında durdurur; Log'a taşıma Illustrator biter bitmez burada yapıldığı
    için yarım kalmaz. Sonuç ayrıca data/last_send.json'a yazılır (ekranda kaybolursa)."""
    import json
    # Font adlarını Illustrator'ın beklediği isme çevir
    resolved_orders = []
    for _o in orders:
        _ro = dict(_o)
        _pt = detect_product_type(_ro.get("sku", ""))
        _ro["font_option"] = resolve_font(_pt, _ro.get("font_option", "SERIF"))
        resolved_orders.append(_ro)
    # Watchdog'un okuması için lokal orders.json'u da güncelle
    order_mgr.save_orders(resolved_orders)

    started = datetime.now().isoformat(timespec="seconds")
    result = JSXTrigger().trigger_batch(resolved_orders, save_pdf=send_pdf)
    if result["success"]:
        # JSX'te hata veren siparişler kuyrukta kalır
        failed = set(result.get("failed_ids") or [])
        done_orders = [o for o in orders if str(o["order_item_id"]) not in failed]
        batch_result = sc.mark_processed_batch([str(o["order_item_id"]) for o in done_orders])
        for order in done_orders:
            order_mgr.mark_processed(str(order["order_item_id"]), bool(order.get("is_manual", False)))
        last = {
            "success": True,
            "moved": batch_result["moved"],
            "not_found": batch_result["not_found"],
            "sheets": result.get("sheets"),
            "skipped": result.get("skipped", 0),
            "failed_ids": sorted(failed),
            "jsx_errors": result.get("jsx_errors", ""),
            "returncode": result["returncode"],
            "output": result["output"],
            "stderr": result["error"],
        }
    else:
        last = {
            "success": False,
            "error": result["error"],
            "returncode": result["returncode"],
            "output": result["output"],
            "stderr": result["error"],
        }
    try:
        LAST_SEND_FILE.write_text(json.dumps(
            dict(last, started_at=started, finished_at=datetime.now().isoformat(timespec="seconds"),
                 order_count=len(orders)), ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return last


def _printed_but_queued(orders: list[dict]) -> list[dict]:
    """Illustrator'ın basıp processed_orders.txt'e yazdığı ama kuyrukta kalmış (Log'a
    taşınmamış) siparişler. Manuel siparişler orada kayıtlı olmadığı için listelenmez."""
    done = order_mgr.get_processed_ids()
    return [o for o in orders if not o.get("is_manual") and str(o.get("order_item_id", "")) in done]


def _orders_to_df(orders: list[dict], font_map: dict | None = None) -> pd.DataFrame:
    rows = []
    for o in orders:
        pt = detect_product_type(o.get("sku", ""))
        font = resolve_font(pt, o.get("font_option", "SERIF"))
        rows.append({
            "Order ID":    str(o.get("order_id", "")),
            "Item ID":     str(o.get("order_item_id", "")),
            "SKU":         o.get("sku", ""),
            "Adet":        o.get("qty", 1),
            "İsim":        o.get("name", ""),
            "Yıl":         o.get("year", ""),
            "Mesaj":       o.get("message", ""),
            "Ürün Tipi":   pt,
            "Font (JSX)":  font,
            "Renk":        o.get("color_option", ""),
            "Sipariş Tarihi": o.get("order_date", ""),
            "Hesap":       o.get("seller_name", ""),
            "Fiyat ($)":   o.get("item_price", 0.0),
            "Kargo ($)":   o.get("shipping_fee", 0.0),
            "Gift Box":    "✓" if o.get("gift_box") else "✗",
            "Manuel":      "✓" if o.get("is_manual") else "",
            "Kaynak":      o.get("source", "internal") or "internal",
        })
    return pd.DataFrame(rows)


def _font_label_for(value) -> str | None:
    """Sheets'teki font değerini (SERIF, Great Vibes, GreatVibes-Regular...) form etiketine çevirir."""
    v = str(value or "").strip()
    if not v:
        return None
    target = resolve_font("round_ceramic", v)
    for label, code in REPL_FONT_OPTIONS.items():
        if v.lower() in (label.lower(), code.lower()) or resolve_font("round_ceramic", code) == target:
            return label
    return None


def _fill_manual_form(o: dict) -> None:
    """Bulunan siparişi manuel sipariş formunun alanlarına yazar."""
    st.session_state["m_order_id"] = str(o.get("order_id", ""))
    st.session_state["m_order_item_id"] = ""  # boş: yeni manuel ID üretilir (eski ID duplicate sayılır)
    st.session_state["m_sku"] = str(o.get("sku", ""))
    try:
        st.session_state["m_qty"] = min(max(int(o.get("qty") or 1), 1), 99)
    except (ValueError, TypeError):
        st.session_state["m_qty"] = 1
    st.session_state["m_year"] = str(o.get("year", "") or "")
    st.session_state["m_message"] = str(o.get("message", "") or "")
    raw_font = str(o.get("font_option", "") or "").strip()
    label = _font_label_for(raw_font)
    st.session_state["m_font_extra"] = None
    if label:
        st.session_state["m_font"] = label
    elif raw_font and "#" not in raw_font:  # "#" = font sütununa yanlış yazılmış renk
        # Listede olmayan font (Charm, Lato...): siparişteki haliyle ek seçenek olarak sun
        extra = f"{raw_font} (siparişteki font)"
        st.session_state["m_font_extra"] = (extra, raw_font)
        st.session_state["m_font"] = extra
    else:
        st.session_state["m_font"] = list(REPL_FONT_OPTIONS.keys())[0]
    color = str(o.get("color_option", "") or "").upper()
    st.session_state["m_color"] = color if color in REPL_COLOR_OPTIONS else "BLACK"
    for n in range(1, 11):
        key = "name" if n == 1 else f"name{n}"
        st.session_state[f"m_name_{n}"] = str(o.get(key, "") or "")


def _validate_manual(sku) -> list[str]:
    errors = []
    if not sku.strip(): errors.append("SKU zorunlu.")
    return errors


# ── Sidebar başlık ───────────────────────────────────────────────────────────
st.sidebar.markdown("""
<div style="padding: 0.8rem 0 1.2rem 0; border-bottom: 1px solid #2d3147; margin-bottom: 1rem;">
    <div style="font-size: 1.1rem; font-weight: 700; letter-spacing: 0.3px;">🖨️ AutoPrint</div>
    <div style="font-size: 0.72rem; color: #8b92a5; margin-top: 2px;">Enterprise Panel</div>
</div>
""", unsafe_allow_html=True)

authenticated = _check_auth()

if not authenticated:
    _render_login_page()
    _render_login_sidebar()
else:
    st.sidebar.markdown(f"""
    <div style="font-size: 0.78rem; color: #8b92a5; margin-bottom: 0.8rem;">
        Hoş geldin 👋
    </div>
    """, unsafe_allow_html=True)
    if st.sidebar.button("Çıkış Yap", use_container_width=True):
        st.session_state["authenticated"] = False
        st.rerun()

st.sidebar.markdown("<div style='margin-top:1rem;border-top:1px solid #2d3147;padding-top:1rem;'></div>", unsafe_allow_html=True)

sc = _sheets()
if sc:
    st.sidebar.markdown("🟢 &nbsp;**Google Sheets bağlı**", unsafe_allow_html=True)
else:
    err = st.session_state.get("sheets_error", "Bilinmeyen hata")
    st.sidebar.error(f"Sheets bağlantısı yok:\n{err}")

# ── Sayfa başlığı (giriş yapılmışsa) ─────────────────────────────────────────
if authenticated:
    st.markdown("""
    <div style="display:flex; align-items:center; gap:0.8rem; margin-bottom:1rem;">
        <span style="font-size:1.8rem;">🖨️</span>
        <div>
            <div style="font-size:1.5rem; font-weight:700; line-height:1.2;">AutoPrint Enterprise</div>
            <div style="font-size:0.8rem; color:#8b92a5;">Sipariş Yönetim Paneli</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

if "last_result" not in st.session_state and LAST_SEND_FILE.exists():
    try:
        import json as _json
        _last = _json.loads(LAST_SEND_FILE.read_text(encoding="utf-8"))
        st.caption(f"Son gönderim ({_last.get('finished_at', '?')}): "
                   + (f"başarılı, {_last.get('moved', 0)} sipariş Log'a taşındı" if _last.get("success")
                      else f"başarısız: {_last.get('error', '?')}"))
    except (OSError, ValueError):
        pass

if "last_result" in st.session_state:
    r = st.session_state["last_result"]
    if r.get("success"):
        msg = f"Son gönderim başarılı — {r.get('moved', 0)} sipariş işlendi."
        if r.get("not_found"):
            msg += f" Bulunamayan ID'ler: {', '.join(r['not_found'])}"
        st.info(msg)
        if r.get("failed_ids"):
            st.error(
                f"⚠️ {len(r['failed_ids'])} sipariş Illustrator'da oluşturulamadı ve kuyrukta bırakıldı: "
                f"{', '.join(r['failed_ids'])}\n\n{r.get('jsx_errors', '')}"
            )
        if r.get("sheets") == 0 and r.get("skipped"):
            st.warning(
                f"⚠️ Yeni sheet oluşturulmadı: {r['skipped']} sipariş daha önceki bir batch'te zaten "
                "oluşturulmuştu (processed_orders.txt). Dosyalar önceki batch klasöründe olmalı."
            )
    else:
        st.warning(f"Son gönderim başarısız: {r.get('error', '?')}")
    if r.get("returncode") is not None:
        st.caption(f"osascript return code: {r['returncode']}")
    if r.get("output"):
        with st.expander("osascript çıktısı"):
            st.code(r["output"], language=None)
    if r.get("stderr"):
        with st.expander("osascript stderr"):
            st.code(r["stderr"], language=None)

if authenticated:
    _tab_names = ["📤 Yükle", "🤝 Partner", "📋 Kuyruk", "📊 Dashboard", "⚙️ Admin", "📝 Listing Onay", "🔄 Replacement"]
    if IS_LOCAL:
        _tab_names.append("📦 CRMC Paket")
    _tabs = st.tabs(_tab_names)
    tab_upload, tab_partner, tab_queue, tab_dashboard, tab_admin, tab_listing, tab_replacement = _tabs[:7]
    tab_crmc = _tabs[7] if IS_LOCAL else None
else:
    tab_upload, tab_partner, tab_listing, tab_replacement = st.tabs(
        ["📤 Yükle", "🤝 Partner", "📝 Listing Onay", "🔄 Replacement"]
    )


# ──────────────────────────────────────────────────────────────────────────────
# TAB 1: UPLOAD
# ──────────────────────────────────────────────────────────────────────────────
with tab_upload:
    st.subheader("Packing Slip Yükle")

    upload_platform = st.radio(
        "Kaynak", ["Amazon", "Etsy", "Shopify"], horizontal=True, key="upload_platform"
    )
    upload_platform_key = upload_platform.lower()

    if upload_platform_key == "amazon":
        uploaded_files = st.file_uploader(
            "HTML veya TXT packing slip dosyası seçin",
            type=["html", "htm", "txt"],
            accept_multiple_files=True,
        )
    elif upload_platform_key == "shopify":
        uploaded_files = st.file_uploader(
            "Shopify (Ornament Village) Packing Slip PDF",
            type=["pdf"],
            accept_multiple_files=True,
            key="upload_shopify",
        )
    else:
        uploaded_files = st.file_uploader(
            "Etsy Packing Slip PDF",
            type=["pdf"],
            accept_multiple_files=True,
        )

    if uploaded_files:
        with st.spinner("Parse ediliyor..."):
            all_parsed, all_warnings = parse_uploaded_files(uploaded_files, upload_platform_key)

        if all_warnings:
            with st.expander(f"⚠️ {len(all_warnings)} uyarı"):
                for w in all_warnings:
                    st.warning(w)

        if all_parsed:
            for o in all_parsed:
                o.setdefault("source", "internal")
                o.setdefault("platform", upload_platform_key)
            if upload_platform_key in ("etsy", "shopify") and sc:
                try:
                    no_font = apply_sku_fonts(all_parsed, sc.get_sku_fonts())
                    if no_font:
                        st.info(
                            "SKUFonts sekmesinde fontu olmayan SKU'lar (Monotype Corsiva kullanılacak): "
                            + ", ".join(no_font)
                        )
                except Exception as exc:
                    st.warning(f"SKUFonts okunamadı, varsayılan font kullanılacak: {exc}")
            st.success(f"{len(all_parsed)} sipariş parse edildi. Aşağıyı kontrol edin:")
            st.dataframe(_orders_to_df(all_parsed), use_container_width=True)

            col_add, col_backfill = st.columns(2)

            with col_backfill:
                if st.button("🔄 Log'u Güncelle (Backfill)", type="secondary", use_container_width=True):
                    if sc:
                        with st.spinner("Log satırları güncelleniyor..."):
                            result = sc.backfill_log_fields(
                                all_parsed,
                                fields=["order_date", "item_price", "shipping_fee", "gift_box", "seller_name"]
                            )
                        st.success(f"{result['updated']} satır güncellendi, {result['not_found']} bulunamadı.")
                    else:
                        st.error("Google Sheets bağlantısı yok.")

            with col_add:
                if st.button("✅ Kuyruğa Ekle", type="primary", use_container_width=True):
                    if sc:
                        with st.spinner("Google Sheets'e yazılıyor..."):
                            result = sc.append_queue(all_parsed)
                        st.session_state["last_upload"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        if result["added"] > 0:
                            st.success(f"✅ {result['added']} sipariş kuyruğa eklendi.")
                        if result["skipped_duplicates"] > 0:
                            st.warning(
                                f"⚠️ {result['skipped_duplicates']} sipariş atlandı — "
                                f"zaten kuyrukta veya daha önce işlenmiş. "
                                f"ID'ler: {', '.join(result['skipped_ids'])}"
                            )
                        if result["added"] == 0 and result["skipped_duplicates"] == 0:
                            st.error("Hiç sipariş eklenemedi.")
                    else:
                        st.error("Google Sheets bağlantısı yok — sipariş eklenemiyor.")
        else:
            st.warning("Parse edilebilir sipariş bulunamadı.")

    st.divider()

    with st.expander("✏️ Manuel Sipariş Ekle"):
        # ── Order ID ile daha önce yüklenmiş siparişi bul, formu doldur ──
        lk_col1, lk_col2 = st.columns([3, 1])
        with lk_col1:
            lookup_id = st.text_input(
                "Order ID ile bilgileri getir (isteğe bağlı)",
                placeholder="123-4567890-1234567", key="m_lookup_id",
            )
        with lk_col2:
            st.markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
            do_lookup = st.button("🔎 Bilgileri Getir", use_container_width=True)
        if do_lookup:
            st.session_state.pop("m_lookup_results", None)
            if not lookup_id.strip():
                st.warning("Bir Order ID yazın.")
            elif not sc:
                st.error("Google Sheets bağlantısı yok.")
            else:
                oid = lookup_id.strip()
                with st.spinner("Sipariş aranıyor..."):
                    found: dict[str, dict] = {}
                    for row in sc.get_log() + sc.get_queue():  # kuyruktaki daha günceldir, sona yazılır
                        if str(row.get("order_id", "")).strip() == oid:
                            found[str(row.get("order_item_id", ""))] = row
                matches = list(found.values())
                if not matches:
                    st.warning("Bu Order ID sistemde bulunamadı. Bilgileri elle girin.")
                elif len(matches) == 1:
                    _fill_manual_form(matches[0])
                    st.rerun()
                else:
                    st.session_state["m_lookup_results"] = matches

        lookup_results = st.session_state.get("m_lookup_results")
        if lookup_results:
            st.info(f"Bu siparişte {len(lookup_results)} ürün var. Hangisini eklemek istiyorsunuz?")
            pick_labels = [
                f"{i+1}. {r.get('sku', '?')}  —  {r.get('name', '') or '-'}"
                for i, r in enumerate(lookup_results)
            ]
            pick = st.selectbox("Ürün", pick_labels, key="m_lookup_pick")
            if st.button("Forma Aktar"):
                _fill_manual_form(lookup_results[pick_labels.index(pick)])
                st.session_state.pop("m_lookup_results", None)
                st.rerun()

        font_options = dict(REPL_FONT_OPTIONS)
        if st.session_state.get("m_font_extra"):
            extra_label, extra_value = st.session_state["m_font_extra"]
            font_options[extra_label] = extra_value

        st.session_state.setdefault("m_qty", 1)
        with st.form("manual_order_form"):
            col1, col2, col3 = st.columns(3)
            with col1:
                m_order_id      = st.text_input("Order ID", placeholder="123-4567890-1234567", key="m_order_id")
                m_order_item_id = st.text_input("Order Item ID", placeholder="Boş bırakılırsa otomatik", key="m_order_item_id")
                m_sku           = st.text_input("SKU *", placeholder="CRMC1246", key="m_sku")
                m_qty           = st.number_input("Adet", min_value=1, max_value=99, key="m_qty")
                m_year          = st.text_input("Yıl", placeholder="2024", key="m_year")
                m_message       = st.text_area("Mesaj", height=80, key="m_message")
            with col2:
                m_font_label = st.selectbox("Font", list(font_options.keys()), key="m_font")
                m_color      = st.selectbox("Renk", REPL_COLOR_OPTIONS, key="m_color")
                st.markdown("**İsimler**")
                m_names = []
                for n in range(1, 11):
                    label = "İsim" if n == 1 else f"İsim {n}"
                    m_names.append(st.text_input(label, key=f"m_name_{n}"))
            with col3:
                pass

            submitted = st.form_submit_button("Ekle")

        if submitted:
            errors = _validate_manual(m_sku)
            if errors:
                for e in errors:
                    st.error(e)
            elif not sc:
                st.error("Google Sheets bağlantısı yok.")
            else:
                order = {
                    "order_id":       m_order_id.strip() or f"MANUAL-{datetime.now().strftime('%Y%m%d%H%M%S')}",
                    "order_item_id":  m_order_item_id.strip() or f"M-{datetime.now().strftime('%Y%m%d%H%M%S%f')}",
                    "sku":            m_sku.strip(),
                    "qty":            int(m_qty),
                    "name":           m_names[0].strip(),
                    "year":           m_year.strip(),
                    "message":        m_message.strip(),
                    "font_option":    font_options[m_font_label],
                    "color_option":   m_color,
                    "is_manual":      True,
                    "source":         "internal",
                }
                for i, name_val in enumerate(m_names[1:], start=2):
                    if name_val.strip():
                        order[f"name{i}"] = name_val.strip()

                result = sc.append_queue([order])
                if result["added"]:
                    st.session_state["last_upload"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    st.success("Manuel sipariş eklendi.")
                else:
                    st.warning("Bu sipariş zaten kuyrukta veya işlendi.")


# ──────────────────────────────────────────────────────────────────────────────
# TAB: PARTNER UPLOAD  (her kullanıcı erişebilir)
# ──────────────────────────────────────────────────────────────────────────────
with tab_partner:
    render_partner_upload(sc)

# ──────────────────────────────────────────────────────────────────────────────
# TAB: LISTING APPROVAL  (her kullanıcı erişebilir)
# ──────────────────────────────────────────────────────────────────────────────
with tab_listing:
    render_listing_approval()

# ──────────────────────────────────────────────────────────────────────────────
# TAB: REPLACEMENT  (Add: şifresiz — Pending: HQ şifreli)
# ──────────────────────────────────────────────────────────────────────────────
with tab_replacement:
    render_replacement(sc)

# ──────────────────────────────────────────────────────────────────────────────
# TAB 2: QUEUE  (sadece giriş yapılmışsa)
# ──────────────────────────────────────────────────────────────────────────────
if not authenticated:
    st.stop()

with tab_queue:
    col_title, col_refresh = st.columns([4, 1])
    with col_title:
        st.subheader("Sipariş Kuyruğu")
    with col_refresh:
        if st.button("🔄 Yenile"):
            # Sheet'e elle eklenen satırlar 2dk cache yüzünden görünmüyordu
            if sc and hasattr(sc, "clear_queue_cache"):
                sc.clear_queue_cache()
            st.rerun()

    if not sc:
        st.error("Google Sheets bağlantısı yok.")
    else:
        with st.spinner("Kuyruk yükleniyor..."):
            st.session_state["queue_orders"] = sc.get_queue()

        orders = st.session_state.get("queue_orders", [])

        if not orders:
            st.info("Kuyruk boş.")
        else:
            st.dataframe(_orders_to_df(orders), use_container_width=True)
            stuck = _printed_but_queued(orders)
            if stuck:
                st.warning(
                    f"⚠️ {len(stuck)} sipariş Illustrator'da basılmış (processed_orders.txt) ama kuyrukta "
                    "kalmış; önceki gönderimde Log'a taşıma yarım kalmış olabilir. Tekrar gönderilirse "
                    "Illustrator bunları atlar. SKU'lar: " + ", ".join(sorted({o['sku'] for o in stuck}))
                )
                if st.button(f"📥 Bu {len(stuck)} siparişi Log'a taşı", key="move_stuck",
                             disabled=illustrator_busy()):
                    with st.spinner("Log'a taşınıyor..."):
                        r = sc.mark_processed_batch([str(o["order_item_id"]) for o in stuck])
                    st.session_state.pop("queue_orders", None)
                    st.success(f"{r['moved']} sipariş Log'a taşındı.")
                    st.rerun()
            unknown = [o["sku"] for o in orders if detect_product_type(o.get("sku","")) == "unknown"]
            if unknown:
                st.warning(f"⚠️ Template bulunamayan SKU'lar (işlenmeyecek): {', '.join(set(unknown))}")
            _id_counts = Counter(str(o.get("order_item_id", "")) for o in orders)
            dup_ids = [i for i, c in _id_counts.items() if c > 1]
            if dup_ids:
                st.warning(
                    f"⚠️ {len(dup_ids)} Order Item ID kuyrukta birden fazla satırda var "
                    f"({sum(_id_counts[i] for i in dup_ids)} satır). Sheet'te satır kopyalarken "
                    "order_item_id'nin her satırda farklı olması gerekir; aynı ID'li satırlardan biri "
                    "işlenince hepsi Log'a taşınır."
                )
            st.divider()

            # Toplu baskı: sheet'ler .ai yerine PDF kaydedilir (VersaWorks'e direkt atmak için).
            # Her gönderimden sonra kapanır; normal siparişler hep .ai olarak kalır.
            if st.session_state.pop("send_pdf_reset", False):
                st.session_state["send_pdf"] = False
            send_pdf = st.checkbox(
                "📄 PDF olarak kaydet (toplu baskı)",
                key="send_pdf",
                help="Açıksa sheet'ler .ai yerine sadece PDF olarak kaydedilir. "
                     "Gönderimden sonra kendiliğinden kapanır.",
            )

            col_send, col_dry = st.columns(2)

            with col_send:
                busy = illustrator_busy()
                if busy:
                    st.info("⏳ Illustrator önceki gönderimi işliyor. Bitince (Illustrator'daki pencereyi "
                            "kapatınca) sayfayı yenileyin.")
                if st.button("🖨️ Illustrator'a Gönder", type="primary", use_container_width=True,
                             disabled=busy):
                    orders = st.session_state.get("queue_orders", [])
                    with st.spinner(
                        f"{len(orders)} sipariş Illustrator'a gönderiliyor"
                        + (" (PDF)..." if send_pdf else "...")
                    ):
                        st.session_state["last_result"] = _send_and_record(sc, orders, send_pdf)
                    st.session_state["send_pdf_reset"] = True
                    if st.session_state["last_result"]["success"]:
                        st.session_state.pop("queue_orders", None)
                    st.rerun()

            with col_dry:
                if st.button("🧪 Test Et (Dry-Run)", type="secondary", use_container_width=True):
                    lines = []
                    for order in orders:
                        pt   = detect_product_type(order["sku"])
                        font = resolve_font(pt, order.get("font_option", "SERIF"))
                        lines.append(
                            f"• [{order['order_item_id']}] SKU={order['sku']} "
                            f"→ tip={pt} font={font} renk={order.get('color_option','?')} "
                            f"isim={order.get('name','?')} "
                            f"{'[MANUEL]' if order.get('is_manual') else ''}"
                        )
                    jsx = JSXTrigger()
                    lines.append(f"\nJSX script: {jsx.jsx_path}")
                    st.info("**Dry-Run — JSX tetiklenmedi:**\n\n" + "\n".join(lines))

            st.divider()
            st.write("**Sipariş Sil:**")
            del_id = st.text_input("Order Item ID girin", key="del_id")
            if st.button("🗑️ Sil", type="secondary"):
                if del_id.strip():
                    if sc.remove_from_queue(del_id.strip()):
                        st.success(f"{del_id} kuyruktan silindi.")
                        st.rerun()
                    else:
                        st.error("Bu ID kuyrukta bulunamadı.")
                else:
                    st.warning("Bir ID girin.")


# ──────────────────────────────────────────────────────────────────────────────
# TAB 3: DASHBOARD
# ──────────────────────────────────────────────────────────────────────────────
with tab_dashboard:
    st.subheader("Dashboard")

    if not sc:
        st.error("Google Sheets bağlantısı yok.")
    else:
        with st.spinner("Veriler yükleniyor..."):
            queue_orders = sc.get_queue()
            log_rows     = sc.get_log()
            costs_map    = sc.get_costs()

        # ── Tarih filtresi ───────────────────────────────────────────────────
        from datetime import date, timedelta
        filter_col, _ = st.columns([2, 4])
        with filter_col:
            date_filter = st.selectbox(
                "Dönem", ["Tüm Zamanlar", "Bu Ay", "Bu Hafta", "Bugün"],
                key="dash_date_filter", label_visibility="collapsed"
            )
        today = date.today()
        if date_filter == "Bu Hafta":
            cutoff = today - timedelta(days=today.weekday())
        elif date_filter == "Bu Ay":
            cutoff = today.replace(day=1)
        elif date_filter == "Bugün":
            cutoff = today
        else:
            cutoff = None

        def _in_range(row: dict) -> bool:
            if cutoff is None:
                return True
            proc = str(row.get("processed_at", "") or "")[:10]
            try:
                return date.fromisoformat(proc) >= cutoff
            except ValueError:
                return True

        filtered_log = [
            r for r in log_rows
            if _in_range(r)
            and not r.get("is_manual")
            and (not r.get("source") or r.get("source") == "internal")
        ]

        # ── Üst metrikler ───────────────────────────────────────────────────
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Kuyrukta",        len(queue_orders))
        col2.metric("Toplam İşlenen",  len(filtered_log))

        total_revenue  = sum(float(r.get("item_price", 0) or 0) for r in filtered_log)
        total_shipping = sum(float(r.get("shipping_fee", 0) or 0) for r in filtered_log)
        col3.metric("Toplam Ciro",     f"${total_revenue:,.2f}")
        col4.metric("Toplam Kargo",    f"${total_shipping:,.2f}")

        col5, col6, col7, col8 = st.columns(4)
        gift_count = sum(1 for r in filtered_log if r.get("gift_box"))
        gift_pct   = (gift_count / len(filtered_log) * 100) if filtered_log else 0.0
        col5.metric("Gift Box",        f"{gift_count}  ({gift_pct:.0f}%)")
        total_qty = sum(int(r.get("qty", 1) or 1) for r in filtered_log)
        col6.metric("Toplam Adet",     total_qty)

        nonzero_prices = [float(r.get("item_price", 0) or 0) for r in filtered_log if float(r.get("item_price", 0) or 0) > 0]
        avg_price = sum(nonzero_prices) / len(nonzero_prices) if nonzero_prices else 0.0
        col7.metric("Ort. Sipariş Değeri", f"${avg_price:.2f}")
        col8.metric("Toplam Gelir",        f"${total_revenue + total_shipping:,.2f}")

        st.divider()

        # ── SKU Kârlılık Tablosu ────────────────────────────────────────────
        if filtered_log:
            st.markdown("#### SKU Satış & Kâr Analizi")

            sku_stats: dict[str, dict] = {}
            for r in filtered_log:
                sku = r.get("sku", "")
                if not sku:
                    continue
                if sku not in sku_stats:
                    sku_stats[sku] = {"qty": 0, "revenue": 0.0, "gift_count": 0}
                sku_stats[sku]["qty"]        += int(r.get("qty", 1) or 1)
                sku_stats[sku]["revenue"]    += float(r.get("item_price", 0) or 0)
                sku_stats[sku]["gift_count"] += 1 if r.get("gift_box") else 0

            profit_rows = []
            for sku, stat in sorted(sku_stats.items(), key=lambda x: -x[1]["revenue"]):
                cost      = costs_map.get(sku, None)
                revenue   = stat["revenue"]
                total_cost = cost * stat["qty"] if cost is not None else None
                profit    = revenue - total_cost if total_cost is not None else None
                margin    = (profit / revenue * 100) if (profit is not None and revenue > 0) else None
                profit_rows.append({
                    "SKU":          sku,
                    "Adet":         stat["qty"],
                    "Ciro ($)":     round(revenue, 2),
                    "Gift Box":     stat["gift_count"],
                    "Birim Maliyet": f"${cost:.2f}" if cost is not None else "—",
                    "Toplam Maliyet": f"${total_cost:.2f}" if total_cost is not None else "—",
                    "Kar ($)":      round(profit, 2) if profit is not None else "—",
                    "Margin (%)":   f"{margin:.1f}%" if margin is not None else "—",
                })

            st.dataframe(pd.DataFrame(profit_rows), use_container_width=True)

        st.divider()

        # ── Hesaba Göre Satış ───────────────────────────────────────────────
        if filtered_log:
            seller_stats: dict[str, dict] = {}
            for r in filtered_log:
                sn = r.get("seller_name", "") or "Bilinmiyor"
                if sn not in seller_stats:
                    seller_stats[sn] = {"qty": 0, "revenue": 0.0}
                seller_stats[sn]["qty"]     += int(r.get("qty", 1) or 1)
                seller_stats[sn]["revenue"] += float(r.get("item_price", 0) or 0)

            if any(v["revenue"] > 0 or v["qty"] > 0 for v in seller_stats.values()):
                st.markdown("#### Hesaba Göre Satış")
                seller_df = pd.DataFrame([
                    {"Hesap": k, "Sipariş Adedi": v["qty"], "Ciro ($)": round(v["revenue"], 2)}
                    for k, v in sorted(seller_stats.items(), key=lambda x: -x[1]["revenue"])
                ])
                st.dataframe(seller_df, use_container_width=True)
                st.divider()

        # ── Ürün Tipi & Günlük Üretim ───────────────────────────────────────
        col_chart, col_daily = st.columns(2)

        with col_chart:
            st.markdown("#### Ürün Tipi Dağılımı")
            if filtered_log:
                pt_counts: dict[str, int] = {}
                for r in filtered_log:
                    pt = detect_product_type(r.get("sku", ""))
                    pt_counts[pt] = pt_counts.get(pt, 0) + 1
                st.bar_chart(pt_counts)
            else:
                st.info("Veri yok.")

        with col_daily:
            st.markdown("#### Günlük Üretim (İşlenme Tarihi)")
            if filtered_log:
                daily: dict[str, int] = {}
                for r in filtered_log:
                    proc = str(r.get("processed_at", "") or "")
                    if proc and len(proc) >= 10:
                        daily[proc[:10]] = daily.get(proc[:10], 0) + 1
                if daily:
                    st.bar_chart(pd.DataFrame(
                        sorted(daily.items(), key=lambda x: x[0])[-30:],
                        columns=["Tarih", "Adet"],
                    ).set_index("Tarih"))
                else:
                    st.info("Tarih verisi yok.")
            else:
                st.info("Veri yok.")

        st.divider()

        # ── Günlük Sipariş (Amazon Sipariş Tarihi) ──────────────────────────
        st.markdown("#### Günlük Sipariş (Amazon Sipariş Tarihi)")
        if filtered_log:
            order_daily: dict[str, int] = {}
            for r in filtered_log:
                od = str(r.get("order_date", "") or "")
                if od and len(od) >= 10:
                    order_daily[od[:10]] = order_daily.get(od[:10], 0) + 1
            if order_daily:
                st.bar_chart(pd.DataFrame(
                    sorted(order_daily.items(), key=lambda x: x[0])[-30:],
                    columns=["Tarih", "Sipariş"],
                ).set_index("Tarih"))
            else:
                st.info("Sipariş tarihi verisi yok. Yeni yüklenen siparişlerde görünecek.")
        else:
            st.info("Veri yok.")

        st.divider()

        # ── Maliyet Güncelleme Formu ─────────────────────────────────────────
        with st.expander("💰 SKU Maliyet Güncelle"):
            with st.form("cost_form"):
                c1, c2 = st.columns(2)
                cost_sku   = c1.text_input("SKU", placeholder="CRMC1246")
                cost_value = c2.number_input("Birim Maliyet ($)", min_value=0.0, step=0.01, format="%.2f")
                if st.form_submit_button("Kaydet"):
                    if cost_sku.strip():
                        sc.upsert_cost(cost_sku.strip(), float(cost_value))
                        st.success(f"{cost_sku.strip()} → ${cost_value:.2f} kaydedildi.")
                        _get_sheets_client.clear()
                        st.rerun()
                    else:
                        st.error("SKU boş olamaz.")

            if costs_map:
                st.dataframe(
                    pd.DataFrame([{"SKU": k, "Maliyet ($)": v} for k, v in sorted(costs_map.items())]),
                    use_container_width=True,
                )

        st.divider()

        # ── Son İşlenen Siparişler ──────────────────────────────────────────
        st.markdown("#### Son İşlenen Siparişler")
        if filtered_log:
            recent = filtered_log[-20:][::-1]
            st.dataframe(
                pd.DataFrame([{
                    "Order Item ID": r.get("order_item_id", ""),
                    "SKU":           r.get("sku", ""),
                    "İsim":          r.get("name", ""),
                    "Fiyat ($)":     r.get("item_price", ""),
                    "Gift Box":      "✓" if r.get("gift_box") else "",
                    "İşlenme":       r.get("processed_at", ""),
                } for r in recent]),
                use_container_width=True,
            )
        else:
            st.info("Seçilen dönemde işlenmiş sipariş yok.")

        st.divider()

        # ── Partner Bazlı İstatistikler ─────────────────────────────────────
        st.markdown("#### Partner Bazlı İstatistikler")
        from analytics.sheets import get_partner_stats, get_platform_stats
        partner_filter_col, _ = st.columns([2, 4])
        with partner_filter_col:
            partner_period = st.selectbox(
                "Dönem", ["Tüm Zamanlar", "Son 30 Gün", "Son 7 Gün"],
                key="dash_partner_period", label_visibility="collapsed"
            )
        partner_days = {"Son 7 Gün": 7, "Son 30 Gün": 30}.get(partner_period)
        pstats = get_partner_stats(log_rows, days=partner_days)

        # partner_id → partner_name map
        try:
            _pid_to_name = {p["partner_id"].lower(): p["partner_name"] for p in sc.get_partners()}
        except Exception:
            _pid_to_name = {}

        if pstats:
            partner_rows = []
            for src, stat in sorted(pstats.items(), key=lambda x: -x[1]["orders"]):
                if src == "internal":
                    label = "İç Sipariş"
                else:
                    label = _pid_to_name.get(src.lower(), src)
                partner_rows.append({
                    "Partner":            label,
                    "Sipariş Sayısı":     stat["orders"],
                    "Ürün Adedi (Piece)": stat["items"],
                    "Gift Box Sayısı":    stat.get("giftboxes", 0),
                })
            partner_df = pd.DataFrame(partner_rows)
            st.dataframe(partner_df, use_container_width=True)
            st.bar_chart(partner_df.set_index("Partner")["Sipariş Sayısı"])
        else:
            st.info("Bu dönemde partner verisi yok.")

        st.divider()

        # ── Platform Bazlı İstatistikler ─────────────────────────────────────
        st.markdown("#### Platform Bazlı İstatistikler")
        plat_stats = get_platform_stats(log_rows, days=partner_days)
        if plat_stats:
            plat_rows = []
            for plat, stat in sorted(plat_stats.items(), key=lambda x: -x[1]["orders"]):
                plat_rows.append({"Platform": plat.capitalize(), "Sipariş Sayısı": stat["orders"], "Ürün Adedi": stat["items"]})
            plat_df = pd.DataFrame(plat_rows)
            st.dataframe(plat_df, use_container_width=True)
            st.bar_chart(plat_df.set_index("Platform")["Sipariş Sayısı"])
        else:
            st.info("Bu dönemde platform verisi yok.")


# ──────────────────────────────────────────────────────────────────────────────
# TAB 4: ADMIN
# ──────────────────────────────────────────────────────────────────────────────
with tab_admin:
    st.subheader("Admin Paneli")

    # ── Secrets debug ──────────────────────────────────────────────────────
    with st.expander("🔍 Secrets Debug", expanded=True):
        st.write("Secrets keys:", list(st.secrets.keys()))
        if "gcp_service_account" in st.secrets:
            st.write("gcp_service_account found")
        else:
            st.warning("gcp_service_account bulunamadı")
        if "GOOGLE_SHEETS_SPREADSHEET_ID" in st.secrets:
            st.write("SPREADSHEET_ID found:", st.secrets["GOOGLE_SHEETS_SPREADSHEET_ID"])
        else:
            st.warning("GOOGLE_SHEETS_SPREADSHEET_ID bulunamadı")
    # ── /Secrets debug ─────────────────────────────────────────────────────

    # Bağlantı durumu
    st.write("### Bağlantı Durumu")
    if sc:
        st.success("Google Sheets bağlantısı aktif")
        spreadsheet_id = os.getenv("GOOGLE_SHEETS_SPREADSHEET_ID", "—")
        st.write(f"**Spreadsheet ID:** `{spreadsheet_id}`")
        st.write(f"**Queue sheet:** `{os.getenv('GOOGLE_SHEETS_QUEUE_SHEET', 'Queue')}`")
        st.write(f"**Log sheet:** `{os.getenv('GOOGLE_SHEETS_LOG_SHEET', 'Log')}`")
    else:
        err = st.session_state.get("sheets_error", "Bilinmeyen hata")
        st.error(f"Bağlantı hatası: {err}")
        st.write("Kontrol et:")
        st.code(
            "GOOGLE_SHEETS_CREDENTIALS=credentials.json\n"
            "GOOGLE_SHEETS_SPREADSHEET_ID=<id>\n"
            "GOOGLE_SHEETS_QUEUE_SHEET=Queue\n"
            "GOOGLE_SHEETS_LOG_SHEET=Log"
        )

    st.divider()

    # İstatistikler
    st.write("### Sheet İstatistikleri")
    if sc:
        col1, col2, col3 = st.columns(3)
        with st.spinner("Sayılar alınıyor..."):
            counts = sc.row_counts()
        col1.metric("Queue Satır Sayısı", counts["queue"])
        col2.metric("Log Satır Sayısı",   counts["log"])
        col3.metric(
            "Son Yükleme",
            st.session_state.get("last_upload", "—"),
        )

    st.divider()

    # Bağlantı testi
    st.write("### Bağlantı Testi")
    if st.button("🔌 Bağlantıyı Yeniden Test Et"):
        _get_sheets_client.clear()
        st.session_state.pop("sheets_error", None)
        st.rerun()

    # ── Partner Yönetimi ───────────────────────────────────────────────────
    st.divider()
    st.write("### Partner Yönetimi")
    if sc:
        with st.form("partner_add_form"):
            pc1, pc2 = st.columns(2)
            new_pid   = pc1.text_input("Partner ID (slug)", placeholder="musteri_a")
            new_pname = pc2.text_input("Görünen İsim", placeholder="Müşteri A")
            if st.form_submit_button("Partner Ekle"):
                if new_pid.strip() and new_pname.strip():
                    sc.add_partner(new_pid.strip(), new_pname.strip())
                    _get_sheets_client.clear()
                    st.success(f"Partner eklendi: {new_pname.strip()} ({new_pid.strip()})")
                    st.rerun()
                else:
                    st.error("Partner ID ve İsim zorunludur.")

        try:
            all_partners = sc._partners.get_all_records(default_blank="")
        except Exception:
            all_partners = []

        if all_partners:
            st.dataframe(pd.DataFrame(all_partners), use_container_width=True)
            deact_id = st.text_input("Deaktif Et (Partner ID)", key="deact_pid")
            if st.button("Deaktif Et", type="secondary", key="btn_deact_partner"):
                if deact_id.strip():
                    if sc.deactivate_partner(deact_id.strip()):
                        _get_sheets_client.clear()
                        st.success(f"{deact_id} deaktif edildi.")
                        st.rerun()
                    else:
                        st.error("Partner bulunamadı.")
        else:
            st.info("Henüz partner yok.")
    else:
        st.error("Bağlantı yok.")

    # ── SKU İsimleri ──────────────────────────────────────────────────────────
    st.divider()
    st.write("### SKU İsimleri")
    if sc:
        try:
            partners = sc.get_partners()
        except Exception:
            partners = []

        if partners:
            partner_opts = {p["partner_name"]: p["partner_id"] for p in partners}
            sel_pname = st.selectbox("Partner", list(partner_opts.keys()), key="sku_names_partner")
            sel_pid   = partner_opts[sel_pname]

            # Mevcut isimler
            try:
                all_names = sc.get_sku_names(sel_pid)
                pid_names = all_names.get(sel_pid.lower(), {})
            except Exception:
                pid_names = {}

            if pid_names:
                rows = [{"SKU": k, "Ürün Adı": v} for k, v in sorted(pid_names.items())]
                st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
            else:
                st.info("Bu partner için henüz SKU ismi tanımlı değil.")

            # Ekle / Güncelle
            with st.form("sku_name_add_form"):
                sc1, sc2 = st.columns(2)
                new_sku_key  = sc1.text_input("SKU", placeholder="CRMC1246")
                new_sku_name = sc2.text_input("Ürün Adı", placeholder="Round Ceramic Ornament")
                if st.form_submit_button("Ekle / Güncelle"):
                    if new_sku_key.strip() and new_sku_name.strip():
                        sc.upsert_sku_name(sel_pid, new_sku_key.strip(), new_sku_name.strip())
                        st.success(f"{new_sku_key.strip().upper()} → {new_sku_name.strip()}")
                        st.rerun()
                    else:
                        st.error("SKU ve Ürün Adı zorunludur.")

            # Sil
            if pid_names:
                del_sku = st.selectbox("Sil", ["—"] + sorted(pid_names.keys()), key="sku_del_sel")
                if st.button("Sil", type="secondary", key="btn_del_sku_name"):
                    if del_sku != "—":
                        sc.delete_sku_name(sel_pid, del_sku)
                        st.success(f"{del_sku} silindi.")
                        st.rerun()
        else:
            st.info("Önce partner ekleyin.")
    else:
        st.error("Bağlantı yok.")

    # Tehlikeli işlemler
    st.divider()
    st.write("### Tehlikeli İşlemler")

    with st.expander("🔧 Sheet Header'larını Sıfırla"):
        st.warning("Queue ve Log verilerini siler, sütun sıralarını QUEUE_COLUMNS ile birebir eşitler. Eski hatalı veriler temizlenir.")
        if st.button("Header'ları Sıfırla", type="secondary", key="btn_reset_headers"):
            if sc:
                from analytics.sheets import QUEUE_COLUMNS, LOG_COLUMNS
                sc.clear_queue()
                sc.clear_log()
                sc._queue.update([QUEUE_COLUMNS], "1:1")
                sc._log.update([LOG_COLUMNS], "1:1")
                _get_sheets_client.clear()
                st.session_state.pop("queue_orders", None)
                st.success("Header'lar sıfırlandı. Siparişleri yeniden yükleyin.")
                st.rerun()
            else:
                st.error("Bağlantı yok.")

    with st.expander("⚠️ Queue'yu Temizle"):
        st.warning("Queue sheet'indeki TÜM aktif siparişleri siler. Geri alınamaz.")
        if st.button("Kuyruğu Temizle", type="secondary", key="btn_clear_queue"):
            if sc:
                n = sc.clear_queue()
                st.success(f"{n} satır silindi.")
                st.rerun()
            else:
                st.error("Bağlantı yok.")

    with st.expander("⚠️ Log'u Temizle"):
        st.warning("Log sheet'indeki TÜM işlenmiş sipariş geçmişini siler. Geri alınamaz.")
        if st.button("Log'u Temizle", type="secondary", key="btn_clear_log"):
            if sc:
                n = sc.clear_log()
                st.success(f"{n} satır silindi.")
                st.rerun()
            else:
                st.error("Bağlantı yok.")

    with st.expander("⚠️ Tüm Geçmişi Temizle"):
        st.warning("Queue + Log sheet'leri, processed_orders.txt ve batches klasörü silinir. Geri alınamaz.")
        if st.button("Tüm Geçmişi Temizle", type="secondary", key="btn_clear_all"):
            if sc:
                cleared = {}
                cleared["queue"] = sc.clear_queue()
                cleared["log"] = sc.clear_log()

                # processed_orders.txt'i boşalt
                proc_path = Path(os.getenv(
                    "PROCESSED_TXT_PATH",
                    str(Path.home() / "Desktop/autoprint-enterprise/data/processed_orders.txt")
                ))
                if proc_path.exists():
                    proc_path.write_text("", encoding="utf-8")
                    cleared["processed_txt"] = True

                # batches klasörünü temizle
                import shutil
                batches_path = Path(os.getenv(
                    "BATCH_LOG_BASE",
                    str(Path.home() / "Desktop/autoprint-enterprise/data/batches")
                ))
                batch_count = 0
                if batches_path.exists():
                    for item in batches_path.iterdir():
                        if item.is_dir():
                            shutil.rmtree(item)
                            batch_count += 1
                cleared["batches"] = batch_count

                # session_state temizle
                st.session_state.pop("queue_orders", None)
                st.session_state.pop("last_result", None)
                st.session_state.pop("last_upload", None)

                st.success(
                    f"Temizlendi — Queue: {cleared['queue']} satır, "
                    f"Log: {cleared['log']} satır, "
                    f"Batches: {cleared['batches']} klasör, "
                    f"processed_orders.txt: {'boşaltıldı' if cleared.get('processed_txt') else 'bulunamadı'}"
                )
                st.rerun()
            else:
                st.error("Bağlantı yok.")


# CRMC Paket en sonda çizilir: inbox taraması uzun sürse de diğer sekmeler (Kuyruk vb.) beklemesin
if tab_crmc is not None:
    with tab_crmc:
        render_crmc_package(sc)
