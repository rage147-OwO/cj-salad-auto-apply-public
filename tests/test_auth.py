import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from salad.service import Service
from salad.store import Store

class Site:
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def check_auth(self):return True
    def snapshot(self):raise ValueError('상품 목록을 읽지 못했어요')

class AuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db');self.service=Service(self.store)
    def tearDown(self):self.tmp.cleanup()
    def test_auth_stays_logged_in_when_booking_check_fails(self):
        run=self.store.start_run('check')
        with patch('salad.browser.FreshMealBrowser',return_value=Site()):self.service._job(run,'check')
        status=self.service.state()['connection']
        self.assertTrue(status['authenticated'])
        self.assertFalse(status['connected'])
        self.assertEqual(self.store.runs()[0]['status'],'error')
    def test_auth_check_does_not_read_or_change_reservations(self):
        run=self.store.start_run('auth-check')
        with patch('salad.browser.FreshMealBrowser',return_value=Site()):self.service._job(run,'auth-check')
        self.assertTrue(self.service.state()['connection']['authenticated'])
        self.assertEqual(self.store.runs()[0]['status'],'ok')
        self.assertFalse(self.service.state()['connection']['connected'])
    def test_saved_auto_login_option_survives_restart(self):
        self.service.save_auth_preferences({'auto_login':False})
        self.assertFalse(Service(Store(self.store.path)).state()['auth_preferences']['auto_login'])
        with self.assertRaises(ValueError):self.service.save_auth_preferences({'auto_login':'true'})

    def test_expired_login_clears_authenticated_state(self):
        from salad.browser import LoginRequired
        class Expired(Site):
            def check_auth(self):raise LoginRequired('로그인이 필요해요')
        self.store.set_meta('connection',{'authenticated':True,'connected':True})
        run=self.store.start_run('auth-check')
        with patch('salad.browser.FreshMealBrowser',return_value=Expired()):self.service._job(run,'auth-check')
        self.assertFalse(self.service.state()['connection']['authenticated'])
        self.assertFalse(self.service.state()['connection']['connected'])

    def test_login_checks_do_not_push_last_reservation_result_out_of_dashboard(self):
        result={'days':[{'date':'2026-11-09','status':'existing'}]}
        run=self.store.start_run('check');self.store.finish_run(run,'ok','checked',result)
        for _ in range(31):
            run=self.store.start_run('auth-check');self.store.finish_run(run,'ok','logged in')
        self.assertEqual(self.service.state()['booking_result'],result)
