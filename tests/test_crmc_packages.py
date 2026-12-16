"""CRMC paket ayrıştırma/sıralama/PDF testleri. Çalıştır: python3 -m unittest tests.test_crmc_packages -v"""

import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pypdf import PdfReader

from core import crmc_packages as cp
from tests.crmc_fixtures import item, page, slips_pdf, zip_bytes

PREFIXES = ("crm", "acry")
OID = ["111-0000001-0000001", "111-0000002-0000002", "111-0000003-0000003",
       "111-0000004-0000004", "111-0000005-0000005", "111-0000006-0000006"]


def parse(pages):
    return cp.parse_slips(slips_pdf(pages), "pkg", "pkg.zip")


_BRAND_TMP = tempfile.TemporaryDirectory()


def setUpModule():
    # Testler gerçek data/crmc_branding.json ve .env markalama ayarından etkilenmesin (varsayılan: kapalı)
    cp.BRANDING_FILE = Path(_BRAND_TMP.name) / "crmc_branding.json"
    cp.PARSE_CACHE_FILE = Path(_BRAND_TMP.name) / "crmc_parse_cache.pkl"   # gerçek data/ önbelleğine yazılmasın
    for k in cp.BRANDING_DEFAULTS:
        os.environ.pop(k, None)


class ParseTests(unittest.TestCase):
    def test_single_labeled_block(self):
        blocks, warns = parse([page(OID[0], item("crmc1246", 2, fields={"NAME": "Emily", "YEAR": "2024"}))])
        self.assertEqual(len(blocks), 1)
        b = blocks[0]
        self.assertEqual(b.order_id, OID[0])
        self.assertEqual(b.pages, [0])
        self.assertEqual([(i.sku, i.qty) for i in b.items], [("crmc1246", 2)])
        self.assertEqual(b.items[0].fields["NAME"], "Emily")
        self.assertEqual(b.items[0].fields["YEAR"], "2024")
        self.assertTrue(b.gift_box)
        self.assertTrue(b.has_personalization)
        self.assertEqual(warns, [])

    def test_three_blocks(self):
        blocks, _ = parse([page(OID[i], item(f"crmc12{i}")) for i in range(3)])
        self.assertEqual([b.order_id for b in blocks], OID[:3])
        self.assertEqual([b.pages for b in blocks], [[0], [1], [2]])

    def test_overflow_block(self):
        blocks, warns = parse([
            page(OID[0], item("crmc1", fields={"NAME": "A"}) + item("crmc2", fields={"NAME": "B"})),
            page(OID[0], item("crmc3", fields={"NAME": "C"}), label=False),
            page(OID[1], item("crmc4")),
        ])
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0].pages, [0, 1])
        self.assertEqual(blocks[0].skus, ["crmc1", "crmc2", "crmc3"])
        self.assertEqual(blocks[0].page_count, 2)
        self.assertEqual(warns, [])

    def test_two_items(self):
        blocks, _ = parse([page(OID[0], item("crmc1", 1, gift=False) + item("acry1050", 3, gift=True))])
        self.assertEqual([(i.sku, i.qty, i.gift_box) for i in blocks[0].items],
                         [("crmc1", 1, False), ("acry1050", 3, True)])

    def test_no_personalization(self):
        blocks, _ = parse([page(OID[0], item("crmc1", gift=False))])
        self.assertFalse(blocks[0].has_personalization)
        self.assertFalse(blocks[0].gift_box)

    def test_message_key(self):
        blocks, _ = parse([page(OID[0], item("crmc1", fields={"MESSAGE": "Merry Christmas"}))])
        self.assertEqual(blocks[0].items[0].personalization, {"MESSAGE": "Merry Christmas"})

    def test_wrapped_title_and_gift_box(self):
        lines = ["crmc77 - (QTY: 1) - Personalized Family Ornament With", "Five Names",
                 "1. NAME: Jo", "2. GIFT BOX: Yes, add gift", "box."]
        it = parse([page(OID[0], lines)])[0][0].items[0]
        self.assertEqual(it.title, "Personalized Family Ornament With Five Names")
        self.assertEqual(it.fields["GIFT BOX"], "Yes, add gift box.")
        self.assertTrue(it.gift_box)

    def test_multiple_fields_on_one_line(self):
        lines = ["crmc1828 - (QTY: 1) - Princess Unicorn", "1. NAME: QUIN RYAN 2. YEAR: 2026",
                 "3. GIFT BOX: Yes, add gift", "box."]
        it = parse([page(OID[0], lines)])[0][0].items[0]
        self.assertEqual(it.fields, {"NAME": "QUIN RYAN", "YEAR": "2026", "GIFT BOX": "Yes, add gift box."})

    def test_starred_qty(self):
        lines = ["crmc2385 - (QTY: *2*) - Colombia", "1. NAME: Ana 2. YEAR: 2026"]
        it = parse([page(OID[0], lines)])[0][0].items[0]
        self.assertEqual((it.sku, it.qty, it.title, it.fields["NAME"]), ("crmc2385", 2, "Colombia", "Ana"))

    def test_item_line_variants(self):
        cases = {
            "crmc2471 - (QTY: 4) - New Orleans": ("crmc2471", 4, "New Orleans"),
            "crmc2471 - (QTY: *4*) - New Orleans": ("crmc2471", 4, "New Orleans"),
            "crmc2471 - (QTY:*4*) - New Orleans": ("crmc2471", 4, "New Orleans"),
            "crmc2471 - (QTY: * 4 *) - New Orleans": ("crmc2471", 4, "New Orleans"),
            "crmc2471-(qty :  *12* )-New Orleans": ("crmc2471", 12, "New Orleans"),
            "crmc2471 - (QTY: 1) - New Orleans": ("crmc2471", 1, "New Orleans"),
            "crmc2907 - (QTY: *2*) - Mr. & Mrs. - Wedding": ("crmc2907", 2, "Mr. & Mrs. - Wedding"),
            "crmc1 - (QTY: *3*)": ("crmc1", 3, ""),
        }
        for line, want in cases.items():
            self.assertEqual(cp.parse_item_line(line), want, line)
        for line in ["1. NAME: Ana", "Order ID: 111-0000001-0000001", "crmc2471 - (QTY: ) - X", ""]:
            self.assertIsNone(cp.parse_item_line(line), line)

    def test_starred_qty_synthetic_slip(self):
        lines = ["crmc2471 - (QTY: *4*) - New Orleans", "1. NAME: Emily & Jack", "Forever Together",
                 "2. YEAR: 2026", "3. GIFT BOX: Yes, add gift", "box."]
        blocks, warns = parse([page(OID[0], lines)])
        it = blocks[0].items[0]
        self.assertEqual((it.sku, it.qty, it.title), ("crmc2471", 4, "New Orleans"))
        self.assertEqual(it.fields["NAME"], "Emily & Jack Forever Together")
        self.assertTrue(it.gift_box)
        self.assertEqual((blocks[0].qty_total, blocks[0].multi_qty), (4, "crmc2471 x4"))
        self.assertEqual(warns, [])

    def test_unstarred_qty(self):
        blocks, _ = parse([page(OID[0], item("crmc2471", 1, "New Orleans"))])
        self.assertEqual((blocks[0].items[0].qty, blocks[0].qty_total, blocks[0].multi_qty), (1, 1, ""))

    def test_two_skus_starred_and_single(self):
        blocks, warns = parse([page(OID[0], item("crmc2471", 3, "New Orleans", {"NAME": "Ana"})
                                    + item("crmc1084", 1, "Daughter Xmas", {"NAME": "Lu"}, gift=False))])
        b = blocks[0]
        self.assertEqual([(i.sku, i.qty, i.title) for i in b.items],
                         [("crmc2471", 3, "New Orleans"), ("crmc1084", 1, "Daughter Xmas")])
        self.assertEqual((b.qty_total, b.multi_qty, b.gift_box), (4, "crmc2471 x3", True))
        self.assertEqual(warns, [])

    def test_starred_item_at_page_end(self):
        # Kalem satırı sayfanın son satırı, kişiselleştirme ve GIFT BOX devam sayfasında
        blocks, warns = parse([
            page(OID[0], item("crmc1", fields={"NAME": "A"}) + ["crmc2471 - (QTY: *4*) - New Orleans"]),
            page(OID[0], ["1. NAME: Emily", "2. YEAR: 2026", "3. GIFT BOX: Yes, add gift box."], label=False),
        ])
        self.assertEqual(len(blocks), 1)
        it = blocks[0].items[1]
        self.assertEqual((it.sku, it.qty, it.fields["NAME"], it.gift_box), ("crmc2471", 4, "Emily", True))
        self.assertEqual(warns, [])

    def test_item_line_split_across_pages(self):
        # "(QTY:" sayfa sonunda kesilmiş, kalanı devam sayfasında başlıktan sonra
        blocks, warns = parse([
            page(OID[0], item("crmc1") + ["crmc2471 - (QTY:"]),
            page(OID[0], ["*4*) - New Orleans", "1. NAME: Emily", "2. GIFT BOX: No, thank you!"], label=False),
        ])
        self.assertEqual([(i.sku, i.qty, i.title) for i in blocks[0].items],
                         [("crmc1", 1, "Personalized Ornament"), ("crmc2471", 4, "New Orleans")])
        self.assertEqual(blocks[0].items[1].fields["NAME"], "Emily")
        self.assertEqual(warns, [])

    def test_item_line_split_within_page(self):
        blocks, _ = parse([page(OID[0], ["crmc2471 - (QTY: *4", "*) - New Orleans", "1. NAME: Emily"])])
        self.assertEqual([(i.sku, i.qty, i.title) for i in blocks[0].items], [("crmc2471", 4, "New Orleans")])

    def test_unreadable_qty_line_warns(self):
        blocks, warns = parse([page(OID[0], item("crmc1") + ["crmc9 - (QTY: four) - Odd"])])
        self.assertEqual(blocks[0].skus, ["crmc1"])
        self.assertEqual([w["tür"] for w in warns], ["Okunamayan SKU satırı"])
        self.assertIn("crmc9", warns[0]["detay"])

    def test_other_prefix_skus(self):
        blocks, _ = parse([page(OID[0], item("PO-1234") + item("GX55"))])
        self.assertEqual(blocks[0].skus, ["PO-1234", "GX55"])

    def test_ambiguous_first_page(self):
        blocks, warns = parse([page(OID[0], item("crmc1"), label=False), page(OID[1], item("crmc2"))])
        self.assertEqual(len(blocks), 2)
        self.assertTrue(blocks[0].ambiguous)
        self.assertEqual([w["tür"] for w in warns], ["Belirsiz sayfa"])

    def test_ambiguous_different_order_id(self):
        blocks, warns = parse([page(OID[0], item("crmc1")), page(OID[1], item("crmc2"), label=False)])
        self.assertEqual([b.pages for b in blocks], [[0], [1]])
        self.assertTrue(blocks[1].ambiguous)
        self.assertIn("Belirsiz sayfa", [w["tür"] for w in warns])

    def test_unreadable_and_multiple_order_ids(self):
        _, warns = parse([page(None, item("crmc1")),
                          page(OID[1], item("crmc2") + [f"Ref: {OID[2]}"])])
        kinds = [w["tür"] for w in warns]
        self.assertIn("Okunamayan order ID", kinds)
        self.assertIn("Birden fazla order ID", kinds)


class HelperTests(unittest.TestCase):
    def test_natural_sort_and_prefix(self):
        self.assertLess(cp.natural_key("crmc2"), cp.natural_key("CRMC10"))
        self.assertTrue(cp.is_listed_sku("CRM1001", PREFIXES))
        self.assertTrue(cp.is_listed_sku("acry2001", PREFIXES))
        self.assertFalse(cp.is_listed_sku("RO-12", PREFIXES))

    def test_package_id_and_date(self):
        name = "26---11.11---03.05---batch7 (1).zip"
        self.assertEqual(cp.package_id_from_name(name), "26---11.11---03.05---batch7")
        self.assertEqual(cp.zip_datetime(name).strftime("%Y-%m-%d %H:%M"), "2026-11-11 03:05")


def make_inbox(zips: dict[str, bytes], age: float = 120) -> tempfile.TemporaryDirectory:
    d = tempfile.TemporaryDirectory()
    t = time.time() - age
    for name, data in zips.items():
        p = Path(d.name) / name
        p.write_bytes(data)
        os.utime(p, (t, t))
    return d


class ScanTests(unittest.TestCase):
    def test_unreachable(self):
        res = cp.scan_inbox("/nonexistent/CRMC_Inbox", PREFIXES)
        self.assertFalse(res.reachable)

    def test_sort_other_section_and_mixed(self):
        z = zip_bytes([
            page(OID[0], item("crmc10")),
            page(OID[1], item("PO-77")),                        # sadece diğer SKU
            page(OID[2], item("crm5") + item("RO-1")),          # crm + diğer karışık
            page(OID[3], item("acry2001")),
            page(OID[4], item("crmc2")),
        ])
        with make_inbox({"26---11.11---03.05---a.zip": z}) as d:
            res = cp.scan_inbox(d, PREFIXES)
        order = [(b.first_sku, b.is_other) for b in cp.sort_blocks(res.blocks)]
        self.assertEqual(order, [("acry2001", False), ("crmc2", False), ("crmc10", False),
                                 ("crm5", True), ("PO-77", True)])

    def test_skip_rules_and_retry(self):
        good = zip_bytes([page(OID[0], item("crmc1"))])
        with make_inbox({
            "a.zip": good,
            "a (1).zip": good,                                  # Chrome kopyası
            "b.zip.crdownload": good,
            "c.zip": b"not a zip",
            "d.zip": zip_bytes([page(OID[1], item("GX1"))]),    # listede SKU yok
        }) as d:
            fresh = Path(d) / "e.zip"
            fresh.write_bytes(zip_bytes([page(OID[2], item("crmc3"))]))
            before = {p.name: p.stat().st_mtime for p in Path(d).iterdir()}
            res = cp.scan_inbox(d, PREFIXES)
            after = {p.name: p.stat().st_mtime for p in Path(d).iterdir()}
        self.assertEqual(before, after)                         # inbox'a dokunulmadı
        self.assertEqual([p.package_id for p in res.packages], ["a"])
        self.assertEqual({r["zip"] for r in res.retry}, {"c.zip", "e.zip"})
        self.assertEqual({s["zip"] for s in res.skipped}, {"a (1).zip", "d.zip"})

    def test_duplicate_order_across_zips(self):
        with make_inbox({"a.zip": zip_bytes([page(OID[0], item("crmc1"))]),
                         "b.zip": zip_bytes([page(OID[0], item("crmc1")), page(OID[1], item("crmc2"))])}) as d:
            res = cp.scan_inbox(d, PREFIXES)
        self.assertEqual([(b.order_id, b.package_id) for b in res.blocks], [(OID[0], "a"), (OID[1], "b")])
        self.assertEqual([w["tür"] for w in res.warnings], ["Kopya order ID"])

    def test_slips_not_kept_in_memory(self):
        with make_inbox({"a.zip": zip_bytes([page(OID[0], item("crmc1"))])}) as d:
            res = cp.scan_inbox(d, PREFIXES)
            for hit in cp._ZIP_CACHE.values():                  # önbellekte PDF baytı yok
                self.assertFalse(any(isinstance(x, bytes) for x in hit))
            pkg = res.packages[0]
            self.assertTrue(pkg.slips.startswith(b"%PDF"))      # gerektiğinde diskten okunur
            # Arşive taşındıysa oradan okunur
            (Path(d) / cp.ARCHIVE_DIR).mkdir()
            (Path(d) / "a.zip").rename(Path(d) / cp.ARCHIVE_DIR / "a.zip")
            self.assertTrue(pkg.slips.startswith(b"%PDF"))

    def test_reprint_scans_only_recent_archive(self):
        now = time.time()
        new_name = time.strftime("%y---%m.%d---%H.%M---new.zip", time.localtime(now - 3 * 86400))
        old_name = time.strftime("%y---%m.%d---%H.%M---old.zip", time.localtime(now - 40 * 86400))
        with make_inbox({}) as d:
            arch = Path(d) / cp.ARCHIVE_DIR
            arch.mkdir()
            (arch / new_name).write_bytes(zip_bytes([page(OID[0], item("crmc1"))]))
            (arch / old_name).write_bytes(zip_bytes([page(OID[1], item("crmc2"))]))
            for f in arch.iterdir():                            # "henüz yazılıyor" sayılmasın
                os.utime(f, (now - 120, now - 120))
            self.assertEqual(cp.scan_inbox(d, PREFIXES, now=now).packages, [])
            res = cp.scan_inbox(d, PREFIXES, now=now, include_archive=True)
        self.assertEqual([b.order_id for b in res.blocks], [OID[0]])

    def test_build_pdfs_reads_only_used_packages(self):
        class Lazy(dict):
            read = []
            def __getitem__(self, k):
                Lazy.read.append(k)
                return super().__getitem__(k)
        blocks, _ = parse([page(OID[0], item("crmc1"))])
        slips = Lazy(pkg=slips_pdf([page(OID[0], item("crmc1"))]), other=b"not read")
        files = cp.build_pdfs(blocks, slips, "R1")
        self.assertTrue(files)
        self.assertEqual(Lazy.read, ["pkg"])

    def test_parse_cache_survives_restart(self):
        with make_inbox({"a.zip": zip_bytes([page(OID[0], item("crmc1"))])}) as d:
            first = cp.scan_inbox(d, PREFIXES)
            self.assertTrue(cp.PARSE_CACHE_FILE.exists())
            # Yeniden başlatma: hafıza boş, disk dosyası okunur, ZIP tekrar ayrıştırılmaz
            cp._ZIP_CACHE.clear()
            cp._disk_cache_loaded = False
            real, cp.parse_slips = cp.parse_slips, None
            try:
                second = cp.scan_inbox(d, PREFIXES)
            finally:
                cp.parse_slips = real
        self.assertEqual([b.key for b in second.blocks], [b.key for b in first.blocks])

    def test_stale_inbox(self):
        with make_inbox({"a.zip": zip_bytes([page(OID[0], item("crmc1"))])}, age=45 * 60) as d:
            res = cp.scan_inbox(d, PREFIXES)
        self.assertIn("İndirme duruyor olabilir", [w["tür"] for w in res.warnings])

    def test_queue_warnings(self):
        blocks, _ = parse([page(OID[0], item("crmc1", fields={"NAME": "A"})),
                           page(OID[1], item("crmc2")),
                           page(OID[2], item("crmc3", fields={"NAME": "C"}))])
        queue = [{"order_id": OID[2], "sku": "crmc3"},
                 {"order_id": OID[4], "sku": "CRMC9"},
                 {"order_id": OID[5], "sku": "GX1"}]          # listede olmayan SKU uyarı vermez
        warns = cp.queue_warnings(blocks, blocks, queue, PREFIXES)
        self.assertEqual(sorted((w["tür"], w["order_id"]) for w in warns),
                         [("Kuyrukta var, ZIP yok", OID[4]), ("ZIP'te var, kuyrukta yok", OID[0])])


class PrintedTests(unittest.TestCase):
    def test_mark_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "printed.json"
            self.assertEqual(cp.load_printed(p), {})
            cp.mark_printed(["x|pkg"], "run1", p)
            self.assertEqual(cp.load_printed(p)["x|pkg"]["run_id"], "run1")


class BuildPdfTests(unittest.TestCase):
    def _blocks(self, n_normal, n_other=0):
        pages = [page(f"222-{i:07d}-0000000", item(f"crmc{i}")) for i in range(n_normal)]
        pages += [page(f"333-{i:07d}-0000000", item(f"GX{i}")) for i in range(n_other)]
        blocks, _ = cp.parse_slips(slips_pdf(pages), "pkg", "pkg.zip")
        for b in blocks:
            b.is_other = not all(cp.is_listed_sku(s, PREFIXES) for s in b.skus)
        return blocks, {"pkg": slips_pdf(pages)}

    def _texts(self, data):
        return [pg.extract_text() or "" for pg in PdfReader(io.BytesIO(data)).pages]

    def test_stamps_without_summary_or_divider(self):
        pages = [page(OID[0], item("crmc5")),
                 page(OID[1], item("GX1")),
                 page(OID[2], item("crmc1") + item("crmc2")),
                 page(OID[2], item("crmc3"), label=False)]
        slips = slips_pdf(pages)
        blocks, _ = cp.parse_slips(slips, "pkg", "pkg.zip")
        for b in blocks:
            b.is_other = not all(cp.is_listed_sku(s, PREFIXES) for s in b.skus)
        files = cp.build_pdfs(blocks, {"pkg": slips}, "R1", {"Belirsiz sayfa": 1})
        self.assertEqual([f[0] for f in files], ["CRMC_R1_001.pdf"])
        t = self._texts(files[0][1])
        self.assertEqual(len(t), 2 + 1 + 1)                   # crmc1(2) + crmc5 + GX1; özet/ayraç yok
        self.assertIn("R1 · #001 · 1/2", t[0])
        self.assertIn(OID[2], t[0])
        self.assertIn("R1 · #001 · 2/2", t[1])
        self.assertIn("R1 · #002 · 1/1", t[2])
        self.assertIn("R1 · #003 · 1/1 · DİĞER", t[3])
        self.assertIn(OID[1], t[3])
        self.assertFalse(any("DİĞER SKU'LAR" in x or "Toplam blok" in x for x in t))
        self.assertEqual(PdfReader(io.BytesIO(files[0][1])).pages[0].mediabox.width, 792)

    def test_split_every_100_blocks(self):
        blocks, slips = self._blocks(150, 60)
        files = cp.build_pdfs(blocks, slips, "R2")
        self.assertEqual([f[0] for f in files], ["CRMC_R2_001.pdf", "CRMC_R2_002.pdf", "CRMC_R2_003.pdf"])
        texts = [self._texts(d) for _, d in files]
        stamped = [sum(1 for x in t if "R2 · #" in x) for t in texts]
        self.assertEqual(stamped, [100, 100, 10])
        self.assertEqual([len(t) for t in texts], [100, 100, 10])   # sadece slip sayfaları
        t2 = self._texts(files[1][1])
        self.assertIn("#101 · 1/1", t2[0])
        self.assertIn("#151 · 1/1 · DİĞER", t2[50])
        self.assertIn("#210 · 1/1 · DİĞER", self._texts(files[2][1])[-1])


def make_templates(spec: dict[str, list[str]]) -> tempfile.TemporaryDirectory:
    """{"round_ceramic": ["CRMC1_template.ai", ...], ...} şeklinde geçici template kökü."""
    d = tempfile.TemporaryDirectory()
    for folder, files in spec.items():
        (Path(d.name) / folder).mkdir()
        for f in files:
            (Path(d.name) / folder / f).write_bytes(b"")
    return d


TEMPLATES = {
    "round_ceramic": ["CRMC1_template.ai", "CRMC1714 _template.ai", "crmc20.ai", "CRMC77_template.ai"],
    "heart_ceramic": ["CRM1228_template.ai", "CRMC1222_template.ai", "CRMC77_template.ai"],
    "snowglobe": ["ACRY1414_template.ai"],
}


def shaped_blocks(pages, manual=None, prefixes=PREFIXES):
    slips = slips_pdf(pages)
    blocks, _ = cp.parse_slips(slips, "pkg", "pkg.zip")
    for b in blocks:
        b.is_other = not all(cp.is_listed_sku(s, prefixes) for s in b.skus)
    with make_templates(TEMPLATES) as d:
        index = cp.build_template_index(d)
    shapes = cp.assign_shapes(blocks, prefixes, index, manual or {})
    return blocks, shapes, slips


class ShapeTests(unittest.TestCase):
    def test_template_index_names(self):
        with make_templates(TEMPLATES) as d:
            idx = cp.build_template_index(d)
        self.assertEqual(idx["crmc1714"], {"round_ceramic"})        # "CRMC1714 _template.ai"
        self.assertEqual(idx["crmc20"], {"round_ceramic"})          # uzantısız eşleşme
        self.assertEqual(idx["crmc77"], {"round_ceramic", "heart_ceramic"})
        self.assertIsNone(cp.build_template_index("/nonexistent/templates"))

    def test_resolve_sources(self):
        with make_templates(TEMPLATES) as d:
            idx = cp.build_template_index(d)
        r = lambda sku, title="Ornament", manual=None: cp.resolve_sku_shape(sku, title, idx, manual or {})
        self.assertEqual((r("CRMC1").shape, r("CRMC1").source), ("ROUND", "klasör"))
        self.assertEqual((r("crm1228").shape, r("crm1228").source), ("HEART", "klasör"))
        self.assertEqual((r("crmc77").shape, r("crmc77").source), ("UNKNOWN", "çakışma"))
        self.assertEqual((r("crmc9", "Big Heart Ornament").shape, r("crmc9", "Big Heart Ornament").source),
                         ("HEART", "başlık"))
        self.assertEqual(r("crmc9", "Round Heart").shape, "UNKNOWN")          # ikisi birden: tahmin yok
        self.assertEqual((r("acry1414").shape, r("acry1414").source), ("SNOWGLOBE", "klasör"))
        self.assertEqual((r("acry9", "HIGHLAND COW IN SNOWGLOBE").shape, r("acry9", "Cow Snow Globe").source),
                         ("SNOWGLOBE", "başlık"))
        self.assertEqual(r("acry9", "Ornament").detail, "template yok")
        self.assertEqual(r("crmc77", manual={"crmc77": "HEART"}).source, "elle")   # elle çakışmayı ezer
        self.assertEqual(r("CRMC1", manual={"crmc1": "HEART"}).shape, "HEART")     # elle klasörü ezer

    def test_block_classes(self):
        blocks, _, _ = shaped_blocks([
            page(OID[0], item("crmc1") + item("crmc20")),            # round + round
            page(OID[1], item("crm1228") + item("crmc1222")),        # heart + heart
            page(OID[2], item("crmc1") + item("crm1228")),           # round + heart
            page(OID[3], item("crmc1") + item("crmc999")),           # round + belirsiz
            page(OID[4], item("crmc77")),                            # çakışma
            page(OID[5], item("crmc1") + item("GX55")),              # yabancı SKU sınıfı etkilemez
        ])
        self.assertEqual([b.shape for b in blocks], ["ROUND", "HEART", "MIXED", "UNKNOWN", "UNKNOWN", "ROUND"])
        self.assertEqual(blocks[2].shape_skus, {"ROUND": ["crmc1"], "HEART": ["crm1228"]})
        self.assertTrue(blocks[5].is_other)
        only_foreign, _, _ = shaped_blocks([page(OID[0], item("PO-1"))])
        self.assertIsNone(only_foreign[0].shape)

    def test_sort_sections(self):
        blocks, _, _ = shaped_blocks([
            page(OID[0], item("PO-1")),                              # sadece yabancı
            page(OID[1], item("crmc999")),                           # UNKNOWN
            page(OID[2], item("crmc1") + item("crm1228")),           # MIXED
            page(OID[3], item("crmc1222")),                          # HEART
            page(OID[4], item("crmc20")),                            # ROUND
            page(OID[5], item("crmc1")),                             # ROUND
            page("111-0000007-0000007", item("crm1228")),            # HEART
            page("111-0000008-0000008", item("crmc1") + item("RO-2")),  # ROUND + yabancı → DİĞER
        ])
        order = [(b.shape, b.first_sku, b.is_other) for b in cp.sort_blocks(blocks)]
        self.assertEqual(order, [
            ("ROUND", "crmc1", False), ("ROUND", "crmc20", False),
            ("HEART", "crm1228", False), ("HEART", "crmc1222", False),
            ("MIXED", "crmc1", False), ("UNKNOWN", "crmc999", False),
            ("ROUND", "crmc1", True), (None, "PO-1", True),
        ])

    def test_stamp_text(self):
        blocks, _, _ = shaped_blocks([
            page(OID[0], item("crmc1")), page(OID[1], item("crm1228")),
            page(OID[2], item("crmc1") + item("crmc20") + item("crm1228")),
            page(OID[3], item("crmc999")), page(OID[4], item("crmc1") + item("GX1")), page(OID[5], item("GX2")),
        ])
        texts = [cp.stamp_text("R1", 7, 1, b) for b in blocks]
        self.assertEqual(texts, [
            "R1 · #007 · 1/1 · R",
            "R1 · #007 · 1/1 · H",
            "R1 · #007 · 1/1 · MIX R: crmc1, crmc20 | H: crm1228",
            "R1 · #007 · 1/1 · ?",
            "R1 · #007 · 1/1 · R · DİĞER",
            "R1 · #007 · 1/1 · DİĞER",
        ])

    def test_stamp_and_summary_multi_qty(self):
        blocks, _, _ = shaped_blocks([page(OID[0], item("crmc1", 3) + item("crmc20")),
                                      page(OID[1], item("crmc1"))])
        self.assertEqual(cp.stamp_text("R1", 1, 1, blocks[0]), "R1 · #001 · 1/1 · R · ADET crmc1 x3")
        self.assertEqual(cp.stamp_text("R1", 2, 1, blocks[1]), "R1 · #002 · 1/1 · R")
        rows = {r["sku"]: r for r in cp.summary_rows(blocks)}
        self.assertEqual((rows["crmc1"]["blok"], rows["crmc1"]["adet"]), (2, 4))

    def test_partial_pdf_and_printed(self):
        blocks, _, slips = shaped_blocks([
            page(OID[0], item("crmc1")),                    # ROUND
            page(OID[1], item("crm1228")),                  # HEART
            page(OID[2], item("crmc1") + item("crm1228")),  # MIXED
            page(OID[3], item("crmc999")),                  # UNKNOWN
            page(OID[4], item("GX9")),                      # sadece yabancı
            page(OID[5], item("crmc1222") + item("GX1")),   # HEART + yabancı
        ])
        sel = cp.select_blocks(blocks, "ROUND")
        self.assertEqual(sorted(b.order_id for b in sel), sorted([OID[0], OID[2], OID[3], OID[4]]))
        self.assertEqual(len(cp.select_blocks(blocks, "all")), 6)
        heart = cp.select_blocks(blocks, "HEART")
        self.assertEqual(sorted(b.order_id for b in heart), sorted([OID[1], OID[2], OID[3], OID[4], OID[5]]))

        files = cp.build_pdfs(sel, {"pkg": slips}, "R9", scope_label="Sadece ROUND")
        texts = [pg.extract_text() or "" for pg in PdfReader(io.BytesIO(files[0][1])).pages]
        stamps = [t for t in texts if "R9 · #" in t]
        self.assertEqual(len(stamps), len(texts))                    # özet sayfası yok
        self.assertEqual(len(stamps), 4)
        self.assertIn("#001 · 1/1 · R", stamps[0])
        self.assertIn("#002 · 1/1 · MIX R: crmc1 | H: crm1228", stamps[1])
        self.assertIn("#003 · 1/1 · ?", stamps[2])
        self.assertIn("#004 · 1/1 · DİĞER", stamps[3])
        self.assertFalse(any(OID[1] in t for t in texts))           # HEART bloğu PDF'te yok

        with tempfile.TemporaryDirectory() as d:
            pf = Path(d) / "printed.json"
            cp.mark_printed([b.key for b in sel], "R9", pf)
            printed = cp.load_printed(pf)
        left = [b.order_id for b in blocks if b.key not in printed]
        self.assertEqual(sorted(left), sorted([OID[1], OID[5]]))   # HEART'lar basılmamış kaldı

    def test_snowglobe_class(self):
        blocks, _, slips = shaped_blocks([
            page(OID[0], item("acry1414")),                          # SNOWGLOBE
            page(OID[1], item("crmc1") + item("acry1414")),          # round + snowglobe → MIXED
            page(OID[2], item("crm1228")),                           # HEART
            page(OID[3], item("crmc999")),                           # UNKNOWN
            page(OID[4], item("crmc1")),                             # ROUND
        ])
        self.assertEqual([b.shape for b in blocks], ["SNOWGLOBE", "MIXED", "HEART", "UNKNOWN", "ROUND"])
        self.assertEqual([b.shape for b in cp.sort_blocks(blocks)], ["ROUND", "HEART", "MIXED", "SNOWGLOBE", "UNKNOWN"])
        self.assertEqual(cp.stamp_text("R1", 1, 1, blocks[0]), "R1 · #001 · 1/1 · SG")
        self.assertEqual(cp.stamp_text("R1", 2, 1, blocks[1]), "R1 · #002 · 1/1 · MIX R: crmc1 | SG: acry1414")
        for scope in ("ROUND", "HEART"):                             # her kapsamda girer
            self.assertIn(OID[0], [b.order_id for b in cp.select_blocks(blocks, scope)])
        files = cp.build_pdfs(blocks, {"pkg": slips}, "R1")
        fourth = (PdfReader(io.BytesIO(files[0][1])).pages[3].extract_text() or "")
        self.assertIn("R1 · #004 · 1/1 · SG", fourth)

    def test_manual_shapes_file(self):
        with tempfile.TemporaryDirectory() as d:
            pf = Path(d) / "shapes.json"
            self.assertEqual(cp.load_manual_shapes(pf), {})
            cp.save_manual_shapes({"ACRY1414": "ROUND", "acry9": "SNOWGLOBE", "x": "BAD"}, pf)
            self.assertEqual(cp.load_manual_shapes(pf), {"acry1414": "ROUND", "acry9": "SNOWGLOBE"})


# ── Damga konumu ve markalama ─────────────────────────────────────────────────

LABEL_BOX = (411, 62, 751, 562)      # fixture label'ı (x0, top, x1, bottom), pdfplumber koordinatı
RULE_TOP = 570                       # label altındaki tam genişlik çizgi
SEPARATORS = (150, 300)              # soldaki ürün ayırıcı çizgileri (top)


def _logo_png(path):
    from PIL import Image
    Image.new("RGBA", (2000, 789), (160, 20, 30, 255)).save(path)
    return str(path)


def _branded_slips(fill_left_to_bottom=False, rule=True, label=True):
    """Gerçek slips düzenine benzer tek sayfa: sol metin + ayırıcılar, sağda label, altta ince çizgi."""
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from tests.crmc_fixtures import PAGE, _LABEL
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=PAGE)
    H = PAGE[1]
    lines = ["Test Customer", f"Order ID: {OID[0]}", ""] + item("crmc5")
    if fill_left_to_bottom:
        lines += [f"filler line {i}" for i in range(34)]
    y = 570
    c.setFont("Helvetica", 10)
    for ln in lines:
        if ln:
            c.drawString(30, y, ln)
        y -= 14 if ln else 10
    c.setLineWidth(0.6)
    for top in SEPARATORS:
        c.line(8, H - top, 353, H - top)
    if label:
        c.drawImage(ImageReader(io.BytesIO(_LABEL.getvalue())), 411, 50, width=340, height=500)
    if rule:
        c.line(5, H - RULE_TOP, 787, H - RULE_TOP)
    c.showPage()
    c.save()
    return buf.getvalue()


class StampBrandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.on = dict(cp.BRANDING_DEFAULTS, CRMC_BRANDING=True,
                       CRMC_LOGO_PATH=_logo_png(Path(self.tmp.name) / "logo.png"))
        self.off = dict(cp.BRANDING_DEFAULTS)

    def tearDown(self):
        self.tmp.cleanup()

    def _build(self, slips, brand, warns=None):
        blocks, _ = cp.parse_slips(slips, "pkg", "pkg.zip")
        files = cp.build_pdfs(blocks, {"pkg": slips}, "R1", branding=brand, warnings_out=warns)
        return files[0][1]

    def _page(self, data, i=0):
        import pdfplumber
        pdf = pdfplumber.open(io.BytesIO(data))
        self.addCleanup(pdf.close)
        return pdf.pages[i]

    def _stamp_words(self, pg):
        return [w for w in pg.extract_words() if w["text"] == "R1"]

    def _pixel(self, data, x, top, i=0):
        import pypdfium2 as pdfium
        img = pdfium.PdfDocument(data)[i].render(scale=2).to_pil().convert("L")
        return img.getpixel((int(x * 2), int(top * 2)))

    def test_stamp_below_label_right_aligned(self):
        pg = self._page(self._build(_branded_slips(), self.off))
        words = pg.extract_words()
        (r1,) = self._stamp_words(pg)
        line = [w for w in words if abs(w["bottom"] - r1["bottom"]) < 1]
        self.assertAlmostEqual(max(w["x1"] for w in line), LABEL_BOX[2], delta=1.5)
        self.assertGreater(r1["top"], LABEL_BOX[3])                  # label'ın altında
        self.assertLess(r1["bottom"], 612 - cp.STAMP_MIN_Y)          # sayfadan taşmıyor
        self.assertAlmostEqual(r1["bottom"] - r1["top"], 13, delta=2)  # 13 pt

    def test_stamp_position_math(self):
        g = cp.PageGeom(792, 612, label=LABEL_BOX)
        self.assertEqual(cp.stamp_position(g), (751, 612 - (562 + 17)))
        g = cp.PageGeom(792, 612, label=(411, 10, 751, 600))         # çok aşağı inen label
        self.assertEqual(cp.stamp_position(g)[1], cp.STAMP_MIN_Y)
        self.assertEqual(cp.stamp_position(cp.PageGeom(792, 612)), (752, 12))
        self.assertEqual(cp.stamp_position(None), (752, 12))

    def test_stamp_on_labelless_page_bottom_right(self):
        pages = [page(OID[2], item("crmc1") + item("crmc2")), page(OID[2], item("crmc3"), label=False)]
        slips = slips_pdf(pages)
        blocks, _ = cp.parse_slips(slips, "pkg", "pkg.zip")
        data = cp.build_pdfs(blocks, {"pkg": slips}, "R1", branding=self.off)[0][1]
        pg = self._page(data, 1)
        (r1,) = self._stamp_words(pg)
        line = [w for w in pg.extract_words() if abs(w["bottom"] - r1["bottom"]) < 1]
        self.assertAlmostEqual(max(w["x1"] for w in line), 752, delta=1.5)
        self.assertGreater(r1["bottom"], 612 - 12 - 2)
        self.assertIn("2/2", pg.extract_text())

    def test_no_stamp_bottom_left(self):
        for brand in (self.on, self.off):
            pg = self._page(self._build(_branded_slips(), brand))
            self.assertTrue(all(w["x0"] > 400 for w in self._stamp_words(pg)))

    def test_branding_drawn_when_fits(self):
        warns = []
        data = self._build(_branded_slips(), self.on, warns)
        pg = self._page(data)
        text = pg.extract_text()
        self.assertIn("Made with love, just for you.", text)
        self.assertIn("Wishing you a joyful holiday season!", text)
        self.assertIn("www.ornamentvillage.com", text)
        logos = [im for im in pg.images if im["x0"] < 20]
        self.assertEqual(len(logos), 1)
        self.assertAlmostEqual(logos[0]["bottom"] - logos[0]["top"], 44, delta=0.5)
        self.assertAlmostEqual(logos[0]["x1"] - logos[0]["x0"], 44 * 2000 / 789, delta=0.5)
        self.assertEqual(warns, [])

    def test_branding_skipped_on_collision(self):
        warns = []
        data = self._build(_branded_slips(fill_left_to_bottom=True), self.on, warns)
        pg = self._page(data)
        self.assertNotIn("Made with love", pg.extract_text())
        self.assertEqual([im for im in pg.images if im["x0"] < 20], [])
        self.assertEqual([w["tür"] for w in warns], ["alt marka sığmadı"])
        self.assertTrue(self._stamp_words(pg))                        # damga yine basılır

    def test_brand_fits_threshold(self):
        limit = 612 - cp.LOGO_H - cp.COLLIDE_MARGIN
        self.assertTrue(cp.brand_fits(cp.PageGeom(792, 612, left_bottom=limit)))
        self.assertFalse(cp.brand_fits(cp.PageGeom(792, 612, left_bottom=limit + 0.1)))

    def test_rule_covered_label_and_separators_intact(self):
        slips = _branded_slips()
        import pdfplumber
        with pdfplumber.open(io.BytesIO(slips)) as pdf:
            g = cp.page_geometry(pdf.pages[0])
        self.assertIsNotNone(g.rule)
        self.assertGreaterEqual(g.rule[1], LABEL_BOX[3])              # bant label'ın altında
        self.assertTrue(all(not (g.rule[1] <= t <= g.rule[3]) for t in SEPARATORS))
        for brand in (self.on, self.off):
            data = self._build(slips, brand)
            self.assertGreater(self._pixel(slips, 600, RULE_TOP, 0), 0)    # sanity: orijinal çizgi var
            self.assertLess(self._pixel(slips, 600, RULE_TOP, 0), 200)
            self.assertEqual(self._pixel(data, 600, RULE_TOP), 255)         # çizgi kapandı
            self.assertEqual(self._pixel(data, 380, RULE_TOP), 255)         # alt yazının sağı
            for top in SEPARATORS:                                          # ayırıcılar duruyor
                self.assertLess(self._pixel(data, 200, top), 200)
            self.assertLess(self._pixel(data, 600, 300), 245)               # label görseli (gri) duruyor
            pg = self._page(data)
            self.assertEqual(len([im for im in pg.images if im["x0"] >= 400]), 1)

    def test_rule_above_label_bottom_not_covered(self):
        g = None
        import pdfplumber
        with pdfplumber.open(io.BytesIO(_branded_slips(label=False))) as pdf:
            g = cp.page_geometry(pdf.pages[0])
        self.assertIsNone(g.label)
        self.assertIsNone(g.rule)                                     # label yoksa çizgiye dokunulmaz

    def test_branding_off_only_stamp(self):
        slips = _branded_slips()
        data = self._build(slips, self.off)
        orig = PdfReader(io.BytesIO(slips)).pages[0].extract_text()
        out = PdfReader(io.BytesIO(data)).pages[0].extract_text()
        self.assertIn(orig.strip().splitlines()[0], out)
        self.assertNotIn("Made with love", out)
        self.assertNotIn("ornamentvillage", out)
        pg = self._page(data)
        self.assertEqual(len(pg.images), 1)                           # sadece label, logo yok
        added = set(out.split()) - set(orig.split())
        self.assertTrue(added <= set(cp.stamp_text("R1", 1, 1, cp.parse_slips(slips, "pkg", "pkg.zip")[0][0]).split()))

    def test_empty_footer_line_skipped_and_long_line_warned(self):
        brand = dict(self.on, CRMC_FOOTER_LINE2="", CRMC_FOOTER_LINE1="X" * 80)
        warns = []
        pg = self._page(self._build(_branded_slips(), brand, warns))
        self.assertNotIn("Wishing you", pg.extract_text())
        self.assertIn("www.ornamentvillage.com", pg.extract_text())
        self.assertEqual([w["tür"] for w in warns], ["alt yazı taştı"])

    def test_logo_embedded_once(self):
        blocks, slips = BuildPdfTests._blocks(None, 3)
        data = cp.build_pdfs(blocks, slips, "R1", branding=self.on)[0][1]
        r = PdfReader(io.BytesIO(data))
        logo_h = round(cp.LOGO_H / 72 * cp.LOGO_DPI)
        seen = set()

        def walk(res):
            for x in ((res or {}).get("/XObject") or {}).values():
                obj = x.get_object()
                if obj.get("/Subtype") == "/Image" and obj.get("/Height") == logo_h:
                    seen.add(x.idnum)
                walk(obj.get("/Resources"))
        for pg in r.pages[1:]:
            walk(pg.get("/Resources"))
        self.assertEqual(len(seen), 1)                               # 3 sayfa, tek logo nesnesi

    @unittest.skipUnless(cp.DEFAULT_FOOTER_FONT.exists(), "data/brand fontu yok (gitignore'lu)")
    def test_footer_font_url_underlined(self):
        pg = self._page(self._build(_branded_slips(), self.on))
        fonts = {ch["fontname"].split("+")[-1] for ch in pg.chars if ch["text"] == "M" and ch["x0"] < 400}
        self.assertTrue(any("Corsiva" in f for f in fonts), fonts)
        url = [w for w in pg.extract_words() if w["text"] == "www.ornamentvillage.com"]
        self.assertEqual(len(url), 1)
        self.assertAlmostEqual(url[0]["bottom"] - url[0]["top"], 11, delta=1.5)
        under = [ln for ln in pg.lines if ln["x0"] < 400 and abs(ln["top"] - (612 - 11 + cp.URL_UNDERLINE_GAP)) < 1]
        self.assertEqual(len(under), 1)
        self.assertAlmostEqual(under[0]["x1"], url[0]["x1"], delta=1.5)

    def test_missing_footer_font_falls_back(self):
        warns = []
        pg = self._page(self._build(_branded_slips(), dict(self.on, CRMC_FOOTER_FONT="/yok/font.ttf"), warns))
        self.assertIn("Made with love, just for you.", pg.extract_text())
        self.assertIn("yazı fontu bulunamadı", [w["tür"] for w in warns])

    def test_qr_drawn_readable_and_raises_fit_limit(self):
        import cv2
        import numpy as np
        import pypdfium2 as pdfium
        brand = dict(self.on, CRMC_QR_URL="https://www.ornamentvillage.com")
        warns = []
        data = self._build(_branded_slips(), brand, warns)
        self.assertEqual(warns, [])
        img = np.array(pdfium.PdfDocument(data)[0].render(scale=300 / 72).to_pil().convert("L"))
        crop = img[int(img.shape[0] * 0.8):, :int(img.shape[1] * 0.55)]
        self.assertEqual(cv2.QRCodeDetector().detectAndDecode(crop)[0], "https://www.ornamentvillage.com")
        self.assertGreater(cp.brand_height(brand), cp.LOGO_H)
        limit = 612 - cp.brand_height(brand) - cp.COLLIDE_MARGIN
        self.assertTrue(cp.brand_fits(cp.PageGeom(792, 612, left_bottom=limit), brand))
        self.assertFalse(cp.brand_fits(cp.PageGeom(792, 612, left_bottom=limit + 0.1), brand))

    def test_missing_logo_warns(self):
        warns = []
        self._build(_branded_slips(), dict(self.on, CRMC_LOGO_PATH="/yok/logo.png"), warns)
        self.assertIn("logo bulunamadı", [w["tür"] for w in warns])

    def test_branding_settings_roundtrip_default_off(self):
        pf = Path(self.tmp.name) / "b.json"
        self.assertFalse(cp.load_branding(pf)["CRMC_BRANDING"])
        cp.save_branding(dict(cp.BRANDING_DEFAULTS, CRMC_BRANDING=True, CRMC_FOOTER_URL="example.com"), pf)
        cfg = cp.load_branding(pf)
        self.assertTrue(cfg["CRMC_BRANDING"])
        self.assertEqual(cfg["CRMC_FOOTER_URL"], "example.com")

    def test_preview_first_page(self):
        pages = [page(OID[2], item("crmc1") + item("crmc2")), page(OID[2], item("crmc3"), label=False)]
        slips = slips_pdf(pages)
        blocks, _ = cp.parse_slips(slips, "pkg", "pkg.zip")
        pdf, warns = cp.preview_page(blocks[0], slips, self.on)
        r = PdfReader(io.BytesIO(pdf))
        self.assertEqual(len(r.pages), 1)
        self.assertIn("1/2", r.pages[0].extract_text())
        self.assertIn("Made with love", r.pages[0].extract_text())


if __name__ == "__main__":
    unittest.main()
