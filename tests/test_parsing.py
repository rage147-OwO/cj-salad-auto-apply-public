import unittest
from datetime import date
from salad.parsing import parse_product, parse_order, pickup_date

class ParsingTests(unittest.TestCase):
    def test_year_is_resolved_near_today(self):
        self.assertEqual(pickup_date('01-04',date(2026,12,31)),'2027-01-04')
        self.assertEqual(pickup_date('12월 31일',date(2027,1,1)),'2026-12-31')
    def test_product_requires_an_explicit_price(self):
        item={'name':'(월) 중식 샐러드','pickup':'11-09 (월) 픽업','price':'0원','url':'/order/menu/34774'}
        value=parse_product(item,date(2026,11,5))
        self.assertEqual((value['day'],value['price']),('2026-11-09',0))
        with self.assertRaises(ValueError):parse_product(item|{'price':''},date(2026,11,5))
    def test_order_uses_pickup_day_and_known_status(self):
        item={'date':'11월 9일(월)','name':'(월) 중식 샐러드','id':'NO.209901010000L0000000','status':'신청완료','store':'테스트 식당 · 0원'}
        order=parse_order(item,date(2026,11,5))
        self.assertEqual(order['day'],'2026-11-09')
        self.assertEqual(order['order_id'],'209901010000L0000000')
        with self.assertRaises(ValueError):parse_order(item|{'date':'알수없음'},date(2026,11,5))

    def test_missing_store_or_name_and_unknown_status_fail_closed(self):
        item={'date':'11월 9일(월)','name':'(월) 중식 샐러드','id':'NO.209901010000L0000000','status':'신청완료','store':'테스트 식당 · 0원'}
        for patch in [{'store':''},{'name':''},{'status':'새상태'}]:
            with self.assertRaises(ValueError):parse_order(item|patch,date(2026,11,5))
    def test_product_does_not_invent_pickup_time(self):
        item={'name':'(월) 중식 샐러드','pickup':'11-09 (월) 픽업','price':'0원','url':'/order/menu/34774'}
        self.assertIsNone(parse_product(item,date(2026,11,5))['time'])

    def test_checkout_rejects_other_free_product_and_wrong_quantity(self):
        from salad.parsing import validate_purchase
        expected={'day':'2026-11-10','name':'(화) 중식 샐러드'}
        row={'day':'2026-11-10','name':'(화) 중식 샐러드','quantity':1,'price':0,'time':'11:00'}
        validate_purchase([row],expected)
        for patch in [{'name':'(화) 조식 샐러드'},{'quantity':2},{'price':100},{'day':'2026-11-11'},{'time':'12:00'}]:
            with self.assertRaises(ValueError):validate_purchase([row|patch],expected)
        with self.assertRaises(ValueError):validate_purchase([row,row],expected)
