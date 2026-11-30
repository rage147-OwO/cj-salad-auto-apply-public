from urllib.parse import urlparse
from .schedule import now_kst, assert_booking_open

ORDER_STATUSES = {"신청완료", "접수완료", "메뉴준비완료", "픽업완료", "취소완료"}

from .config import STORE_ID


class BookingRunner:
    """Policy lives here; browser operations are a replaceable external boundary."""

    def __init__(self, store, site, clock=now_kst):
        self.store, self.site, self.clock = store, site, clock

    def execute(self, dates, mode, rebook_cancelled=False):
        if mode not in ("check", "run"):
            raise ValueError("알 수 없는 실행 모드예요.")
        snapshot = self.site.snapshot()
        if not snapshot.get("authenticated"):
            raise ValueError("로그인이 필요해요. 로그인 연결을 눌러 주세요.")
        if snapshot.get("store_id") != STORE_ID:
            raise ValueError("설정한 식당인지 확인하지 못했어요.")
        if not snapshot.get("orders_complete"):
            raise ValueError("주문내역 전체를 확인하지 못했어요. 신청을 중단해요.")
        if snapshot.get("cart"):
            raise ValueError("장바구니에 상품이 있어요. 프레시밀에서 직접 확인해 주세요.")
        for order in snapshot["orders"]:
            if not order.get("name") or not order.get("order_id") or order.get("status") not in ORDER_STATUSES:
                raise ValueError("주문내역 형식이나 상태가 달라졌어요. 직접 확인해 주세요.")
        days = []
        for day in dates:
            if mode == "run":
                assert_booking_open(self.clock())
            existing = [order for order in snapshot["orders"]
                        if order["day"] == day and "중식 샐러드" in order["name"]
                        and order["status"] in ("신청완료", "접수완료", "메뉴준비완료", "픽업완료")]
            row = {"date": day, "status": "ready", "message": "신청 가능", "order_id": ""}
            local = self.store.booking(day)
            if local and local["status"] == "cancel_pending":
                row.update(status="uncertain", message="취소 결과 확인이 필요해요. 다시 신청하지 않아요.")
            elif existing:
                order = existing[0]
                self.store.set_booking(day, "confirmed", order["order_id"])
                row.update(status="existing", message="이미 예약되어 있어요", order_id=order["order_id"])
            elif local and local["status"] == "cancelled" and not rebook_cancelled:
                row.update(status="cancelled", message="직접 취소한 날짜는 정기 신청에서 제외해요.")
            elif local and local["status"] not in ("not_submitted", "cancelled"):
                row.update(status="uncertain", message="이전 신청 기록이 있어요. 주문내역 재확인이 필요해요.")
            else:
                products = [p for p in snapshot["products"] if p["day"] == day and "중식 샐러드" in p["name"]]
                if not products:
                    row.update(status="unavailable", message="해당 날짜 상품이 없어요")
                elif len(products) != 1 or not self.safe(products[0]):
                    row.update(status="blocked", message="상품·가격·픽업 조건이 달라 확인이 필요해요")
                elif mode == "run":
                    # Journal before the first remote mutation. An unclear response must never retry.
                    self.store.set_booking(day, "pending", "")
                    try:
                        receipt = self.site.reserve(products[0])
                        confirmed = self.site.confirmed_order(day)
                        if not receipt or not confirmed or confirmed["order_id"] != receipt:
                            raise ValueError("주문내역에서 접수를 확인하지 못했어요")
                        self.store.set_booking(day, "confirmed", receipt)
                        row.update(status="booked", message="신청완료", order_id=receipt)
                    except Exception:
                        phase = getattr(self.site, "phase", "예약 접수")
                        row.update(status="uncertain", message=f"{phase} 단계에서 멈췄어요. 중복 신청을 막고 결과를 확인해요.")
                        days.append(row)
                        # The cart or checkout may still be active. Stop the whole batch.
                        break
            days.append(row)
        return {"connected": True, "days": days,
                "attention": any(row["status"] in ("uncertain", "unavailable", "blocked") for row in days)}

    @staticmethod
    def safe(product):
        url = urlparse(product.get("url", ""))
        return (type(product.get("price")) is int and product["price"] == 0 and
                product.get("time") == "11:00" and url.scheme == "https" and
                url.netloc == "front.cjfreshmeal.co.kr" and url.path.startswith("/order/menu/"))


def status_result(store, orders, dates):
    days = []
    for day in dates:
        active = [o for o in orders if o["day"] == day and "중식 샐러드" in o["name"]
                  and o["status"] in ("신청완료", "접수완료", "메뉴준비완료", "픽업완료")]
        local = store.booking(day)
        row = {"date":day, "status":"not_booked", "message":"아직 신청하지 않았어요", "order_id":""}
        if local and local["status"] in ("pending", "cancel_pending"):
            row.update(status="uncertain", message="이전 요청 결과를 직접 확인해 주세요.")
        elif active:
            row.update(status="existing",message="예약되어 있어요",order_id=active[0]["order_id"])
            store.set_booking(day,"confirmed",active[0]["order_id"])
        elif local and local["status"] == "cancelled":
            row.update(status="cancelled",message="취소완료")
        elif local and local["status"] == "confirmed":
            row.update(status="uncertain",message="기존 예약이 보이지 않아 확인이 필요해요.")
        days.append(row)
    return {"days":days,"connected":True,"attention":any(d["status"]=="uncertain" for d in days)}


class CancellationRunner:
    def __init__(self, store, site):
        self.store, self.site = store, site

    def execute(self, day, order_id):
        from .browser import CancellationUnavailable
        existing_cancel = self.site.cancelled_order(order_id)
        if existing_cancel and existing_cancel["day"] == day and existing_cancel["status"] == "취소완료":
            self.store.set_booking(day,"cancelled",order_id)
            return {"days":[{"date":day,"status":"cancelled","message":"취소완료","order_id":order_id}],"attention":False}
        local = self.store.booking(day)
        if local and local["status"] in ("pending","cancel_pending"):
            raise ValueError("이전 요청 결과가 불명확해요. 주문내역을 직접 확인해 주세요.")
        matches = [o for o in self.site.orders() if o["day"] == day and o["order_id"] == order_id
                   and "중식 샐러드" in o["name"] and o["status"] in ("신청완료","접수완료")]
        if len(matches) != 1:
            raise ValueError("취소할 날짜와 주문번호를 확인하지 못했어요.")
        self.store.set_booking(day,"cancel_pending",order_id)
        row = {"date":day,"order_id":order_id,"status":"uncertain","message":"취소 결과 확인이 필요해요. 중복 요청을 막았어요."}
        try:
            receipt = self.site.cancel_order(day,order_id)
            confirmed = self.site.cancelled_order(order_id)
            if receipt != order_id or not confirmed or confirmed["day"] != day or confirmed["status"] != "취소완료":
                raise ValueError("취소 완료를 확인하지 못했어요.")
            self.store.set_booking(day,"cancelled",order_id)
            row.update(status="cancelled",message="취소완료")
        except CancellationUnavailable as exc:
            self.store.set_booking(day,"confirmed",order_id)
            row.update(status="existing",message=str(exc))
        except Exception:
            pass
        return {"days":[row],"attention":row["status"]!="cancelled"}
