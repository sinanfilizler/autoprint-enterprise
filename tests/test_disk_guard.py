"""Gönderim öncesi batch temizliği ve disk kontrolü.

python3 -m unittest tests.test_disk_guard
"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import core.jsx_trigger as jt


def _mkbatch(base: Path, name: str, age_days: float, size: int = 1000) -> Path:
    d = base / name
    d.mkdir()
    (d / "sheet_01_round_ceramic.ai").write_bytes(b"x" * size)
    t = time.time() - age_days * 86400
    os.utime(d, (t, t))
    return d


class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_removes_only_old_batch_folders(self):
        old = _mkbatch(self.base, "2026-011-05_0308028", 30, 500)
        old2 = _mkbatch(self.base, "2026-012-01_01701", 11, 700)
        new = _mkbatch(self.base, "2026-012-014_09039036", 2)
        edge = _mkbatch(self.base, "2026-012-06_0101", 9.9)
        other = _mkbatch(self.base, "_corrupted_archive", 60)
        loose = self.base / "ACRY7500.ai"
        loose.write_bytes(b"y")
        t = time.time() - 60 * 86400
        os.utime(loose, (t, t))

        removed, freed = jt.cleanup_old_batches(10, self.base)

        self.assertEqual(removed, 2)
        self.assertEqual(freed, 1200)
        self.assertFalse(old.exists())
        self.assertFalse(old2.exists())
        for p in (new, edge, other, loose):
            self.assertTrue(p.exists(), p)

    def test_missing_base_is_noop(self):
        self.assertEqual(jt.cleanup_old_batches(10, self.base / "yok"), (0, 0))


class DiskGuardTest(unittest.TestCase):
    def test_low_disk_blocks_send_without_running_illustrator(self):
        with tempfile.TemporaryDirectory() as tmp:
            jsx = Path(tmp) / "Render_Sheet.jsx"
            jsx.write_text("// test")
            with mock.patch.object(jt, "LOCK_FILE", Path(tmp) / ".lock"), \
                 mock.patch.object(jt, "JSX_SCRIPT_PATH", str(jsx)), \
                 mock.patch.object(jt, "cleanup_old_batches", return_value=(0, 0)), \
                 mock.patch.object(jt, "free_disk_gb", return_value=5.0), \
                 mock.patch.object(jt.JSXTrigger, "_run_osascript") as run:
                t = jt.JSXTrigger()
                t.jsx_path = jsx
                r = t.trigger_batch([{"order_item_id": "1", "sku": "CRMC1"}])
                self.assertFalse(r["success"])
                self.assertIn("Diskte yeterli yer yok", r["error"])
                run.assert_not_called()
                self.assertFalse((Path(tmp) / ".lock").exists())  # lock bırakıldı

    def test_enough_disk_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            jsx = Path(tmp) / "Render_Sheet.jsx"
            jsx.write_text("// test")
            with mock.patch.object(jt, "LOCK_FILE", Path(tmp) / ".lock"), \
                 mock.patch.object(jt, "RENDER_OPTIONS_FILE", Path(tmp) / "opts.json"), \
                 mock.patch.object(jt, "cleanup_old_batches", return_value=(3, 10**9)), \
                 mock.patch.object(jt, "free_disk_gb", return_value=50.0), \
                 mock.patch.object(jt.JSXTrigger, "_run_osascript",
                                   return_value=(True, 0, "", "")) as run:
                t = jt.JSXTrigger()
                t.jsx_path = jsx
                t.trigger_batch([{"order_item_id": "1", "sku": "CRMC1"}])
                run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
