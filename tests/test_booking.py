import tempfile
import unittest
from pathlib import Path
from salad.store import Store
from salad.booking import BookingRunner as RealBookingRunner
from datetime import datetime
from salad.schedule import KST

def BookingRunner(store, site, clock=lambda:datetime(2026,11,5,12,tzinfo=KST)):
    return RealBookingRunner(store, site, clock=clock)

class Site:
    def __init__(self):
        self.state={'authenticated':True,'store_id':'9999','orders_complete':True,'orders':[],
          'cart':[],'products':[{'day':'2026-11-10','name':'(월) 중식 샐러드','price':0,'time':'11:00','url':'https://front.cjfreshmeal.co.kr/order/menu/123'}]}
        self.fail=False
    def snapshot(self):return self.state
    def reserve(self,product):
        self.booking_checkpoint('submitting',product['day'])
        if self.fail:raise TimeoutError('unclear result')
        self.state['orders'].append({'day':product['day'],'name':product['name'],'order_id':'receipt','status':'신청완료'})
        return 'receipt'
    def confirmed_order(self,day):return next((o for o in self.state['orders'] if o['day']==day),None)

class BookingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db');self.site=Site()
        self.runner=BookingRunner(self.store,self.site)
    def tearDown(self):self.tmp.cleanup()
    def test_check_does_not_place_order(self):
        result=self.runner.execute(['2026-11-10'],'check')
        self.assertEqual(result['days'][0]['status'],'ready')
        self.assertIsNone(self.store.booking('2026-11-10'))
    def test_existing_remote_order_is_skipped(self):
        self.site.state['orders']=[{'day':'2026-11-10','name':'(월) 중식 샐러드','order_id':'existing','status':'신청완료'}]
        result=self.runner.execute(['2026-11-10'],'run')
        self.assertEqual(result['days'][0]['status'],'existing')
        self.assertEqual(self.store.booking('2026-11-10')['order_id'],'existing')
    def test_unsafe_remote_state_blocks_booking(self):
        for patch in [{'authenticated':False},{'store_id':'other'},{'orders_complete':False},{'cart':[{'name':'other'}]}]:
            with self.subTest(patch=patch):
                site=Site();site.state.update(patch)
                with self.assertRaises(ValueError):BookingRunner(self.store,site).execute(['2026-11-10'],'run')
                self.assertIsNone(self.store.booking('2026-11-10'))
    def test_price_change_and_missing_day_are_not_booked(self):
        self.site.state['products'][0]['price']=100
        result=self.runner.execute(['2026-11-10','2026-11-11'],'run')
        self.assertEqual([d['status'] for d in result['days']],['blocked','unavailable'])
        self.assertIsNone(self.store.booking('2026-11-10'))
    def test_ambiguous_payment_is_not_retried_after_restart(self):
        self.site.fail=True
        result=self.runner.execute(['2026-11-10'],'run')
        self.assertEqual(result['days'][0]['status'],'uncertain')
        site=Site()
        result=BookingRunner(Store(self.store.path),site).execute(['2026-11-10'],'run')
        self.assertEqual(result['days'][0]['status'],'uncertain')
    def test_confirmed_local_booking_is_not_resubmitted_if_remote_missing(self):
        self.store.set_booking('2026-11-10','confirmed','old')
        result=self.runner.execute(['2026-11-10'],'run')
        self.assertEqual(result['days'][0]['status'],'uncertain')
    def test_success_requires_receipt_in_order_history(self):
        self.site.confirmed_order=lambda day:None
        result=self.runner.execute(['2026-11-10'],'run')
        self.assertEqual(result['days'][0]['status'],'uncertain')

    def test_unknown_order_state_or_missing_name_blocks_booking(self):
        for patch in [{'name':''},{'status':'새로운처리상태'}]:
            site=Site()
            site.state['orders']=[{'day':'2026-11-10','name':'(화) 중식 샐러드','order_id':'existing','status':'신청완료'}|patch]
            with self.assertRaises(ValueError):BookingRunner(self.store,site).execute(['2026-11-10'],'run')
            self.assertIsNone(self.store.booking('2026-11-10'))
    def test_locally_confirmed_booking_is_not_reordered_when_missing_remotely(self):
        self.store.set_booking('2026-11-09', 'confirmed', 'fixture-receipt')
        result=self.runner.execute(['2026-11-09'],'run')
        self.assertEqual(result['days'][0]['status'],'uncertain')
    def test_cutoff_is_checked_after_remote_snapshot(self):
        from datetime import datetime
        from salad.schedule import KST
        runner=BookingRunner(self.store,self.site,clock=lambda:datetime(2026,11,6,16,0,tzinfo=KST))
        with self.assertRaises(ValueError):runner.execute(['2026-11-10'],'run')
        self.assertIsNone(self.store.booking('2026-11-10'))
    def test_missing_eleven_oclock_slot_is_not_ready(self):
        self.site.state['products'][0]['time']=None
        result=self.runner.execute(['2026-11-10'],'check')
        self.assertEqual(result['days'][0]['status'],'blocked')

    def test_known_pre_submit_failure_can_be_selected_again(self):
        self.store.set_booking('2026-11-10','not_submitted','')
        result=BookingRunner(self.store,Site()).execute(['2026-11-10'],'run')
        self.assertEqual(result['days'][0]['status'],'booked')

    def test_interrupted_batch_reports_every_unattempted_day(self):
        dates=['2026-11-10','2026-11-11','2026-11-12']
        self.site.fail=True
        self.site.phase='결제 가능 여부 확인'
        result=self.runner.execute(dates,'run')
        self.assertEqual([d['date'] for d in result['days']],dates)
        self.assertEqual([d['status'] for d in result['days']],['uncertain','waiting','waiting'])
        self.assertEqual(result['days'][0]['error_type'],'TimeoutError')
        self.assertIsNone(self.store.booking(dates[1]))
        self.assertTrue(result['attention'])

    def test_lost_payment_response_is_reconciled_without_resubmission(self):
        dates=['2026-11-10','2026-11-11','2026-11-12']
        product=self.site.state['products'][0]
        self.site.state['products']=[dict(product,day=day) for day in dates]
        submissions=[]
        def reserve(product):
            submissions.append(product['day'])
            self.site.state['orders'].append(dict(day=product['day'],name=product['name'],
                                                  order_id=product['day'],status='신청완료'))
            if len(submissions)==1:
                raise TimeoutError('private response must not be logged')
            return product['day']
        self.site.reserve=reserve
        with self.assertLogs(level='WARNING') as logs:
            result=self.runner.execute(dates,'run')
        self.assertEqual(submissions,dates)
        self.assertEqual([d['status'] for d in result['days']],['existing','booked','booked'])
        self.assertFalse(result['attention'])
        self.assertNotIn('private response',str(logs.output))
        result=self.runner.execute(dates,'run')
        self.assertEqual(submissions,dates)
        self.assertTrue(all(d['status']=='existing' for d in result['days']))
