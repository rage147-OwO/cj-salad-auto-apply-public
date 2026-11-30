import tempfile
import unittest
from pathlib import Path
from salad.booking import CancellationRunner, status_result
from salad.store import Store

class Site:
    def __init__(self):
        self.active=[{'day':'2026-11-09','name':'(월) 중식 샐러드','order_id':'receipt','status':'신청완료'}]
        self.cancelled=[];self.calls=0;self.unclear=False
    def orders(self):return self.active
    def cancelled_order(self,order_id):return next((o for o in self.cancelled if o['order_id']==order_id),None)
    def cancel_order(self,day,order_id):
        self.calls+=1
        if self.unclear:raise TimeoutError('unclear')
        order=self.active.pop();self.cancelled.append(order|{'status':'취소완료'})
        return order_id

class CancelTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db');self.site=Site()
    def tearDown(self):self.tmp.cleanup()
    def test_cancel_requires_exact_remote_date_and_receipt(self):
        with self.assertRaises(ValueError):CancellationRunner(self.store,self.site).execute('2026-11-09','other')
        self.assertEqual(self.site.calls,0)
    def test_success_is_verified_and_saved(self):
        result=CancellationRunner(self.store,self.site).execute('2026-11-09','receipt')
        self.assertEqual(result['days'][0]['status'],'cancelled')
        self.assertEqual(self.store.booking('2026-11-09')['status'],'cancelled')
    def test_unclear_cancel_is_not_repeated(self):
        self.site.unclear=True
        result=CancellationRunner(self.store,self.site).execute('2026-11-09','receipt')
        self.assertEqual(result['days'][0]['status'],'uncertain')
        with self.assertRaises(ValueError):CancellationRunner(self.store,self.site).execute('2026-11-09','receipt')
        self.assertEqual(self.site.calls,1)
    def test_cancelled_day_is_not_rebooked_by_regular_schedule(self):
        from test_booking import Site as BookingSite, BookingRunner
        self.store.set_booking('2026-11-10','cancelled','receipt')
        result=BookingRunner(self.store,BookingSite()).execute(['2026-11-10'],'run')
        self.assertEqual(result['days'][0]['status'],'cancelled')
    def test_fast_status_does_not_mark_missing_orders_ready(self):
        result=status_result(self.store,self.site.orders(),['2026-11-09','2026-11-10'])
        self.assertEqual([r['status'] for r in result['days']],['existing','not_booked'])
