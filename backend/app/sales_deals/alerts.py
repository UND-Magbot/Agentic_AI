"""알림(사용자 2026-12-04) — 사이드바 종·팝업 하나로 모은 영업 알림. 종류:
- overdue(입금 예정일 지남) · undecided(입금일자 협의 필요 — 결제 조건 없음·다음 회차 예정일 빈칸):
  수주했고 완납 전인 건(드랍·무상 대여·출하만 한 건 제외), 영업팀 전원, 해결될 때까지 하루 한 번.
- return_late(대여 반납일 지남 — 회수 완료 전): 영업팀 전원, 하루 한 번. 예전 [대여 제품 목록] 하루 한 번 팝업을 옮김.
- approval(승인 요청 — 받는 관리자로 고른 사람만): 요청마다 한 번(요청한 날). 예전 관리자 승인 요청 팝업을 옮김.
- 사람마다 건·종류별 하루 한 줄(sales_alerts) — [읽음]을 눌러야 사라지고, 해결되지 않았으면 다음 날 다시 뜬다(승인 요청은 한 번).
  해결된 건(입금 확인·예정일 기입·완납·드랍)의 읽지 않은 알림은 저절로 닫힌다(resolved).
- 알림은 사람이 화면을 열 때(목록을 부를 때) 그 사람 몫으로 만든다 — 따로 도는 작업이 없다.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import flow

KINDS = ("overdue", "undecided")            # pay_watch 에서 오는 알림 종류
DAILY = ("overdue", "undecided", "return_late")   # 해결될 때까지 하루 한 번 다시
LIST_MAX = 200                     # 알림 창에 보이는 최근 알림(읽은 것 포함)
SNOOZE = dt.timedelta(days=1)       # 팝업 [×] — 하루 동안 안 띄움(사용자 2026-12-04)


def pay_watch(d: dict, today: dt.date) -> dict[str, Any] | None:
    """리스트 단계 칸 아랫줄·알림 재료 — 다음 입금 회차의 예정일.
    {"state": "due"|"overdue"|"undecided", "label", "date", "days"} · 대상이 아니면 None."""
    if not d.get("won") or d.get("paid_full") or d.get("dropped") or flow.free(d) or d.get("kind") == "shipment_only":
        return None
    ts = flow.terms(d)
    if not ts:
        return {"state": "undecided", "label": None, "date": None, "days": None}
    nt = next((t for t in ts if not t["confirmed"]), None)
    if nt is None:                                    # 회차는 모두 확인했지만 완납 표시 전 — 알릴 것 없음
        return None
    due = nt.get("expected_date")
    if not due:
        return {"state": "undecided", "label": nt.get("label"), "date": None, "days": None}
    late = due < today.isoformat()
    return {"state": "overdue" if late else "due", "label": nt.get("label"), "date": due,
            "days": (today - dt.date.fromisoformat(due)).days if late else None}


def _return_message(row: dict, today: dt.date) -> tuple[str, str]:
    who = row.get("customer") or "고객사 미정"
    no = row.get("display_no") or row.get("deal_no") or ""
    end = ((row.get("quote") or {}).get("rental") or {}).get("end") or ""
    days = (today - dt.date.fromisoformat(end)).days if end else 0
    return (f"{who} — 대여 반납일 지남",
            f"{no} · 반납 예정일 {end}에서 {days}일 지났습니다. 돌려받았으면 [회수 완료]를, 아직이면 고객사에 반납 일정을 확인해 주세요.")


async def _approvals(db: AsyncSession, user_id: int) -> list[dict]:
    """나에게 온 대기 중 승인 요청(받는 관리자로 고른 것) → 알림 재료."""
    from . import approvals as ap

    rs = (await db.execute(text(ap._LIST_SQL + " WHERE a.status = 'pending' AND :me = ANY(a.recipients) ORDER BY a.created_at"),
                           {"me": user_id})).mappings().all()
    out = []
    for r in rs:
        x = ap._row(r, user_id)
        what = {"pay_due_extend": "입금기한 연장"}.get(x["kind"], "승인")
        body = (f"{x['deal_no'] or ''} · {x['requested_by'] or '영업팀'}님이 {what} 승인을 요청했습니다"
                + (f" — {x['term_label']} → {x['requested_due']}" if x.get("requested_due") else "")
                + (f". 사유: {x['reason']}" if x.get("reason") else ".") + " [검토·승인]에서 처리해 주세요.")
        out.append({"deal_id": x["deal_id"], "day": r["created_at"].date(),
                    "title": f"{x['customer'] or '고객사 미정'} — {what} 승인 요청", "body": body})
    return out


def _message(row: dict, w: dict) -> tuple[str, str]:
    who = row.get("customer") or "고객사 미정"
    no = row.get("display_no") or row.get("deal_no") or ""
    if w["state"] == "overdue":
        return (f"{who} — 입금 예정일 지남",
                f"{no} · {w['label'] or '다음 회차'} 입금 예정일 {w['date']}에서 {w['days']}일 지났습니다. 입금을 확인하거나 예정일을 다시 정해 주세요.")
    return (f"{who} — 입금일자 협의 필요!!",
            f"{no} · " + (f"{w['label']} 회차의 입금 예정일이 비어 있습니다." if w["label"] else "결제 조건(입금 회차·예정일)이 없습니다.")
            + " 고객사와 입금일자를 협의해 적어 주세요.")


async def refresh(db: AsyncSession, user_id: int, rows: list[dict], today: dt.date) -> None:
    """이 사람의 오늘 알림을 만들고, 해결된 건의 읽지 않은 알림은 닫는다(커밋은 부르는 쪽).
    rows = service.list_deals(include_free=True) 의 화면 행(flow.pay_watch 포함)."""
    want: dict[tuple[int, str], dict] = {}
    for r in rows:
        w = (r.get("flow") or {}).get("pay_watch")
        if w and w["state"] in KINDS:
            title, body = _message(r, w)
            want[(r["id"], w["state"])] = {"title": title, "body": body, "day": today}
        if r.get("biz") == "rental" and flow.rental_phase(r, today) == "반납일 지남":
            title, body = _return_message(r, today)
            want[(r["id"], "return_late")] = {"title": title, "body": body, "day": today}
    for a in await _approvals(db, user_id):
        want[(a["deal_id"], "approval")] = a
    # 해결된 것(또는 종류가 바뀐 것) — 읽지 않은 알림을 닫는다
    open_rows = (await db.execute(text(
        "SELECT id, deal_id, kind FROM sales_alerts WHERE user_id = :u AND read_at IS NULL"), {"u": user_id})).mappings().all()
    gone = [a["id"] for a in open_rows if (a["deal_id"], a["kind"]) not in want]
    if gone:
        await db.execute(text("UPDATE sales_alerts SET read_at = NOW(), resolved = TRUE WHERE id = ANY(:i)"), {"i": gone})
    for (deal_id, kind), x in want.items():
        # 하루 한 줄 — 오늘 것이 이미 있으면(읽었어도) 그대로. 새로 만들면 지난날의 읽지 않은 같은 알림은 오늘 것으로 바꿔 닫는다.
        # 승인 요청은 요청한 날 한 줄(day) — 읽으면 다시 안 뜬다
        made = (await db.execute(text(
            "INSERT INTO sales_alerts (user_id, deal_id, kind, day, title, body) VALUES (:u, :d, :k, :day, :t, :b) "
            "ON CONFLICT (user_id, deal_id, kind, day) DO NOTHING RETURNING id"),
            {"u": user_id, "d": deal_id, "k": kind, "day": x["day"], "t": x["title"], "b": x["body"]})).scalar()
        if made:
            await db.execute(text(
                "UPDATE sales_alerts SET read_at = NOW(), resolved = TRUE WHERE user_id = :u AND deal_id = :d AND kind = :k "
                "AND read_at IS NULL AND id <> :i"), {"u": user_id, "d": deal_id, "k": kind, "i": made})


async def listing(db: AsyncSession, user_id: int) -> dict:
    """알림 창 — 읽지 않은 것(오래된 순, 팝업) + 최근 읽은 것."""
    rs = (await db.execute(text(
        "SELECT id, deal_id, kind, day, title, body, created_at, read_at, resolved FROM sales_alerts WHERE user_id = :u "
        "ORDER BY (read_at IS NULL) DESC, CASE WHEN read_at IS NULL THEN created_at END ASC, read_at DESC LIMIT :n"),
        {"u": user_id, "n": LIST_MAX})).mappings().all()
    items = [{**dict(r), "day": r["day"].isoformat(), "created_at": r["created_at"].isoformat(),
              "read_at": r["read_at"].isoformat() if r["read_at"] else None} for r in rs]
    snoozed = (await db.execute(text("SELECT until > NOW() FROM sales_alert_snooze WHERE user_id = :u"), {"u": user_id})).scalar()
    return {"unread": sum(1 for x in items if not x["read_at"]), "items": items, "snoozed": bool(snoozed)}


async def snooze(db: AsyncSession, user_id: int) -> None:
    """팝업 [×] — 읽음은 그대로, 지금부터 하루 동안 팝업을 띄우지 않는다(어느 PC 에서든)."""
    await db.execute(text(
        "INSERT INTO sales_alert_snooze (user_id, until) VALUES (:u, NOW() + :d) "
        "ON CONFLICT (user_id) DO UPDATE SET until = EXCLUDED.until"), {"u": user_id, "d": SNOOZE})


async def mark_read(db: AsyncSession, user_id: int, ids: list[int] | None) -> int:
    """[읽음](ids) · [모두 읽음](None) — 내 알림만."""
    if ids is None:
        r = await db.execute(text("UPDATE sales_alerts SET read_at = NOW() WHERE user_id = :u AND read_at IS NULL"), {"u": user_id})
    else:
        r = await db.execute(text("UPDATE sales_alerts SET read_at = NOW() WHERE user_id = :u AND read_at IS NULL AND id = ANY(:i)"),
                             {"u": user_id, "i": ids})
    return r.rowcount or 0
