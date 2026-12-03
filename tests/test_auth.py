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

    def test_expired_session_uses_encrypted_credentials_and_finishes_week(self):
        from test_automatic_recovery import RecoveringSite, NOW, WEEK, DATES
        from salad.browser import LoginRequired
        class Expired(RecoveringSite):
            renewed=False
            logins=0
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def check_auth(self):
                if not self.renewed:raise LoginRequired('expired fixture session')
                return True
            def login(inner,auto_login,credentials):
                self.assertTrue(auto_login)
                self.assertEqual(credentials,{'username':'fixture','password':'fixture-password'})
                inner.renewed=True;inner.logins+=1
        self.store.save_credentials({'username':'fixture','password':'fixture-password'})
        site=Expired()
        run=self.store.start_run('run',WEEK)
        with patch('salad.service.now_kst',return_value=NOW), \
             patch('salad.browser.FreshMealBrowser',return_value=site):
            self.service._job(run,'run')
        self.assertEqual(site.logins,1)
        self.assertEqual(site.submissions,DATES)
        self.assertEqual(self.store.runs()[0]['status'],'ok')
        self.assertTrue(self.store.meta('connection')['authenticated'])

    def test_failed_reauthentication_blocks_repeated_login_attempts(self):
        from test_automatic_recovery import NOW,WEEK
        from salad.browser import LoginRequired
        class Blocked(Site):
            def check_auth(self):raise LoginRequired('expired session')
            def login(self,**kwargs):raise LoginRequired('보안 인증이 필요해요')
        self.store.save_credentials({'username':'fixture','password':'fixture-password'})
        run=self.store.start_run('run',WEEK)
        with patch('salad.service.now_kst',return_value=NOW), \
             patch('salad.browser.FreshMealBrowser',return_value=Blocked()):
            self.service._job(run,'run')
        self.assertEqual(self.store.meta('auth_retry_blocked')['week'],WEEK)
        self.assertEqual(self.store.runs()[0]['status'],'error')

    def test_auth_check_closes_browser_before_resuming_scheduled_work(self):
        class Closed(Site):
            closed=False
            def __exit__(self,*args):self.closed=True
        site=Closed();run=self.store.start_run('auth-check')
        def resume(now):self.assertTrue(site.closed)
        with patch('salad.browser.FreshMealBrowser',return_value=site), \
             patch.object(self.service,'run_due_schedule',side_effect=resume) as scheduled:
            self.service._job(run,'auth-check')
        scheduled.assert_called_once()
        self.assertEqual(self.store.runs()[0]['status'],'ok')
