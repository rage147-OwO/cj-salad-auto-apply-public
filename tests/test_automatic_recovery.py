"""Recovery policy uses synthetic CJ state and never contacts CJ."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from salad.booking import BookingRunner, status_result
from salad.schedule import KST
from salad.service import Service
from salad.store import Store, Busy
from test_booking import Site

NOW = datetime(2026,11,30,9,tzinfo=KST)
WEEK = '2026-11-30'
DATES = [f'2026-12-{d:02}' for d in range(7,12)]


class RecoveringSite(Site):
    def __init__(self):
        super().__init__()
        product=self.state['products'][0]
        self.state['products']=[dict(product,day=d,name=f'({i}) 중식 샐러드') for i,d in enumerate(DATES)]
        self.submissions=[]
        self.resumed=[]
        self.break_before_submit=False

    def cart(self,day):
        product=next(p for p in self.state['products'] if p['day']==day)
        return {k:product[k] for k in ('name','day','price','time')} | {'quantity':1}

    def reserve(self,product):
        self.state['cart']=[self.cart(product['day'])]
        self.booking_checkpoint('cart_pending',product['day'])
        if self.break_before_submit:
            self.break_before_submit=False
            raise TimeoutError('pre-submit failure')
        return self.finish_cart(product)

    def finish_cart(self,product):
        self.resumed.append(product['day'])
        self.booking_checkpoint('submitting',product['day'])
        self.submissions.append(product['day'])
        self.state['cart']=[]
        self.state['orders'].append({'day':product['day'],'name':product['name'],
                                    'status':'신청완료','order_id':product['day']})
        return product['day']


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name)/'state.sqlite3')
        self.site=RecoveringSite()

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self):
        return BookingRunner(Store(self.store.path),self.site,clock=lambda:NOW)

    def test_pre_submit_failure_resumes_cart_and_finishes_week_after_restart(self):
        self.site.break_before_submit=True
        first=self.runner().execute(DATES,'run')
        self.assertEqual([r['status'] for r in first['days']],['retrying']+['waiting']*4)
        self.assertEqual(self.store.booking(DATES[0])['status'],'cart_pending')
        result=self.runner().execute(DATES,'run')
        self.assertFalse(result['attention'])
        self.assertEqual(self.site.submissions,DATES)
        self.assertEqual(len(self.site.resumed),5)
        again=self.runner().execute(DATES,'run')
        self.assertTrue(all(r['status']=='existing' for r in again['days']))
        self.assertEqual(self.site.submissions,DATES)

    def test_owned_cart_is_processed_first_and_display_order_is_preserved(self):
        day=DATES[2]
        self.store.set_booking(day,'cart_pending','')
        self.site.state['cart']=[self.site.cart(day)]
        result=self.runner().execute(DATES,'run')
        self.assertEqual(self.site.submissions[0],day)
        self.assertEqual([r['date'] for r in result['days']],DATES)
        self.assertEqual(len(set(self.site.submissions)),5)

    def test_cart_must_belong_to_service_and_match_exact_product_conditions(self):
        day=DATES[0]
        for change in ({},{'quantity':2},{'price':100},{'time':'12:00'},
                       {'name':'다른 샐러드'},{'day':'2026-11-30'}):
            self.store.set_booking(day,'pending' if not change else 'cart_pending','')
            self.site.state['cart']=[self.site.cart(day) | change]
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.runner().execute(DATES,'run')
        self.assertEqual(self.site.submissions,[])

    def test_final_submit_journal_is_never_repeated_without_receipt(self):
        self.store.set_booking(DATES[0],'submitting','')
        result=self.runner().execute(DATES,'run')
        self.assertEqual(result['days'][0]['status'],'uncertain')
        self.assertNotIn(DATES[0],self.site.submissions)
        self.assertEqual(self.site.submissions,DATES[1:])

    def test_remote_receipt_resolves_old_pending_but_not_pending_cancellation(self):
        self.site.state['orders']=[{'day':DATES[0],'name':'중식 샐러드',
                                   'order_id':'actual-receipt','status':'신청완료'}]
        self.store.set_booking(DATES[0],'pending','')
        result=status_result(self.store,self.site.state['orders'],[DATES[0]])
        self.assertEqual(result['days'][0]['status'],'existing')
        self.assertEqual(self.store.booking(DATES[0])['status'],'confirmed')
        self.store.set_booking(DATES[0],'cancel_pending','actual-receipt')
        result=status_result(self.store,self.site.state['orders'],[DATES[0]])
        self.assertEqual(result['days'][0]['status'],'uncertain')


class WeeklyRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name)/'state.sqlite3')
        self.store.save_settings({'enabled':True,'hour':9,'minute':0,'weekdays':[0,1,2,3,4]})
        self.service=Service(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def failed_run(self,now=NOW,status='attention'):
        with patch('salad.store.now_kst',return_value=now):
            run=self.store.start_run('run',WEEK)
            self.store.finish_run(run,status,'fixture failure',{'days':[{'date':DATES[0],'status':'retrying'}]})
        return run

    def test_backoff_persists_across_restart_and_original_attempt_is_preserved(self):
        first=self.failed_run()
        service=Service(Store(self.store.path))
        with patch.object(service,'start_job',side_effect=lambda mode,key:self.store.start_run(mode,key)) as start:
            service.run_due_schedule(NOW+timedelta(seconds=59));start.assert_not_called()
            service.run_due_schedule(NOW+timedelta(minutes=1));start.assert_called_once_with('run',f'{WEEK}:retry:{first}')
            service.run_due_schedule(NOW+timedelta(minutes=2));start.assert_called_once()
        runs=self.store.weekly_runs(WEEK)
        self.assertEqual(len(runs),2)
        self.assertEqual(runs[-1]['status'],'attention')
        self.assertEqual(runs[-1]['message'],'fixture failure')
        with self.assertRaises(Busy):
            Store(self.store.path).start_run('run',f'{WEEK}:retry:{first}')

    def test_downtime_catches_up_midweek_but_never_after_cutoff(self):
        with patch.object(self.service,'start_job') as start:
            self.service.run_due_schedule(datetime(2026,12,2,17,tzinfo=KST))
            start.assert_called_once_with('run',WEEK)
            start.reset_mock()
            self.service.run_due_schedule(datetime(2026,12,4,16,tzinfo=KST))
            self.assertFalse(any(call.args[0]=='run' for call in start.call_args_list))

    def test_completed_week_is_not_repeated_and_new_week_is_started(self):
        self.failed_run()
        for day in DATES:self.store.set_booking(day,'confirmed','actual-receipt')
        with patch.object(self.service,'start_job') as start:
            self.service.run_due_schedule(NOW+timedelta(hours=1));start.assert_not_called()
            self.service.run_due_schedule(datetime(2026,12,7,9,tzinfo=KST))
            start.assert_called_once_with('run','2026-12-07')

    def test_disabled_schedule_and_failed_reauthentication_do_not_loop(self):
        self.failed_run(status='error')
        self.store.set_meta('auth_retry_blocked',{'week':WEEK})
        with patch.object(self.service,'start_job') as start:
            self.service.run_due_schedule(NOW+timedelta(hours=1));start.assert_not_called()
            self.store.set_meta('auth_retry_blocked',None)
            cfg=self.store.settings();cfg['enabled']=False;self.store.save_settings(cfg)
            self.service.run_due_schedule(NOW+timedelta(hours=1));start.assert_not_called()

    def test_retry_is_not_scheduled_past_friday_deadline(self):
        now=datetime(2026,12,4,15,59,30,tzinfo=KST)
        self.failed_run(now)
        self.assertIsNone(self.service.retry_time(now))
