# -*- coding: utf-8 -*-
"""해외(달러) 발주서 소수점(사용자 2026-12-10) — 단가는 센트까지, 송금 회차도 센트 단위. 원화는 그대로.

    MSYS_NO_PATHCONV=1 docker compose run --rm -T --no-deps -e PYTHONPATH=/app -e PYTHONIOENCODING=utf-8 \
        -v ./backend/app:/app/app -v ./scripts:/scripts backend python /scripts/test_po_usd_decimal.py
"""
import sys

from app.purchases import flow, po_xlsx as px
from app.purchases.service import clean_po

res: list[bool] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    res.append(bool(ok))
    print("PASS" if ok else "FAIL", name, detail)


items = clean_po({"header": {}, "items": [{"commodity": "A", "qty": 3, "price": "12.5"}]}, "en")[1]
check(items[0]["price"] == 12.5, "해외 단가 12.5 그대로", str(items[0]["price"]))
items = clean_po({"header": {}, "items": [{"commodity": "A", "qty": 1, "price": "0.125"}]}, "en")[1]
check(items[0]["price"] in (0.12, 0.13), "해외 단가는 센트(둘째 자리)까지", str(items[0]["price"]))
check(px.line_amount({"qty": 3, "price": 12.5}, "USD") == 37.5 and px.total([{"qty": 3, "price": 12.5}, {"qty": 1, "price": 0.25}], "USD") == 37.75,
      "해외 줄 금액·합계 센트 단위")
items = clean_po({"header": {}, "items": [{"commodity": "A", "qty": 2, "price": "15000"}]}, "ko")[1]
check(items[0]["price"] == 15000 and px.line_amount(items[0], "KRW") == 30000, "국내 단가·금액은 그대로")
d = {"region": "overseas", "po": {"no": "PO-X", "total": 9201.5}, "pay_terms": [{"label": "선금", "pct": 50}, {"label": "잔금", "pct": 50}],
     "payments": [], "quote": {}}
amts = [t["amount"] for t in flow.terms(d)]
check(amts == [4600.75, 4600.75] and round(sum(amts), 2) == 9201.5, "해외 송금 회차 센트 단위(예전엔 달러 정수)", str(amts))
d3 = {**d, "po": {"no": "PO-X", "total": 100.0}, "pay_terms": [{"label": "선금", "pct": 33.3}, {"label": "중도금", "pct": 33.3}, {"label": "잔금", "pct": 33.4}]}
amts = [t["amount"] for t in flow.terms(d3)]
check(round(sum(amts), 2) == 100.0 and all(round(a, 2) == a for a in amts), "해외 회차 합 = 발주 금액(마지막 회차 끝전)", str(amts))
# 달러 영업 건 — 결제 조건·세금계산서 회차도 센트 단위(사용자 2026-12-10)
from app.sales_deals import flow as sf
deal = {"pay_case": "terms", "quote": {"currency": "USD", "amount": 3299}, "pay_terms": [{"label": "선금", "pct": 50}, {"label": "잔금", "pct": 50}],
        "payments": [], "tax_invoices": []}
total = sf.supply_total(deal)
amts = [t["amount"] for t in sf.terms(deal)]
check(total == 3299 and amts == [1649.5, 1649.5], "달러 영업 건 결제 회차 센트 단위", f"{total} {amts}")
tax = [r["amount"] for r in sf.tax_invoices(deal)["rows"]]
check(tax == [1649.5, 1649.5], "달러 영업 건 세금계산서 회차 센트 단위", str(tax))
krw = {**deal, "quote": {"currency": "KRW", "amount": 3299}}
check([t["amount"] for t in sf.terms(krw)] == [1649, 1650], "원화 영업 건은 그대로(원 미만 절삭, 끝전은 잔금)", str([t["amount"] for t in sf.terms(krw)]))
print(f"PASS {sum(res)} / FAIL {len(res) - sum(res)}")
sys.exit(0 if all(res) else 1)
