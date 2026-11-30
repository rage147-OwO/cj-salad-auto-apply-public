import tempfile
import unittest
from pathlib import Path
from salad.store import Store, Busy

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'state.sqlite3'
        self.store=Store(self.path)
    def tearDown(self): self.tmp.cleanup()
    def test_settings_survive_restart(self):
        cfg=self.store.settings(); self.assertFalse(cfg['enabled'])
        cfg['weekdays']=[1,3]; self.store.save_settings(cfg)
        self.assertEqual(Store(self.path).settings()['weekdays'],[1,3])
    def test_active_run_blocks_concurrent_database_clients(self):
        run=self.store.start_run('check')
        with self.assertRaises(Busy): Store(self.path).start_run('run')
        self.store.finish_run(run,'ok','checked')
        self.assertIsInstance(self.store.start_run('check'),int)
    def test_unknown_booking_survives_restart_until_reconciled(self):
        self.store.set_booking('2026-11-10','pending','')
        self.assertEqual(Store(self.path).booking('2026-11-10')['status'],'pending')
        self.store.set_booking('2026-11-10','confirmed','receipt-1')
        self.assertEqual(Store(self.path).booking('2026-11-10')['order_id'],'receipt-1')
    def test_scheduled_week_cannot_be_claimed_twice(self):
        run=self.store.start_run('run','2026-11-06')
        self.store.finish_run(run,'error','login expired')
        with self.assertRaises(Busy): self.store.start_run('run','2026-11-06')
