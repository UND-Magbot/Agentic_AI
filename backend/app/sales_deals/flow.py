# -*- coding: utf-8 -*-
"""수주 뒤 진행 순서: 수주 확인 → 거래명세서 발급 → 결제 조건 → (조건대로) 입금 확인·출하.

결제 조건(사용자 2026-10-08 — 고정 3방식 대신): 선금·중도금·잔금을 % 로 직접 적고, 회차마다 시점(자유 글, 기본은 비움 — 예: 발주 시)과
예정 입금일을 둔다. 시점은 기록용이라 출하·입금 확인 순서와는 상관없다.
입금 확인은 회사가 따로 관리하고 화면에서는 회차별 [입금 확인] 버튼으로 확정한다(은행 파일 대조는 쓰지 않음).
출하는 입금 확인과 상관없이 언제든 기록할 수 있고(사용자 2026-10-08), 회차 입금 확인도 순서와 상관없이 누른다.
예정 입금일이 지난 회차는 알림. 금액은 거래명세서를 빼고 모두 공급가액. pay_terms = [{label, pct, when, expected_date}],
입금 기록(payments)은 회차 번호(term)를 단다. pay_case 는 결제 조건을 정했다는 표시('terms' — 예전 after·split·prepay 도 같은 뜻).
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .. import money

VAT_RATE = 0.1
PAY_TOLERANCE = 1_000            # 송금 수수료 등으로 생기는 원 단위 차이까지는 받은 것으로 본다

LABELS = ("선금", "중도금", "잔금", "전액")


def supply_total(d: dict) -> float | None:
    """공급가액 — 견적 품목 합계(물류비·설치 인건비·Total 반영 옵션·NEGO 포함, 부가세 포함 견적이면 ÷1.1).
    거래명세서는 제품 줄만 싣기 때문에(for_statement) 그 공급가액을 쓰면 물류비만큼 빠진다 — 견적 합계가 어디서나 기준
    (사용자 2026-10-22). 견적 없는 옛 건만 명세서 → 옛 계산서 → 출하 금액 합."""
    q = d.get("quote") or {}
    if q.get("amount"):
        return float(money.supply_of(q["amount"])) if q.get("vat_included") else float(q["amount"])
    st = d.get("statement") or {}
    if (st.get("totals") or {}).get("supply"):
        return float(st["totals"]["supply"])
    inv = [i.get("supply") for i in d.get("invoices") or [] if i.get("supply")]      # 견적 없이 옮긴 건 — 옛 계산서 공급가액
    if inv:
        return float(sum(inv))
    ships = [s.get("amount") for s in d.get("shipments") or [] if s.get("amount")]
    return float(sum(ships)) if ships else None


def statement_lines(d: dict) -> list[dict]:
    """지금 견적으로 만든 명세서 품목 값 [{item, qty, unit_price}] — 기본 품목 묶음의 제품 줄만(statement=False 는 빼고),
    부가세 포함 단가로 등록한 건은 공급가(÷1.1, 원 단위). 명세서 초안(service._statement_draft)·견적과 어긋남 알림이 같이 쓴다."""
    q = d.get("quote") or {}
    vat = bool(q.get("vat_included"))
    out = []
    for it in q.get("items") or []:
        if it.get("statement") is False:
            continue
        up = it.get("unit_price")
        if vat and isinstance(up, (int, float)):
            up = money.supply_of(up)
        out.append({"item": it, "qty": it.get("qty"), "unit_price": up})
    return out


def items_supply(items: list[dict]) -> float:
    """명세서 품목 줄의 공급가 합계."""
    return round(sum(float(x.get("qty") or 0) * float(x.get("unit_price") or 0) for x in items or []), 2)


def statement_stale(d: dict, st: dict | None) -> tuple[float, float] | None:
    """발급한 명세서(또는 저장한 초안) 공급가가 지금 견적 기준과 다르면 (명세서, 지금 견적) — 같으면 None(QA 2026-11-16 영업 4:
    출하·명세서 발급 뒤 견적이 바뀌어도 명세서가 예전 금액 그대로였고 알림도 없었다). 견적 품목이 없는 예전 건은 비교하지 않는다."""
    q = d.get("quote") or {}
    if not st or not q.get("items") or (q.get("currency") or "KRW") != "KRW":   # 명세서는 원화 양식 — 달러 견적과는 비교하지 않음
        return None
    now = items_supply(statement_lines(d))
    have = items_supply(st.get("items") or [])
    return (have, now) if abs(have - now) > 1 else None


def expected_total(d: dict) -> float | None:
    """받을 금액 — 공급가액 기준(사용자 2026-10-08: 부가세는 거래명세서에서만)."""
    return supply_total(d)


def pay_tolerance(d: dict) -> float:
    """완납으로 보는 차이 — 원화만 PAY_TOLERANCE, 외화는 1(달러 건에서 $999 덜 받아도 완납되던 문제)."""
    return PAY_TOLERANCE if ((d.get("quote") or {}).get("currency") or "KRW") == "KRW" else 1


def cents(v: float) -> float:
    """달러 금액 — 센트(소수 둘째 자리) 반올림."""
    return round(float(v), 2)


def terms(d: dict) -> list[dict[str, Any]]:
    """결제 조건 회차 + 금액(공급가액 × %, 마지막 회차가 끝전) + 확인 여부. 조건을 안 정했으면 []."""
    if not d.get("pay_case"):
        return []
    total = supply_total(d) or 0
    raw = d.get("pay_terms") or []
    out, used = [], 0
    pays = d.get("payments") or []
    for i, t in enumerate(raw):
        # 원화는 원 미만 절삭(사용자 2026-11-20), 달러는 센트 단위(사용자 2026-12-10 — 예전엔 달러 정수), 마지막 회차가 끝전
        cut = money.won if ((d.get("quote") or {}).get("currency") or "KRW") == "KRW" else cents
        amt = cut(total * (t.get("pct") or 0) / 100) if i < len(raw) - 1 else cut(total - used)
        used += amt
        got = [p for p in pays if p.get("term") == i]
        out.append({"label": t.get("label"), "pct": t.get("pct"), "when": t.get("when") or "", "expected_date": t.get("expected_date"),
                    "index": i, "amount": amt, "confirmed": bool(got), "paid_date": got[-1].get("date") if got else None})
    return out


# ── 세금계산서 회차(사용자 2026-11-20) ────────────────────────────────────────
# 결제 조건과 따로 — 선금·중도금(1·2·… 늘릴 수 있음)·잔금 % (합 100) 로 공급가액을 나누고, 회차마다 발행일을 적어 [확인].
# 처음엔 결제 조건 % 를 그대로 보여 주고(저장 전 초안), 고치거나 처음 [확인]할 때 저장한다.
# 매출일 = 마지막 회차(잔금)까지 모두 확인했을 때 마지막 회차의 발행일(수주일 대신, 사용자 2026-11-20).
TAX_MAX_ROWS = 12


def clean_tax_terms(raw: list[dict]) -> list[dict]:
    """세금계산서 회차 {label, pct} 정리 — 구분 이름, % 는 0 보다 크고 합 100. 잘못되면 ValueError."""
    out = []
    for t in raw or []:
        label = re.sub(r"\s+", " ", str((t or {}).get("label") or "")).strip()[:20]
        try:
            pct = float((t or {}).get("pct"))
        except (TypeError, ValueError):
            pct = 0.0
        if not label:
            raise ValueError("세금계산서 회차마다 구분(선금·중도금·잔금)을 적어 주세요.")
        if not 0 < pct <= 100:
            raise ValueError(f"'{label}' 비율(%)을 0보다 크게 적어 주세요.")
        out.append({"label": label, "pct": round(pct, 4)})
    if not out:
        raise ValueError("세금계산서 회차를 하나 이상 정해 주세요.")
    if len(out) > TAX_MAX_ROWS:
        raise ValueError(f"세금계산서 회차는 {TAX_MAX_ROWS}개까지입니다.")
    if abs(sum(t["pct"] for t in out) - 100) > 1e-6:
        raise ValueError(f"세금계산서 회차 비율의 합이 100% 가 돼야 합니다(지금 {sum(t['pct'] for t in out):g}%).")
    return out


def tax_invoices(d: dict) -> dict[str, Any]:
    """세금계산서 회차 화면 값 — rows[{index, label, pct, amount(공급가액), vat, total, date, confirmed, by, at}],
    saved(저장했는지 — 아니면 결제 조건에서 가져온 초안), done(모두 확인), revenue_date(매출일)."""
    saved = list(d.get("tax_invoices") or [])
    rows = saved or [{"label": t.get("label"), "pct": t.get("pct")} for t in d.get("pay_terms") or [] if t.get("pct")]
    total = supply_total(d) or 0
    krw = ((d.get("quote") or {}).get("currency") or "KRW") == "KRW"
    cut = money.won if krw else cents                   # 달러는 센트 단위(사용자 2026-12-10)
    out, used = [], 0
    for i, t in enumerate(rows):
        last = i == len(rows) - 1
        amt = cut(total * float(t.get("pct") or 0) / 100) if not last else cut(total - used)
        used += amt
        vat = money.vat_of(amt) if krw else 0
        out.append({"index": i, "label": t.get("label"), "pct": t.get("pct"), "amount": amt, "vat": vat, "total": amt + vat,
                    "date": t.get("date"), "confirmed": bool(t.get("confirmed")), "by": t.get("by"), "at": t.get("at")})
    done = bool(saved) and all(r["confirmed"] for r in out)
    return {"rows": out, "saved": bool(saved), "done": done, "revenue_date": out[-1]["date"] if done and out else None}


def revenue_date(d: dict) -> str | None:
    """매출일 — 세금계산서 마지막 회차(잔금)까지 모두 확인했으면 그 마지막 회차 발행일, 아니면 None(사용자 2026-11-20).
    엑셀에서 옮긴 예전 건의 보기 전용 계산서 기록은 매출에 넣지 않는다(사용자 결정)."""
    saved = d.get("tax_invoices") or []
    if not saved or not all(t.get("confirmed") and t.get("date") for t in saved):
        return None
    return saved[-1]["date"]


def paid(d: dict) -> float:
    return float(sum(p.get("amount") or 0 for p in d.get("payments") or []))


def next_due(d: dict) -> float | None:
    """다음에 확인할 회차 금액(아직 확인 안 한 첫 회차)."""
    t = next_term(d)
    return float(t["amount"]) if t else None


def next_term(d: dict) -> dict | None:
    return next((t for t in terms(d) if not t["confirmed"]), None)


def overdue(d: dict, today: dt.date) -> list[dict[str, Any]]:
    """예정 입금일이 지났는데 확인 안 된 회차(사용자 2026-10-08: 팝업·리스트 강조)."""
    out = []
    for t in terms(d):
        due = t.get("expected_date")
        if due and not t["confirmed"] and due < today.isoformat():
            out.append({**t, "days": (today - dt.date.fromisoformat(due)).days})
    return out


def free(d: dict) -> bool:
    """받을 돈이 없는 무상 대여 건(사용자 2026-10-30) — 대여 견적 합계 0원(물류비·설치비도 우리가 부담).
    거래명세서·결제 조건·입금 확인 없이 수주 → 바로 출하, 목록 금액은 '무상'."""
    q = d.get("quote") or {}
    if q.get("biz") != "rental":
        return False
    # [무상 대여 건 등록](대여 제품 목록)으로 만든 건은 표시가 있다(사용자 2026-11-10) — 그 전 건은 합계 0원으로 본다
    return bool((q.get("rental") or {}).get("free")) or (q.get("amount") is not None and float(q["amount"]) == 0)


# 대여 건 상태(대여 제품 목록, 사용자 2026-11-10) — 수주·출하 단계 없이 대여 시작일·반납일로 자동.
# 견적(유상 대여 수주 전) → 대여 예정 → 대여 중(시작일부터) → 회수 중([회수 시작]) → 회수 완료([회수 완료]).
# 반납일이 지났는데 회수 완료 전이면 '반납일 지남'(회수 중이어도).
RENTAL_PHASES = ("견적", "대여 예정", "대여 중", "회수 중", "반납일 지남", "회수 완료")


def rental_phase(d: dict, today: dt.date) -> str:
    rent = (d.get("quote") or {}).get("rental") or {}
    ret = rent.get("return") or {}
    if ret.get("done"):
        return "회수 완료"
    if not free(d) and not d.get("won"):
        return "견적"
    if rent.get("end") and rent["end"] < today.isoformat():
        return "반납일 지남"
    if ret.get("started"):
        return "회수 중"
    return "대여 중" if rent.get("start") and rent["start"] <= today.isoformat() else "대여 예정"


def rental_started(d: dict, today: dt.date) -> bool:
    """대여가 시작됐는지 — 대여 시작일이 지났거나(무상·유상 공통) 예전처럼 출하 기록이 있음. 회수 버튼의 조건."""
    start = ((d.get("quote") or {}).get("rental") or {}).get("start")
    return bool(start and start <= today.isoformat()) or bool(d.get("shipments")) or bool(d.get("shipped_note"))


def steps(d: dict) -> list[dict[str, Any]]:
    """화면의 진행 단계 — [{key, label, done, ready}]. ready = 지금 할 수 있음.
    거래명세서 → 결제 조건 → 출하·회차 입금 확인(서로 순서 없음 — 출하는 입금 확인 없이도, 사용자 2026-10-08).
    무상 대여 건은 출하 하나뿐."""
    if d.get("kind") not in ("quote", "recommend") or not d.get("won") or d.get("dropped"):
        return []
    # 엑셀에서 옮긴 건은 예전 방식으로 이미 처리 중·처리 끝 — 새 절차는 여기서 명세서·결제 조건을 시작한 경우만
    if d.get("imported") and not (d.get("statement") or d.get("pay_case")):
        return []
    shipped = bool(d.get("shipments")) or bool(d.get("shipped_note"))
    if free(d):
        return [{"key": "ship", "label": "납품(출하)", "done": shipped, "ready": not shipped}]
    has_st, has_case = bool(d.get("statement")), bool(d.get("pay_case"))
    out = [{"key": "statement", "label": "거래명세서 발급", "done": has_st, "ready": not has_st},
           {"key": "case", "label": "결제 조건", "done": has_case, "ready": has_st and not has_case},
           {"key": "ship", "label": "납품(출하)", "done": shipped, "ready": has_st and not shipped}]
    out += [{"key": f"pay:{t['index']}", "label": f"{t['label']} {t['pct']:g}% 입금 확인", "done": t["confirmed"],
             "ready": has_case and not t["confirmed"]} for t in terms(d)]
    return out


def _real_date(v: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return False
    try:
        dt.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def clean_terms(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """화면·대화에서 받은 결제 조건 검사 — 구분·%(합 100)·시점(자유 글, 비어도 됨)·예정일. 틀리면 ValueError(무엇이 틀렸는지)."""
    out = []
    for t in raw or []:
        label = str(t.get("label") or "").strip()[:10]
        try:
            pct = float(t.get("pct"))
        except (TypeError, ValueError):
            pct = 0
        due = str(t.get("expected_date") or "").strip() or None
        if due and not _real_date(due):              # 2월 30일 같은 없는 날짜도 거절(검증 DL-071, 2026-10-15)
            raise ValueError("예정 입금일은 날짜로 적어 주세요.")
        if not label or pct <= 0:
            raise ValueError("회차마다 구분(선금·중도금·잔금)·비율(%)을 적어 주세요.")
        when = re.sub(r"\s+", " ", str(t.get("when") or "")).strip()[:30]
        # 소수 셋째 자리까지 — 33.333/33.333/33.334 3분할이 둘째 자리로 잘려 99.99% 로 거절되던 문제(검증 DL-028, 2026-10-15)
        out.append({"label": label, "pct": round(pct, 3), "when": when, "expected_date": due})
    if not out:
        raise ValueError("결제 조건을 한 회차 이상 적어 주세요.")
    if abs(sum(t["pct"] for t in out) - 100) > 0.01:
        raise ValueError(f"비율 합이 100% 가 아닙니다(지금 {sum(t['pct'] for t in out):g}%).")
    return out
