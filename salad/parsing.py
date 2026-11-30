import re
from datetime import date
from urllib.parse import urljoin

BASE = "https://front.cjfreshmeal.co.kr"


def pickup_date(text, today):
    match = re.search(r"(\d{1,2})(?:월\s*|-)(\d{1,2})", text)
    if not match:
        raise ValueError("픽업 날짜를 읽지 못했어요.")
    candidates = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(date(year, int(match[1]), int(match[2])))
        except ValueError:
            pass
    if not candidates:
        raise ValueError("픽업 날짜가 올바르지 않아요.")
    nearest = min(candidates, key=lambda day: abs((day - today).days))
    if abs((nearest - today).days) > 180:
        raise ValueError("픽업 날짜 범위를 확인해 주세요.")
    return nearest.isoformat()


def parse_product(item, today):
    match = re.fullmatch(r"\s*([\d,]+)\s*원\s*", item["price"])
    if not match:
        raise ValueError("상품 가격을 읽지 못했어요.")
    return {"day": pickup_date(item["pickup"], today), "name": item["name"].strip(),
            "price": int(match[1].replace(",", "")), "time": item.get("time"),
            "url": urljoin(BASE, item["url"])}


def parse_order(item, today):
    match = re.fullmatch(r"NO\.([A-Za-z0-9]+)", item["id"].strip())
    if (not match or not item.get("name", "").strip() or not item.get("store", "").strip() or
            item.get("status", "").strip() not in ("신청완료", "접수완료", "메뉴준비완료", "픽업완료", "취소완료")):
        raise ValueError("주문내역 형식이 달라졌어요.")
    return {"day": pickup_date(item["date"], today), "name": item["name"].strip(),
            "order_id": match[1], "status": item["status"].strip()}


def validate_purchase(rows, expected):
    if len(rows) != 1:
        raise ValueError("주문 상품 개수가 달라졌어요.")
    row = rows[0]
    if (row.get("name") != expected["name"] or row.get("day") != expected["day"] or
            row.get("quantity") != 1 or row.get("time") != "11:00" or row.get("price") != 0):
        raise ValueError("주문 상품·날짜·수량·금액이 달라졌어요. 결제를 중단해요.")
