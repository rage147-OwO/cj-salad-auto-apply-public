import os
import re
import time
from datetime import date

from .config import STORE_ID, STORE_NAME, require_store_config
from .parsing import BASE, parse_order, parse_product, pickup_date, validate_purchase
from .schedule import now_kst, assert_booking_open


class LoginRequired(ValueError):
    pass


class CancellationUnavailable(ValueError):
    pass


class FreshMealBrowser:
    """Uses a dedicated local profile; never reads another browser's credentials."""

    def __init__(self, data_dir, visible=False):
        self.data_dir, self.visible = data_dir, visible
        self.runtime = None
        self.context = None
        self._auth_orders_ready = False

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(self.data_dir.parent / ".runtime" / "browsers"))
        self.runtime = sync_playwright().start()
        try:
            require_store_config()
            self.context = self.runtime.chromium.launch_persistent_context(
                str(self.data_dir / "profile"), headless=not self.visible,
                viewport={"width": 470, "height": 900}, locale="ko-KR", timezone_id="Asia/Seoul",
                **options)
            self.context.set_default_timeout(15000)
            self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
            return self
        except Exception:
            self.runtime.stop()
            raise

    def __exit__(self, *args):
        try:
            if self.context:
                self.context.close()
        finally:
            if self.runtime:
                self.runtime.stop()

    def visit(self, path, heading=None):
        self._auth_orders_ready = False
        response = self.page.goto(path if path.startswith(BASE + "/") else BASE + path, wait_until="networkidle")
        if response and response.status == 403:
            raise ValueError("현재 서버에서 CJ 프레시밀에 접속할 수 없어요. (HTTP 403)")
        self.page.locator("body").wait_for()
        if heading:
            from playwright.sync_api import expect
            try:
                expect(self.page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
            except Exception:
                if "/login" in self.page.url or self.page.locator("#userId").count():
                    raise LoginRequired("로그인이 필요해요. 로그인 연결을 눌러 주세요.")
                raise ValueError("프레시밀 화면을 확인하지 못했어요. 잠시 후 점검해 주세요.")
        self.dismiss_prompt()

    def dismiss_prompt(self):
        button = self.page.get_by_role("button", name="괜찮아요 WEB에서 볼게요!", exact=True)
        if button.count() and button.is_visible():
            button.click()

    def assert_store(self):
        location = self.page.get_by_role("button", name="점포변경", exact=True).locator("..")
        if location.count() != 1 or STORE_NAME not in location.inner_text():
            raise ValueError("선택한 점포가 설정한 식당인지 확인해 주세요.")

    def check_auth(self):
        self.visit("/mypage/order", "주문/예약내역")
        self._auth_orders_ready = True
        return True

    def apply_auto_login(self, enabled):
        option = self.page.locator("#autoLogin")
        if option.count() != 1:
            raise ValueError("자동로그인 옵션을 확인하지 못했어요.")
        if option.is_checked() != enabled:
            self.page.locator("label[for=autoLogin]").filter(has_text="자동로그인").click()

    def login(self, auto_login=True, credentials=None, *, fresh=False):
        if fresh:
            self.context.clear_cookies()
        self.visit("/login")
        if fresh and not self.page.locator("#userId").count():
            raise LoginRequired("CJ 프레시밀 로그인 양식을 열지 못했어요.")
        if self.page.locator("#userId").count():
            self.apply_auto_login(auto_login)
            if credentials:
                if self.page.url.split("?", 1)[0].rstrip("/") != BASE + "/login":
                    raise LoginRequired("프레시밀 로그인 주소를 확인해 주세요.")
                if not self.visible and self.page.locator("#grecaptchaWarp").is_visible():
                    raise LoginRequired("보안 인증이 필요해요. 프레시밀 로그인 창에서 직접 인증해 주세요.")
                try:
                    self.page.locator("#userId").fill(credentials["username"])
                    self.page.locator("#userPw").fill(credentials["password"])
                    if not self.visible:
                        self.page.get_by_role("button", name="로그인", exact=True).or_(
                            self.page.get_by_role("link", name="로그인", exact=True)).click()
                except Exception:
                    raise LoginRequired("CJ 프레시밀 로그인에 실패했어요. 아이디와 비밀번호를 확인해 주세요.") from None
        deadline = time.monotonic() + (300 if self.visible else 15)
        while time.monotonic() < deadline:
            if self.page.is_closed():
                raise ValueError("로그인 창이 닫혔어요. 다시 연결해 주세요.")
            if not self.visible and self.page.locator("#grecaptchaWarp").is_visible():
                raise LoginRequired("CJ에서 보안 인증을 요청했어요. CJ 공식 화면에서 직접 인증해야 해요.")
            if "/login" not in self.page.url and "/member/" not in self.page.url:
                self.dismiss_prompt()
                return
            self.page.wait_for_timeout(1000)
        raise LoginRequired("로그인 대기 시간이 지났어요. 로그인 연결을 다시 눌러 주세요.")

    def orders(self, cancelled=False):
        if cancelled or not self._auth_orders_ready:
            self.visit("/mypage/order?schMode=C" if cancelled else "/mypage/order", "주문/예약내역")
        self._auth_orders_ready = False
        self.assert_store()
        from playwright.sync_api import expect
        pattern = r"^\s*취소\s*\(\d+\)\s*$" if cancelled else r"^\s*주문\/예약\s*\(\d+\)\s*$"
        count_link = self.page.locator("a").filter(has_text=re.compile(pattern))
        expect(count_link).to_have_count(1)
        count = int(re.search(r"\((\d+)\)", count_link.inner_text())[1])
        expect(self.page.locator(".order-box")).to_have_count(count)
        raw = self.page.locator(".order-box").evaluate_all("""boxes => boxes.map(box => ({
            date: box.closest('li')?.querySelector('.pickup-date')?.textContent || '',
            id: box.querySelector('.info dt')?.textContent || '',
            name: box.querySelector('.menu-name')?.textContent || '',
            status: box.querySelector('.price dd')?.textContent || '',
            store: box.querySelector('.price dt')?.textContent || ''
        }))""")
        today = now_kst().date()
        parsed = [(item, parse_order(item, today)) for item in raw]
        orders = [order for item, order in parsed if STORE_NAME in item["store"]]
        # Other-store history is filtered deliberately; raw count still proves pagination completeness.
        return orders

    def cart_items(self):
        self.visit(f"/order/cart/{STORE_ID}", "장바구니")
        self.assert_store()
        self.page.wait_for_function("""() => document.body.innerText.includes('장바구니에 담긴 상품이 없습니다.') || !!document.querySelector('#fs_cart_pay')""")
        if self.page.get_by_text("장바구니에 담긴 상품이 없습니다.", exact=True).is_visible():
            return []
        return [{"name": "장바구니 상품 있음"}]

    def cart_contents(self):
        if not self.cart_items():
            return []
        raw = self.page.locator(".cart-info-wrap").evaluate_all("""boxes => boxes.map(box => ({
            name:box.querySelector('.info dt strong')?.textContent || '',
            pickup:box.closest('li')?.querySelector('.pickup-type')?.innerText || '',
            price:box.querySelector('.total dd strong')?.textContent || '',
            quantity:Number(box.querySelector('input[type=number]')?.value)
        }))""")
        if not raw:
            raise ValueError("장바구니 상품을 확인하지 못했어요. 신청을 중단해요.")
        return [self.purchase_row(item) for item in raw]

    def snapshot(self):
        orders = self.orders()
        cart = self.cart_contents()
        self.visit(f"/order/store/{STORE_ID}?selectedStore={STORE_ID}", "주문/예약하기")
        self.assert_store()
        # Vue loads asynchronously. Require the rendered count and list to agree.
        self.page.wait_for_function("""() => document.querySelectorAll('.menu-item > a').length > 0 || /총\\s*0\\s*개/.test(document.body.innerText)""")
        text = self.page.locator("body").inner_text()
        match = re.search(r"총\s*(\d+)\s*개", text)
        raw = self.page.locator(".menu-item > a").evaluate_all("""links => links.map(a => ({
            url:a.getAttribute('href'), name:a.querySelector('.menu')?.textContent || '',
            pickup:a.querySelector('.pickup-type')?.textContent || '',
            price:a.querySelector('.price strong')?.textContent || ''
        }))""")
        if not match or int(match[1]) != len(raw):
            raise ValueError("상품 목록 전체를 확인하지 못했어요.")
        products = [parse_product(item, now_kst().date()) for item in raw if "중식 샐러드" in item["name"]]
        target_dates = getattr(self, "target_dates", None)
        existing_dates = {o["day"] for o in orders if "중식 샐러드" in o["name"]}
        for product in products:
            if (target_dates is not None and product["day"] not in target_dates) or product["day"] in existing_dates:
                continue
            self.visit(product["url"], "상품정보")
            self.assert_store()
            self.page.locator("#fs_order1").click()
            self.page.get_by_role("spinbutton").wait_for()
            buttons = self.page.get_by_role("button", name="11:00", exact=True).filter(visible=True)
            product["time"] = "11:00" if buttons.count() else None
        return {"authenticated": True, "store_id": STORE_ID, "orders_complete": True,
                "orders": orders, "cart": cart, "products": products}

    def order_options(self):
        return self.page.locator("a").filter(has_text=re.compile(r"^\s*주문하기\s*$")).filter(visible=True)

    def reserve(self, product):
        from playwright.sync_api import expect
        self.phase = "상품 및 장바구니 확인"
        # Repeat remote checks immediately before each mutation, including subsequent dates.
        existing = self.confirmed_order(product["day"])
        if existing:
            return existing["order_id"]
        if self.cart_items():
            raise ValueError("장바구니가 비어 있지 않아요.")
        self.visit(product["url"], "상품정보")
        self.assert_store()
        text = self.page.locator("body").inner_text()
        short_date = date.fromisoformat(product["day"]).strftime("%m-%d")
        if product["name"] not in text or short_date not in text:
            raise ValueError("상품과 픽업 날짜가 달라요.")
        self.page.locator("#fs_order1").click()
        # Only one visible option-layer order link may be used.
        option_order = self.order_options()
        expect(option_order).to_have_count(2)
        options = self.page.get_by_role("spinbutton")
        expect(options).to_have_count(1)
        expect(options).to_have_value("1")
        # Choose explicit pickup time if the option offers a choice.
        time_buttons = self.page.get_by_role("button", name="11:00", exact=True).filter(visible=True)
        if not time_buttons.count():
            raise ValueError("11시 픽업을 확인하지 못했어요.")
        time_buttons.last.click()
        # Require all visible displayed totals to remain zero before adding to cart.
        totals = self.page.get_by_text(re.compile(r"^[\d,]+\s*원$"))
        for total in totals.all():
            if total.is_visible() and int(re.sub(r"\D", "", total.inner_text())) != 0:
                raise ValueError("상품 가격이 0원이 아니에요.")
        option_order.last.click()
        expect(self.page.get_by_role("heading", name="장바구니", exact=True)).to_be_visible()
        return self.finish_cart(product)

    def finish_cart(self, product):
        from playwright.sync_api import expect
        self.phase = "기존 주문 확인"
        existing = self.confirmed_order(product["day"])
        if existing:
            return existing["order_id"]
        self.phase = "장바구니 검증"
        self.visit(f"/order/cart/{STORE_ID}", "장바구니")
        self.assert_store()
        pay = self.page.locator("#fs_cart_pay")
        expect(pay).to_contain_text(re.compile(r"총\s*1\s*건,\s*0\s*원"))
        expect(self.page.get_by_role("spinbutton")).to_have_count(1)
        expect(self.page.get_by_role("spinbutton")).to_have_value("1")
        if product["name"] not in self.page.locator("body").inner_text():
            raise ValueError("장바구니 상품이 달라요.")
        self.validate_cart(product)
        checkpoint = getattr(self, "booking_checkpoint", None)
        if checkpoint:
            checkpoint("cart_pending", product["day"])
        pay.click()
        self.page.wait_for_load_state("networkidle")
        expect(self.page.get_by_role("heading", name="주문서", exact=True)).to_be_visible()
        self.phase = "주문서 초기화"
        # CJ checkBfCache runs 500 ms after mount. Earlier agreement clicks
        # trigger a reload alert that blocks payment even on a fresh page.
        self.page.wait_for_timeout(750)
        expect(self.page.locator(".pop-layer:visible")).to_have_count(0)
        expect(self.page.locator("#checkboxtype3[name=agreechk]")).not_to_be_checked()
        self.assert_store()
        expect(self.page.get_by_text(re.compile(re.escape(product["day"]) + r".*11:00"))).to_be_visible()
        self.phase = "결제수단 확인"
        self.page.get_by_role("button", name="후불 결제(제휴사 직원 결제)", exact=True).click()
        if not self.page.locator("#num").input_value() or not self.page.locator("#company").input_value():
            raise ValueError("프레시밀의 회사명과 사번을 직접 확인해 주세요.")
        self.phase = "구매 조건 동의"
        self.confirm_purchase_conditions()
        total = self.page.get_by_text("총 결제금액", exact=True).locator("..").locator("..")
        if not re.search(r"총 결제금액\s*0\s*원", total.inner_text()):
            raise ValueError("최종 결제금액이 0원이 아니에요.")
        self.validate_checkout(product)
        assert_booking_open(now_kst())
        self.phase = "결제 가능 여부 확인"
        self.page.locator("#fs_pay").click()
        self.phase = "결제 확인창 검증"
        confirmation = self.page.locator(".pop-layer:visible")
        expect(confirmation).to_have_count(1)
        expect(confirmation.get_by_text("결제 하시겠습니까?", exact=True)).to_be_visible()
        assert_booking_open(now_kst())
        self.phase = "결제 요청"
        if checkpoint:
            # Persist before the only action that can finally submit an order.
            checkpoint("submitting", product["day"])
        confirmation.get_by_role("button", name="확인", exact=True).click()
        self.phase = "주문 완료 확인"
        expect(self.page.get_by_role("heading", name="주문 완료", exact=True)).to_be_visible(timeout=30000)
        text = self.page.locator("body").inner_text()
        receipt = re.search(r"주문번호\s*:\s*([A-Za-z0-9]+)", text)
        if not receipt:
            raise ValueError("주문번호를 확인하지 못했어요.")
        return receipt[1]

    def confirm_purchase_conditions(self):
        from playwright.sync_api import expect
        checkbox = self.page.locator("#checkboxtype3[name=agreechk]")
        expect(checkbox).to_have_count(1)
        if not checkbox.is_checked():
            self.page.locator("label[for=checkboxtype3]").click()
        expect(checkbox).to_be_checked()

    def validate_cart(self, product):
        raw = self.page.locator(".cart-info-wrap").evaluate_all("""boxes => boxes.map(box => ({
            name:box.querySelector('.info dt strong')?.textContent || '',
            pickup:box.closest('li')?.querySelector('.pickup-type')?.innerText || '',
            price:box.querySelector('.total dd strong')?.textContent || '',
            quantity:Number(box.querySelector('input[type=number]')?.value)
        }))""")
        validate_purchase([self.purchase_row(item) for item in raw], product)

    def validate_checkout(self, product):
        raw = self.page.locator(".order-list .menu-box").evaluate_all("""boxes => boxes.map(box => ({
            name:box.querySelector('strong.menu')?.textContent || '',
            pickup:box.querySelector('.pickup-type')?.innerText || '',
            price:box.querySelector('dd.total strong')?.textContent || '',
            quantity:1
        }))""")
        # The real checkout renders quantity >1 next to strong.menu; exact name matching rejects it.
        validate_purchase([self.purchase_row(item) for item in raw], product)

    @staticmethod
    def purchase_row(item):
        price = re.fullmatch(r"\s*([\d,]+)\s*원\s*", item["price"])
        full_pickup = re.search(r"(\d{2}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s*픽업", item["pickup"])
        if not price or not full_pickup:
            raise ValueError("주문 상품의 금액과 픽업 시간을 읽지 못했어요.")
        return {"name":item["name"].strip(), "price":int(price[1].replace(",", "")),
                "day":"20" + full_pickup[1], "time":full_pickup[2], "quantity":item["quantity"]}

    def confirmed_order(self, day):
        return next((order for order in self.orders() if order["day"] == day and
                     "중식 샐러드" in order["name"] and
                     order["status"] in ("신청완료", "접수완료", "메뉴준비완료", "픽업완료")), None)


    def cancelled_order(self, order_id):
        return next((o for o in self.orders(cancelled=True) if o["order_id"] == order_id and
                     o["status"] == "취소완료" and "중식 샐러드" in o["name"]), None)

    def cancel_order(self, day, order_id):
        from playwright.sync_api import expect
        matches = [o for o in self.orders() if o["day"] == day and o["order_id"] == order_id
                   and o["status"] in ("신청완료", "접수완료") and "중식 샐러드" in o["name"]]
        if len(matches) != 1:
            raise CancellationUnavailable("취소할 예약을 정확히 확인하지 못했어요.")
        link = self.page.locator(".order-box a").filter(has_text="NO." + order_id)
        if link.count() != 1:
            raise CancellationUnavailable("주문번호가 일치하는 예약이 하나가 아니에요.")
        link.click()
        names = self.page.locator(".order-list strong.menu")
        expect(names).to_have_count(1)
        self.assert_store()
        # A multi-quantity or different product must not be cancelled as a single salad.
        expected_name = "(" + "월화수목금"[date.fromisoformat(day).weekday()] + ") 중식 샐러드"
        if names.inner_text().strip() != expected_name or matches[0]["name"] != expected_name:
            raise CancellationUnavailable("주문 상품이 달라 취소하지 않았어요.")
        price = self.page.locator(".order-list dd.total strong")
        if price.count() != 1 or not re.fullmatch(r"0\s*원", price.inner_text().strip()):
            raise CancellationUnavailable("0원 샐러드 예약인지 확인해 주세요.")
        expected_pickup = date.fromisoformat(day).strftime("%y-%m-%d") + " 11:00 픽업"
        if expected_pickup not in self.page.locator("body").inner_text():
            raise CancellationUnavailable("픽업 날짜와 시간이 달라 취소하지 않았어요.")
        cancel = self.page.locator("a").filter(has_text=re.compile(r"^\s*주문취소\s*$"))
        if cancel.count() != 1 or not cancel.is_visible():
            raise CancellationUnavailable("지금은 웹에서 취소할 수 없어요. 취소 기한과 매장 안내를 확인해 주세요.")
        def native_dialog(dialog):
            if dialog.type == "confirm" and "취소" in dialog.message:
                dialog.accept()
            else:
                dialog.dismiss()
        self.page.once("dialog", native_dialog)
        try:
            cancel.click()
            self.page.wait_for_load_state("networkidle")
            confirm = self.page.get_by_role("button", name="확인", exact=True).filter(visible=True)
            if confirm.count() == 1:
                text = confirm.locator("..").locator("..").inner_text()
                if "취소" not in text:
                    raise ValueError("취소 확인 화면을 확인하지 못했어요.")
                confirm.click()
                self.page.wait_for_load_state("networkidle")
        finally:
            self.page.remove_listener("dialog", native_dialog)
        confirmed = self.cancelled_order(order_id)
        if not confirmed or confirmed["day"] != day:
            raise ValueError("취소내역에서 완료를 확인하지 못했어요. 다시 요청하지 않아요.")
        return order_id
