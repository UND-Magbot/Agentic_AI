# -*- coding: utf-8 -*-
"""입금 알림(사용자 2026-12-04) — 개발 DB 에서 확인(테스트로 만든 알림·건만 지운다).

    MSYS_NO_PATHCONV=1 docker compose run --rm -T --no-deps -e PYTHONPATH=/app -e PYTHONIOENCODING=utf-8 \\
        -v ./backend/app:/app/app -v ./scripts:/scripts backend python /scripts/test_sales_alerts.py

1. pay_watch — 수주·완납 전 건의 다음 회차 예정일: due / overdue(지남) / undecided(결제 조건 없음·예정일 빈칸), 그 밖 None
2. refresh — 사람마다 건·종류별 하루 한 줄, [읽음] 뒤 같은 날엔 다시 안 생기고 다음 날 다시, 해결되면 저절로 닫힘
3. mark_read — 하나·모두
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys

from sqlalchemy import text

from app.database import SessionLocal
from app.sales_deals import alerts as al

assert "agent_ai_dev" in os.environ.get("DATABASE_URL", ""), "개발 DB 에서만 돌린다"
PASS: list[str] = []
FAIL: list[tuple[str, str]] = []
TODAY = dt.date(2026, 12, 4)


def check(ok: bool, label: str, detail: str = "") -> None:
    (PASS.append(label) if ok else FAIL.append((label, detail)))


def deal(**kw) -> dict:
    base = {"won": True, "paid_full": False, "dropped": False, "kind": "quote", "quote": {"amount": 1_100_000, "currency": "KRW"},
            "pay_terms": [], "payments": [], "statement": {}}
    if kw.get("pay_terms"):
        base["pay_case"] = "terms"
    return {**base, **kw}


TERMS = [{"label": "선금", "pct": 50, "expected_date": "2026-11-20"}, {"label": "잔금", "pct": 50, "expected_date": "2026-12-20"}]

# 1. pay_watch
w = al.pay_watch(deal(pay_terms=TERMS), TODAY)
check(w and w["state"] == "overdue" and w["label"] == "선금" and w["days"] == 14, "선금 예정일 지남 → overdue 14일", str(w))
w = al.pay_watch(deal(pay_terms=[{**TERMS[0], "expected_date": "2026-12-10"}, TERMS[1]]), TODAY)
check(w and w["state"] == "due" and w["date"] == "2026-12-10", "예정일 전 → due(날짜만 표시)", str(w))
w = al.pay_watch(deal(pay_terms=[{**TERMS[0], "expected_date": None}, TERMS[1]]), TODAY)
check(w and w["state"] == "undecided" and w["label"] == "선금", "다음 회차 예정일 빈칸 → undecided", str(w))
w = al.pay_watch(deal(), TODAY)
check(w and w["state"] == "undecided" and w["label"] is None, "결제 조건 없음 → undecided", str(w))
check(al.pay_watch(deal(won=None, pay_terms=TERMS), TODAY) is None, "수주 전 → 대상 아님")
check(al.pay_watch(deal(paid_full=True, pay_terms=TERMS), TODAY) is None, "완납 → 대상 아님")
check(al.pay_watch(deal(dropped=True, pay_terms=TERMS), TODAY) is None, "드랍 → 대상 아님")
check(al.pay_watch(deal(kind="shipment_only"), TODAY) is None, "출하만 한 건 → 대상 아님")
free = deal(quote={"amount": 0, "currency": "KRW", "biz": "rental", "rental": {"free": True}})
check(al.pay_watch(free, TODAY) is None, "무상 대여 → 대상 아님")


# 2·3. refresh·mark_read — 개발 DB 의 테스트 건 두 개(가짜 id 로 화면 행만 만들어 넘긴다)
async def main() -> None:
    async with SessionLocal() as db:
        uid = (await db.execute(text("SELECT id FROM users WHERE username = 'cosh'"))).scalar() \
            or (await db.execute(text("SELECT id FROM users ORDER BY id LIMIT 1"))).scalar()
        ids = [r[0] for r in (await db.execute(text("SELECT id FROM sales_deals ORDER BY id LIMIT 2"))).all()]
        await db.execute(text("DELETE FROM sales_alerts WHERE user_id = :u"), {"u": uid})
        await db.commit()

    def rows(states: dict[int, dict | None]) -> list[dict]:
        return [{"id": i, "customer": f"[테스트] 알림 {i}", "display_no": f"T-{i}", "flow": {"pay_watch": w}} for i, w in states.items()]

    late = {"state": "overdue", "label": "선금", "date": "2026-11-20", "days": 14}
    und = {"state": "undecided", "label": None, "date": None, "days": None}
    try:
        async with SessionLocal() as db:
            await al.refresh(db, uid, rows({ids[0]: late, ids[1]: und}), TODAY)
            await db.commit()
            L = await al.listing(db, uid)
            check(L["unread"] == 2, "두 건 알림 생김", str(L["unread"]))
            check(any("협의 필요!!" in x["title"] for x in L["items"]) and any("지남" in x["title"] for x in L["items"]), "제목 — 지남·협의 필요!!")
            await al.refresh(db, uid, rows({ids[0]: late, ids[1]: und}), TODAY)
            await db.commit()
            check((await al.listing(db, uid))["unread"] == 2, "같은 날 다시 불러도 두 줄 그대로")
            one = next(x["id"] for x in L["items"] if x["deal_id"] == ids[0])
            await al.mark_read(db, uid, [one])
            await db.commit()
            await al.refresh(db, uid, rows({ids[0]: late, ids[1]: und}), TODAY)
            await db.commit()
            check((await al.listing(db, uid))["unread"] == 1, "[읽음] 뒤 같은 날엔 다시 안 뜸")
            await al.refresh(db, uid, rows({ids[0]: late, ids[1]: und}), TODAY + dt.timedelta(days=1))
            await db.commit()
            L = await al.listing(db, uid)
            check(L["unread"] == 2, "다음 날 — 읽은 건은 다시, 안 읽은 건은 오늘 것 하나로", str([(x["deal_id"], x["day"], x["read_at"]) for x in L["items"]]))
            await al.refresh(db, uid, rows({ids[0]: late, ids[1]: None}), TODAY + dt.timedelta(days=1))
            await db.commit()
            L = await al.listing(db, uid)
            closed = [x for x in L["items"] if x["deal_id"] == ids[1] and x["resolved"]]
            check(L["unread"] == 1 and closed, "해결된 건(예정일 기입) — 읽지 않은 알림 저절로 닫힘")
            # 팝업 [×] — 읽음은 그대로, 하루 동안 snoozed(사용자 2026-12-04)
            check((await al.listing(db, uid))["snoozed"] is False, "처음엔 팝업 띄움")
            await al.snooze(db, uid)
            await db.commit()
            L = await al.listing(db, uid)
            check(L["snoozed"] is True and L["unread"] == 1, "[×] — 하루 동안 안 띄움, 읽지 않음 그대로")
            await db.execute(text("UPDATE sales_alert_snooze SET until = NOW() - INTERVAL '1 minute' WHERE user_id = :u"), {"u": uid})
            await db.commit()
            check((await al.listing(db, uid))["snoozed"] is False, "하루 지나면 다시 띄움")
            await al.mark_read(db, uid, None)
            await db.commit()
            check((await al.listing(db, uid))["unread"] == 0, "[모두 읽음]")
    finally:
        async with SessionLocal() as db:
            await db.execute(text("DELETE FROM sales_alerts WHERE user_id = :u"), {"u": uid})
            await db.execute(text("DELETE FROM sales_alert_snooze WHERE user_id = :u"), {"u": uid})
            await db.commit()


asyncio.run(main())
for label in PASS:
    print("PASS", label)
for label, detail in FAIL:
    print("FAIL", label, detail[:300])
print(f"PASS {len(PASS)} / FAIL {len(FAIL)}")
sys.exit(1 if FAIL else 0)
