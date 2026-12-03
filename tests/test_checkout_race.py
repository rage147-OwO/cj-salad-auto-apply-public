"""Checkout regressions against local HTML only; no CJ requests are allowed."""
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect
from salad.browser import FreshMealBrowser
from salad.config import STORE_NAME
from salad.schedule import KST


class CheckoutRaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH",
                              str(Path(__file__).resolve().parents[1] / ".runtime" / "browsers"))
        cls.runtime=sync_playwright().start()
        cls.browser=cls.runtime.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.runtime.stop()

    def setUp(self):
        self.context=self.browser.new_context()
        self.context.route('**/*',lambda route:route.abort())
        self.page=self.context.new_page()
        self.adapter=FreshMealBrowser(Path(tempfile.gettempdir()))
        self.adapter.page=self.page
        self.adapter.confirmed_order=lambda day:None
        self.adapter.visit=lambda *args:None
        self.clock=patch('salad.browser.now_kst',lambda:datetime(2026,11,30,9,tzinfo=KST))
        self.clock.start()

    def tearDown(self):
        self.clock.stop()
        expect.set_options(timeout=5000)
        self.context.close()

    def checkout(self,day='2026-12-08',confirmation='결제 하시겠습니까?'):
        short=day[2:]
        product={'day':day,'name':'(화) 중식 샐러드'}
        common=f'<div>{STORE_NAME}<button>점포변경</button></div>'
        checkout=f'''<h2>주문서</h2>{common}<p>{day} 11:00</p>
          <button>후불 결제(제휴사 직원 결제)</button><input id="num" value="fixture">
          <input id="company" value="fixture"><div class="order-list"><div class="menu-box">
          <strong class="menu">{product['name']}</strong><div class="pickup-type">{short} 11:00 픽업</div>
          <dl><dd class="total"><strong>0원</strong></dd></dl></div></div>
          <input type="checkbox" id="checkboxtype3" name="agreechk"><label for="checkboxtype3">동의</label>
          <div><div><span>총 결제금액</span></div><span>0 원</span></div>
          <button id="fs_pay">결제하기</button>'''
        cart=f'''<h2>장바구니</h2>{common}<li><div class="pickup-type">{short} 11:00 픽업</div>
          <div class="cart-info-wrap"><dl class="info"><dt><strong>{product['name']}</strong></dt></dl>
          <dl class="total"><dt><input type="number" value="1"></dt><dd><strong>0원</strong></dd></dl>
          </div></li><button id="fs_cart_pay">총 1 건, 0 원 결제하기</button>'''
        self.page.set_content(cart)
        self.page.evaluate('''({checkout,confirmation})=>{
          window.submits=0; window.reloadAlerts=0;
          document.querySelector('#fs_cart_pay').onclick=()=>{
            document.body.innerHTML=checkout;
            window.checkoutMounted=performance.now();
            function popup(text,paid){
              const layer=document.createElement('div'); layer.className='pop-layer';
              layer.innerHTML='<p></p><button>확인</button>';layer.querySelector('p').textContent=text;
              layer.querySelector('button').onclick=()=>{
                if(paid){window.submits++;document.body.innerHTML='<h3>주문 완료</h3>주문번호 : FIXTURE0001';}
                else window.wrongConfirmationClicked=true;
              }; document.body.append(layer);
            }
            setTimeout(()=>{if(document.querySelector('#checkboxtype3').checked){
              window.reloadAlerts++;popup('주문서를 다시 작성해주세요.',false);}},500);
            document.querySelector('#checkboxtype3').onchange=()=>{window.agreedAt=performance.now()};
            document.querySelector('#fs_pay').onclick=()=>popup(confirmation,confirmation==='결제 하시겠습니까?');
          };
        }''',{'checkout':checkout,'confirmation':confirmation})
        return product

    def test_five_consecutive_checkouts_wait_for_cj_initialization(self):
        for day in range(7,12):
            product=self.checkout(f'2026-12-{day:02}')
            receipt=self.adapter.finish_cart(product)
            self.assertEqual(receipt,'FIXTURE0001')
            self.assertEqual(self.page.evaluate('window.reloadAlerts'),0)
            self.assertGreaterEqual(self.page.evaluate('window.agreedAt-window.checkoutMounted'),500)
            self.assertEqual(self.page.evaluate('window.submits'),1)

    def test_unexpected_confirmation_is_never_accepted(self):
        product=self.checkout(confirmation='주문서를 다시 작성해주세요.')
        expect.set_options(timeout=200)
        with self.assertRaises(AssertionError):
            self.adapter.finish_cart(product)
        self.assertEqual(self.page.evaluate('window.submits'),0)
        self.assertIsNone(self.page.evaluate('window.wrongConfirmationClicked'))

    def test_submit_checkpoint_must_be_durable_before_final_confirmation(self):
        product=self.checkout()
        stages=[]
        def checkpoint(stage,day):
            self.assertEqual(day,product['day'])
            self.assertEqual(self.page.evaluate('window.submits'),0)
            stages.append(stage)
            if stage=='submitting':raise OSError('journal unavailable')
        self.adapter.booking_checkpoint=checkpoint
        with self.assertRaises(OSError):self.adapter.finish_cart(product)
        self.assertEqual(stages,['cart_pending','submitting'])
        self.assertEqual(self.page.evaluate('window.submits'),0)
