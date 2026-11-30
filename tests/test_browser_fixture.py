"""Browser integration against synthetic local fixtures; never calls FreshMeal."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from salad.browser import FreshMealBrowser

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Run with the project .venv Python")
class BrowserFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".runtime/browsers"))
        cls.runtime = sync_playwright().start()
        cls.browser = cls.runtime.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.runtime.stop()

    def setUp(self):
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.adapter = FreshMealBrowser(Path(tempfile.gettempdir()))
        self.adapter.page = self.page

    def tearDown(self):
        self.context.close()

    def test_orders_wait_for_delayed_loading_before_empty_success(self):
        html = """<h2>주문/예약내역</h2><div>테스트 식당<button>점포변경</button></div>
          <a id='count'>주문/예약(0)</a><ul id='rows'></ul>
          <script>setTimeout(()=>{fetch('/fixture-data').then(r=>r.text()).then(html=>{
            document.querySelector('#count').textContent='주문/예약(1)';
            document.querySelector('#rows').innerHTML=html;});},100);</script>"""
        row = """<li><div class='pickup-date'>11월 9일(월)</div><div class='order-box'>
          <dl class='info'><dt>NO.209901010000L0000000</dt></dl><p class='menu-name'>(월) 중식 샐러드</p>
          <dl class='price'><dt>테스트 식당 · 0원</dt><dd>신청완료</dd></dl></div></li>"""
        def route(request):
            if request.request.url.endswith('/fixture-data'):
                time.sleep(.25)
                request.fulfill(body=row,content_type='text/html; charset=utf-8')
            else:
                request.fulfill(body=html,content_type='text/html; charset=utf-8')
        self.context.route('https://front.cjfreshmeal.co.kr/**',route)
        result = self.adapter.orders()
        self.assertEqual([r['order_id'] for r in result], ['209901010000L0000000'])

    def test_cart_waits_for_delayed_loading_before_empty_success(self):
        html = """<h2>장바구니</h2><div>테스트 식당<button>점포변경</button></div>
          <p id='empty'>장바구니에 담긴 상품이 없습니다.</p><div id='items'></div>
          <script>setTimeout(()=>{fetch('/fixture-data').then(r=>r.text()).then(html=>{
            document.querySelector('#empty').remove();document.querySelector('#items').innerHTML=html;});},100);</script>"""
        def route(request):
            if request.request.url.endswith('/fixture-data'):
                time.sleep(.25)
                request.fulfill(body="<a id='fs_cart_pay'>총 1 건, 0 원 결제하기</a>",content_type='text/html; charset=utf-8')
            else:
                request.fulfill(body=html,content_type='text/html; charset=utf-8')
        self.context.route('https://front.cjfreshmeal.co.kr/**',route)
        self.assertTrue(self.adapter.cart_items())

    def test_checkout_substituted_free_product_is_rejected(self):
        self.page.set_content("""<li class='order-list'><div class='menu-box'>
          <dl class='pickup-type'>11-10 (화) 픽업 26-11-10 11:00 픽업</dl>
          <strong class='menu'>(화) 조식 샐러드</strong><dd class='total'><strong>0원</strong></dd>
          </div></li>""")
        with self.assertRaises(ValueError):
            self.adapter.validate_checkout({'day':'2026-11-10','name':'(화) 중식 샐러드'})

    def test_dialog_escape_after_previous_approval_does_not_request_again(self):
        posts = []
        state = {'token':'fixture-token','now':'2026-11-05T12:00:00+09:00',
                 'settings':{'enabled':False,'hour':10,'minute':0,'weekdays':[0]},
                 'next_execution':None,'dates':['2026-11-09'],'runs':[],
                 'busy':False,'connection':{'connected':True,'authenticated':True}}
        def route(request):
            path = request.request.url.split('127.0.0.1:8765')[-1]
            if path == '/api/state':
                request.fulfill(body=json.dumps(state),content_type='application/json')
            elif path == '/api/auth-check':
                request.fulfill(body='{"run_id":2}',content_type='application/json')
            elif path == '/api/run':
                posts.append(request.request.post_data)
                request.fulfill(body='{"run_id":1}',content_type='application/json')
            else:
                name = {'/':'index.html','/app.js':'app.js','/style.css':'style.css'}.get(path)
                request.fulfill(body=(ROOT/'web'/name).read_bytes() if name else b'',
                                content_type='application/javascript' if name == 'app.js' else 'text/css' if name == 'style.css' else 'text/html')
        self.context.route('http://127.0.0.1:8765/**',route)
        self.page.goto('http://127.0.0.1:8765/')
        self.page.locator('#run').click()
        self.page.get_by_role('button',name='0원 예약 신청',exact=True).click()
        self.page.wait_for_function("() => !document.querySelector('#confirm').open")
        self.page.locator('#run').click()
        self.page.keyboard.press('Escape')
        self.page.wait_for_function("() => !document.querySelector('#confirm').open")
        self.page.wait_for_timeout(150)  # Flush a mistakenly queued fetch after close.
        self.assertEqual(len(posts),1)

    def test_login_uses_saved_native_auto_login_preference(self):
        self.page.set_content("<input type='checkbox' id='autoLogin' checked><label for='autoLogin'>자동로그인</label>")
        self.adapter.apply_auto_login(False)
        self.assertFalse(self.page.locator('#autoLogin').is_checked())
        self.adapter.apply_auto_login(True)
        self.assertTrue(self.page.locator('#autoLogin').is_checked())

    def test_cj_credentials_open_dashboard_only_after_login_confirmation(self):
        from playwright.sync_api import expect
        calls=[]
        state={'token':'fixture-token','now':'2026-11-05T12:00:00+09:00',
               'settings':{'enabled':False,'hour':10,'minute':0,'weekdays':[0]},
               'next_execution':None,'dates':['2026-11-09'],'runs':[],'busy':False,
               'connection':{'connected':False,'authenticated':False},
               'auth_preferences':{'auto_login':True}}
        def route(request):
            path=request.request.url.split('127.0.0.1:8765')[-1]
            if path=='/api/state':request.fulfill(body=json.dumps(state),content_type='application/json')
            elif path=='/api/login':
                calls.append(request.request.post_data_json)
                if len(calls) == 1:
                    state['connection']['auth_error'] = 'CJ HTTP 403'
                else:
                    state['connection'].update(authenticated=True, auth_error=None)
                request.fulfill(status=202, body='{"run_id":1}', content_type='application/json')
            else:
                name={'/':'index.html','/app.js':'app.js','/style.css':'style.css'}.get(path)
                request.fulfill(body=(ROOT/'web'/name).read_bytes() if name else b'',content_type='application/javascript' if name=='app.js' else 'text/css' if name=='style.css' else 'text/html')
        self.context.route('http://127.0.0.1:8765/**',route)
        self.page.goto('http://127.0.0.1:8765/')
        expect(self.page.locator('#booking-dashboard')).to_be_hidden()
        form = self.page.locator('#credential-form')
        self.page.locator('#meal-user').fill('test-user')
        for result in ('CJ HTTP 403', '다음 주 요일'):
            self.page.locator('#meal-password').fill('test-password')
            form.locator('button[type=submit]').click()
            expect(self.page.locator('#auth-description')).to_contain_text(result)
            if result == 'CJ HTTP 403':
                expect(self.page.locator('#booking-dashboard')).to_be_hidden()
                expect(self.page.locator('#meal-password')).to_have_value('')
        expect(self.page.locator('#auth-title')).to_have_text('CJ 프레시밀 로그인됨')
        expect(self.page.locator('#booking-dashboard')).to_be_visible()
        expect(self.page.locator('#run')).to_be_disabled()
        self.assertEqual(calls, [{'username':'test-user','password':'test-password','remember':False}]*2)

    def test_cancel_order_rejects_other_product_before_click(self):
        from salad.browser import CancellationUnavailable
        order={'day':'2026-11-09','order_id':'receipt','name':'(월) 중식 샐러드','status':'신청완료'}
        self.adapter.orders=lambda:[order]
        self.page.set_content("""<div class='order-box'><a href='#' onclick="document.querySelector('#detail').hidden=false">NO.receipt</a></div>
          <div id='detail' hidden><div>테스트 식당<button>점포변경</button></div>
          <li class='order-list'><div class='menu-box'><strong class='menu'>(월) 조식 샐러드</strong><dd class='total'><strong>0원</strong></dd></div></li>
          <p>26-11-09 11:00 픽업</p><a href='#' onclick='window.cancelClicked=true'>주문취소</a></div>""")
        with self.assertRaises(CancellationUnavailable):self.adapter.cancel_order('2026-11-09','receipt')
        self.assertIsNone(self.page.evaluate('window.cancelClicked'))

    def test_cancel_order_confirms_and_requires_cancelled_receipt(self):
        order={'day':'2026-11-09','order_id':'receipt','name':'(월) 중식 샐러드','status':'신청완료'}
        self.adapter.orders=lambda:[order]
        self.page.set_content("""<div class='order-box'><a href='#' onclick="document.querySelector('#detail').hidden=false">NO.receipt</a></div>
          <div id='detail' hidden><div>테스트 식당<button>점포변경</button></div>
          <li class='order-list'><div class='menu-box'><strong class='menu'>(월) 중식 샐러드</strong><dd class='total'><strong>0원</strong></dd></div></li>
          <p>26-11-09 11:00 픽업</p><a href='#' onclick="document.querySelector('#ask').hidden=false">주문취소</a></div>
          <div id='ask' hidden><div>예약을 취소하시겠습니까?<div><button onclick="window.cancelled=true;document.querySelector('#ask').hidden=true">확인</button></div></div></div>""")
        self.adapter.cancelled_order=lambda receipt:order|{'status':'취소완료'} if self.page.evaluate('window.cancelled') else None
        self.assertEqual(self.adapter.cancel_order('2026-11-09','receipt'),'receipt')
        self.assertTrue(self.page.evaluate('window.cancelled'))

    def serve_quick_fixture(self):
        from datetime import datetime, timezone
        calls=[]
        state={'token':'fixture-token','now':datetime.now(timezone.utc).isoformat(),
               'settings':{'enabled':False,'hour':10,'minute':0,'weekdays':[0,1,2,3,4]},
               'next_execution':None,'dates':['2026-11-09','2026-11-10','2026-11-11','2026-11-12','2026-11-13'],
               'runs':[],'busy':False,'connection':{'connected':True,'authenticated':True,'auth_checked_at':datetime.now(timezone.utc).isoformat()},
               'auth_preferences':{'auto_login':True},'booking_result':{'days':[{'date':'2026-11-09','status':'existing','order_id':'receipt'}]}}
        def route(request):
            path=request.request.url.split('127.0.0.1:8765')[-1]
            if path=='/api/state':request.fulfill(body=json.dumps(state),content_type='application/json')
            elif path.startswith('/api/'):
                calls.append((path,request.request.post_data_json))
                request.fulfill(body='{"run_id":1}',content_type='application/json')
            else:
                name={'/':'index.html','/app.js':'app.js','/style.css':'style.css'}.get(path)
                request.fulfill(body=(ROOT/'web'/name).read_bytes() if name else b'',content_type='application/javascript' if name=='app.js' else 'text/css' if name=='style.css' else 'text/html')
        self.context.route('http://127.0.0.1:8765/**',route)
        self.page.goto('http://127.0.0.1:8765/')
        self.page.locator('.day-card').first.wait_for()
        return calls

    def test_booked_day_click_cancels_only_after_user_confirmation(self):
        from playwright.sync_api import expect
        calls=self.serve_quick_fixture()
        self.page.locator('[data-date="2026-11-09"]').click()
        expect(self.page.locator('#cancel-confirm')).to_be_visible()
        self.assertEqual(calls,[])
        self.page.get_by_role('button',name='예약 취소',exact=True).click()
        self.page.wait_for_function("() => !document.querySelector('#cancel-confirm').open")
        self.page.wait_for_timeout(100)
        self.assertEqual(calls,[('/api/cancel',{'confirm':True,'date':'2026-11-09','order_id':'receipt'})])

    def test_selection_is_local_and_submits_only_selected_days(self):
        calls=self.serve_quick_fixture()
        for day in ['2026-11-11','2026-11-12','2026-11-13']:self.page.locator('[data-date="'+day+'"]').click()
        self.page.locator('[data-date="2026-11-10"]').click()
        self.page.locator('[data-date="2026-11-10"]').click()
        self.assertEqual(calls,[])
        self.page.locator('#run').click()
        self.page.get_by_role('button',name='0원 예약 신청',exact=True).click()
        self.page.wait_for_function("() => !document.querySelector('#confirm').open")
        self.page.wait_for_timeout(100)
        self.assertEqual(calls,[('/api/run',{'confirm':True,'dates':['2026-11-10']})])

    def test_recent_login_does_not_launch_browser_on_page_open(self):
        calls=self.serve_quick_fixture()
        self.page.evaluate('refresh()')
        self.assertEqual(calls,[])

    def test_ambiguous_day_is_removed_from_next_submission(self):
        from playwright.sync_api import expect
        calls=self.serve_quick_fixture()
        self.page.evaluate("state.booking_result.days.push({date:'2026-11-10',status:'uncertain',message:'확인 필요'});drawDays()")
        expect(self.page.locator('[data-date="2026-11-10"]')).to_be_disabled()
        self.page.locator('#run').click()
        self.page.get_by_role('button',name='0원 예약 신청',exact=True).click()
        self.page.wait_for_timeout(100)
        self.assertNotIn('2026-11-10',calls[0][1]['dates'])

    def test_cancel_failure_reason_is_visible(self):
        from playwright.sync_api import expect
        self.serve_quick_fixture()
        self.page.evaluate("state.runs=[{id:9,mode:'cancel',status:'attention',started:state.now,message:'취소 기한이 지났어요',result:{days:[{date:'2026-11-09',status:'existing',order_id:'receipt',message:'취소 기한이 지났어요'}]}}];render(state)")
        expect(self.page.locator('#notice')).to_contain_text('취소 기한이 지났어요')

    def test_native_anchor_order_options_are_detected_without_link_role(self):
        self.page.set_content("<a id='fs_order1'>주문하기</a><a class='btn-type'>주문하기</a>")
        self.assertEqual(self.adapter.order_options().count(),2)

    def test_checkout_agreement_uses_empty_label_linked_to_native_checkbox(self):
        self.page.set_content("""<div class='agree-box'><div class='chk-box'>
          <input type='checkbox' id='checkboxtype3' name='agreechk'><label for='checkboxtype3' class='checkbox' style='display:inline-block;width:24px;height:24px'></label>
          </div><span>구매 조건을 최종 확인하였으며,<br>결제 진행에 동의합니다.</span></div>""")
        self.adapter.confirm_purchase_conditions()
        self.assertTrue(self.page.locator('#checkboxtype3').is_checked())
        self.adapter.confirm_purchase_conditions()
        self.assertTrue(self.page.locator('#checkboxtype3').is_checked())

    def test_existing_order_does_not_submit_cart_again(self):
        self.adapter.confirmed_order=lambda day:{'day':day,'order_id':'existing-receipt'}
        self.page.set_content("<button id='fs_pay' onclick='window.paid=true'>결제하기</button>")
        receipt=self.adapter.finish_cart({'day':'2026-11-10'})
        self.assertEqual(receipt,'existing-receipt')
        self.assertIsNone(self.page.evaluate('window.paid'))

    def test_resume_cart_with_other_product_never_clicks_payment(self):
        self.adapter.confirmed_order=lambda day:None
        self.adapter.visit=lambda *args:None
        self.page.set_content("""<div>테스트 식당<button>점포변경</button></div>
          <span>(화) 중식 샐러드</span><li><dl class='pickup-type'>26-11-10 11:00 픽업</dl>
          <div class='cart-info-wrap'><dl class='info'><dt><strong>(화) 조식 샐러드</strong></dt></dl>
          <dl class='total'><dt><input type='number' value='1'></dt><dd><strong>0원</strong></dd></dl></div></li>
          <a id='fs_cart_pay' onclick='window.paid=true'>총 1 건, 0 원 결제하기</a>""")
        with self.assertRaises(ValueError):self.adapter.finish_cart({'day':'2026-11-10','name':'(화) 중식 샐러드'})
        self.assertIsNone(self.page.evaluate('window.paid'))
