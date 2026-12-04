"""영업 건 관리 API (sales_deals/). 한 줄이 한 건 — 견적 → 수주 → 청구(세금계산서·입금) → 출하.

- GET  /v1/sales-deals                          → 리스트(최신 건이 위) + 단계별 개수
- GET  /v1/sales-deals/{id}                     → 한 건 + 변경 이력
- POST /v1/sales-deals                          → 새 견적 건 {customer, owner, quote_date, items[], vat_included, pay_terms_text, note}
- POST /v1/sales-deals/{id}/won                 → 수주 상태 {won: true(수주)|null(미확인), date?} — 못 간 건은 /drop
- POST /v1/sales-deals/{id}/invoices            → 세금계산서 발행 기록 {date, supply, vat?, issuer_note?}
- POST /v1/sales-deals/{id}/payments            → 입금 확인 {date, amount, full, note?}
- POST /v1/sales-deals/{id}/paid-full           → 완납 표시 바꾸기 {full}
- POST /v1/sales-deals/{id}/shipments           → 출하 기록 {date, carrier, tracking, items, receiver, address, purpose} — 입금 확인 없이도
- POST /v1/sales-deals/delete                   → 리스트에서 체크한 건들 삭제 {ids} — 지운 건은 sales_deal_trash 에 보관
- POST /v1/sales-deals/{id}/remove              → 잘못 넣은 계산서·입금·출하·발주서 한 줄 삭제 {kind, index}
- POST /v1/sales-deals/{id}/po                  → 발주서 파일 첨부(multipart file) — 수주 미확인이면 수주로
- GET  /v1/sales-deals/{id}/po/{index}          → 발주서 파일 보기·내려받기
- POST /v1/sales-deals/{id}/quote-upload        → 밖에서 고친 견적서(엑셀·PDF) 올리기 → AI 가 품목을 읽어 돌려줌
- POST /v1/sales-deals/{id}/quote-upload/confirm → 확인한 품목으로 발행 {upload, initials, items} — 새 발행번호
- POST /v1/sales-deals/{id}/review              → 이관 확인 완료/되돌리기 {done}
- GET  /v1/sales-deals/photos/{name}            → 이관한 출하 사진(줄인 사본)
수주 뒤 진행(사용자 2026-10-07 — sales_deals/flow.py): 거래명세서 발급 → 결제 방식 → 입금 확인(은행 거래내역) → 출하(제품별 사진)
- GET  /v1/sales-deals/{id}/statement/draft      → 거래명세서 발급 창에 채울 값(견적 품목·기억한 공급받는자)
- POST /v1/sales-deals/{id}/statement            → 거래명세서 발급 {initials, date, buyer, items} — 발급마다 새 번호 TS-{이니셜}{발행일}-NN
- GET  /v1/sales-deals/{id}/statement/file?fmt=pdf|xlsx → 거래명세서 내려받기
- POST /v1/sales-deals/{id}/ship-photos          → 출하 사진 한 장 올리기(multipart) → {id}
- GET  /v1/sales-deals/{id}/ship-photos/{pid}    → 출하 사진 보기
제품 S/N·A/S(사용자 2026-10-19 — sales_deals/units.py): 부품별 S/N 을 출하 기록 작성 때 수주 판 품목 줄마다 등록(2026-10-23), 출하 전 필수
- GET  /v1/sales-deals/{id}/units?quote_id&revision → 판 하나의 S/N 등록 화면 값
- POST /v1/sales-deals/{id}/units                → 판 하나의 S/N 저장 {quote_id, revision, lines:[{line_no, units:[…]}], partial?}(partial = 보낸 줄만)
- GET  /v1/sales-deals/units/search?q=           → 시리얼·부품·고객사로 찾기 / GET /units/{unit_id} → 한 개 + A/S 이력
- GET/POST /v1/sales-deals/as-cases[/{case_id}]  → A/S 기록 목록·접수·고치기 (유상 A/S 견적은 프로그램 밖 수기 — 기록만)
- POST /v1/sales-deals/as-cases/batch  → 한 접수서로 여러 시리얼 접수(시리얼마다 한 건)
- GET/POST /v1/sales-deals/warranty-policies     → 무상 기간 기본값(제품마다) — 바꾸기는 관리자
출하 받는 사람 연락처·주소가 들어 있어 영업(또는 전체) 부서 사용자만 쓸 수 있다.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.parse
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from .api_auth import get_current_user
from .database import get_db
from .models import User, UserDomain, UserRole
from .sales_deals import service as svc
from .sales_deals import units
from .sales_deals.quote_upload import UploadConfirmIn as QuoteUploadConfirm
from .user_profile import get_profile
from .storage import get_object_stream, put_object, remove_object

# 재무팀은 기술영업을 조회만(사용자 2026-11-24) — GET 은 require_sales_read 로 열고, 그 밖(POST 등)은 이 규칙이 모두 막는다.
# 기술영업 API 네 곳(영업 건·구매 건·재고·제품 추천/견적서)의 router 에 같이 건다.
READONLY_MSG = "재무팀 계정은 기술영업을 조회만 할 수 있습니다. 고치기·발행·확인은 영업팀에 요청해 주세요."


def is_sales_readonly(user: User) -> bool:
    """기술영업 조회 전용 계정 — 재무팀(최고 관리자 제외)."""
    return user.role != UserRole.superadmin and user.domain == UserDomain.finance


def deny_readonly_write(request: Request, user: User = Depends(get_current_user)) -> None:
    if request.method not in ("GET", "HEAD", "OPTIONS") and is_sales_readonly(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=READONLY_MSG)


router = APIRouter(prefix="/v1/sales-deals", tags=["SalesDeals"], dependencies=[Depends(deny_readonly_write)])

PHOTO_DIR = Path(__file__).resolve().parent / "sales_deals" / "data" / "photos"
PHOTO_NAME = re.compile(r"^ship_r\d+_\d+\.jpg$")
MONEY_MAX = 100_000_000_000  # 1,000억 — 오타(0 몇 개 더) 방지
PO_MAX_BYTES = 20 * 1024 * 1024
# 발주서로 오는 형식만 — MIME 은 브라우저가 보낸 값 대신 확장자로 정한다
PO_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".xls": "application/vnd.ms-excel", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".doc": "application/msword", ".hwp": "application/x-hwp", ".hwpx": "application/haansofthwpx"}
PO_INLINE = {"application/pdf", "image/png", "image/jpeg", "image/webp"}   # 브라우저에서 바로 볼 수 있는 형식
# 확장자별 파일 첫머리 — 이름만 .pdf 로 바꾼 실행 파일이 통과하던 문제(검증 DL-010, 2026-10-15)
_ZIP, _OLE = (b"PK\x03\x04",), (b"\xd0\xcf\x11\xe0",)
PO_MAGIC = {".pdf": (b"%PDF",), ".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
            ".webp": (b"RIFF",), ".xlsx": _ZIP, ".docx": _ZIP, ".hwpx": _ZIP, ".xls": _OLE, ".doc": _OLE, ".hwp": _OLE}


def require_sales(user: User = Depends(get_current_user)) -> User:
    if user.role == UserRole.superadmin or user.domain in (UserDomain.sales, UserDomain.all):
        return user
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                        detail=READONLY_MSG if is_sales_readonly(user) else "영업부만 볼 수 있습니다.")


def require_sales_read(user: User = Depends(get_current_user)) -> User:
    """기술영업 조회 — 영업부·전체 권한 + 재무팀(조회 전용, 사용자 2026-11-24)."""
    if user.role == UserRole.superadmin or user.domain in (UserDomain.sales, UserDomain.all, UserDomain.finance):
        return user
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="영업부·재무팀만 볼 수 있습니다.")


def _check_total(items: list) -> None:
    """품목 합계(단가×수량)도 1,000억까지 — 칸마다 상한만 보면 단가×수량으로 넘었다(검증 DL-004, 2026-10-15)."""
    if abs(sum((it.unit_price or 0) * (it.qty or 0) for it in items)) > MONEY_MAX:
        raise ValueError("품목 합계가 1,000억을 넘습니다 — 단가·수량을 확인해 주세요.")


class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=500)
    unit_price: float | None = Field(default=None, ge=0, le=MONEY_MAX)
    qty: float | None = Field(default=None, gt=0, le=1_000_000)


class RentalIn(BaseModel):
    """대여 건 조건(사용자 2026-10-22) — [제품 대여 관리]의 [+ 새 건 등록]."""
    months: int = Field(ge=1, le=600)
    start: dt.date | None = None


class DealIn(BaseModel):
    customer: str = Field(min_length=1, max_length=200)
    contact: str | None = Field(default=None, max_length=200)
    owner: str | None = Field(default=None, max_length=50)
    title: str | None = Field(default=None, max_length=200)
    quote_date: dt.date
    items: list[ItemIn] = Field(min_length=1, max_length=50)
    vat_included: bool = False
    currency: Literal["KRW", "USD"] = "KRW"
    pay_terms_text: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=2000)
    rental: RentalIn | None = None      # 있으면 대여 건(대여 관리 탭), 없으면 판매 건

    @model_validator(mode="after")
    def _total(self) -> "DealIn":
        _check_total(self.items)
        return self


class SkeletonIn(BaseModel):
    """[+ 새 건 등록] — 품목 없이 뼈대만(사용자 2026-11-18). 견적서는 상세의 [견적서 수기 작성]으로."""
    customer: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    contact: str | None = Field(default=None, max_length=200)
    owner: str | None = Field(default=None, max_length=50)
    note: str | None = Field(default=None, max_length=2000)


class InfoIn(BaseModel):
    customer: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)


class WonIn(BaseModel):
    won: bool | None
    date: dt.date | None = None
    # 수주할 견적서 판(사용자 2026-10-13, 영업팀 요청 15번) — 비우면 지금(최근) 견적 그대로
    quote_id: int | None = None
    revision: int | None = Field(default=None, ge=0)


class InvoiceIn(BaseModel):
    date: dt.date
    supply: float = Field(gt=0, le=MONEY_MAX)
    vat: float | None = Field(default=None, ge=0, le=MONEY_MAX)
    issuer_note: str | None = Field(default=None, max_length=200)


class PaymentIn(BaseModel):
    date: dt.date
    amount: float = Field(gt=0, le=MONEY_MAX)
    full: bool = False
    note: str | None = Field(default=None, max_length=300)


class PaidFullIn(BaseModel):
    full: bool


class ShipLineIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    qty: float | None = Field(default=None, ge=0, le=1_000_000)
    qty_text: str | None = Field(default=None, max_length=30)      # 세트로 묶어 보낼 때 '1 SET'(예전 출하 시트 표기)
    photos: list[str] = Field(default_factory=list, max_length=20)
    # 수주 판의 몇 번째 품목 줄인지(사용자 2026-10-23) — 이 줄의 S/N 을 출하 수량만큼 등록했는지 서버가 확인한다
    line_no: int | None = Field(default=None, ge=0, le=500)


class ShipmentIn(BaseModel):
    date: dt.date
    carrier: str | None = Field(default=None, max_length=50)
    tracking: str | None = Field(default=None, max_length=300)
    items: str | None = Field(default=None, max_length=1000)
    qty_text: str | None = Field(default=None, max_length=50)
    receiver: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=300)
    purpose: Literal["판매", "개발", "샘플", "기타"] = "판매"
    force: bool = False
    lines: list[ShipLineIn] = Field(default_factory=list, max_length=500)    # 제품별 출하 줄(사진 포함)
    # 이 출하로 나가는 제품 시리얼(product_units.id, 사용자 2026-10-19) — 없으면 수주 판에서 아직 안 나간 것 전부
    unit_ids: list[int] | None = Field(default=None, max_length=500)
    # S/N 을 다 적지 않았어도 출하(사용자 2026-11-20 — 막지 않고 '그래도 완료할까요?'를 확인한 뒤 True 로 다시 보냄)
    serials_ok: bool = False


class OrderItemIn(BaseModel):
    name: str = Field(default="", max_length=80)
    spec: str = Field(default="", max_length=80)
    qty: float | None = Field(default=None, ge=0, le=1_000_000)
    unit_price: float | None = Field(default=None, ge=-MONEY_MAX, le=MONEY_MAX)   # 음수 = NEGO(할인) 줄(사용자 2026-10-13)
    note: str = Field(default="", max_length=60)
    unit: str = Field(default="", max_length=10)


class StatementItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    spec: str = Field(default="", max_length=80)
    qty: float = Field(gt=0, le=1_000_000)
    unit_price: float = Field(ge=-MONEY_MAX, le=MONEY_MAX)  # 음수 = 견적서 NEGO(할인) 줄(사용자 2026-10-13)
    note: str = Field(default="", max_length=60)
    unit: str = Field(default="", max_length=10)            # 'SET' — 세트로 묶어서 발급할 때(수량 칸에 '1 SET')


class StatementBuyerIn(BaseModel):
    reg_no: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=200)
    ceo: str = Field(default="", max_length=50)
    address: str = Field(min_length=1, max_length=200)


class StatementIn(BaseModel):
    initials: str = Field(default="", max_length=4)      # 발행자 이니셜(기본 = 로그인 계정, 폼에서 고침) — 번호는 서버가 매긴다
    date: dt.date
    buyer: StatementBuyerIn
    items: list[StatementItemIn] = Field(min_length=1, max_length=500)   # 30줄 넘으면 여러 장(statement_xlsx, 2026-11-09)
    parts: list[OrderItemIn] = Field(default_factory=list, max_length=500)   # 세트로 묶었을 때 원래 품목(참고·되돌리기용)

    @model_validator(mode="after")
    def _total(self) -> "StatementIn":
        _check_total(self.items)
        return self


# 줄 번호로 고치는 요청에 함께 보내는 '화면에서 본 그 줄'(검증 2026-10-26 — 여러 명이 같이 쓸 때 엉뚱한 줄이 바뀌지 않게)
Expect = dict[str, Any] | None


class RemoveIn(BaseModel):
    kind: Literal["invoices", "payments", "shipments", "po_files"]
    index: int = Field(ge=0)
    expect: Expect = None


class ReviewIn(BaseModel):
    done: bool = True


class DeleteIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=svc.DELETE_MAX)


class CodedHTTPException(HTTPException):
    """막힘 문구(detail)에 code 를 같이 — 영업 건 상세가 팝업으로 알리고 해결할 곳으로 이어 준다(사용자 2026-11-17).
    응답 = {"detail": 문구, "code": 코드}(main.py 처리기). detail 은 문자열 그대로라 문구만 읽는 다른 화면도 그대로 동작."""

    def __init__(self, status_code: int, detail: str, code: str) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code


def _fail(e: svc.DealError) -> HTTPException:
    if getattr(e, "code", None):
        return CodedHTTPException(e.status, str(e), e.code)
    return HTTPException(status_code=e.status, detail=str(e))


def is_admin(user: User) -> bool:
    """영업 관리자(도메인 관리자)·최고 관리자 — 삭제·되돌리기·취소처럼 기록을 지우는 일은 이들만(사용자 2026-10-08)."""
    return user.role in (UserRole.superadmin, UserRole.domain_admin) and not is_sales_readonly(user)   # 재무팀 관리자는 기술영업에선 조회만


def require_admin(user: User = Depends(require_sales)) -> User:
    if is_admin(user):
        return user
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="관리자만 할 수 있습니다.")


class DueExtendIn(BaseModel):
    """입금 예정일 연장 — 관리자는 바로(extend), 일반 직원은 받을 관리자를 골라 요청(request)."""
    index: int = Field(ge=0, le=10)
    date: dt.date
    reason: str = Field(default="", max_length=500)
    recipients: list[int] = Field(default_factory=list, max_length=20)
    expect: Expect = None


class DecideIn(BaseModel):
    approve: bool
    date: dt.date | None = None                 # 승인 때 고친 날짜(비우면 요청한 날짜)
    note: str = Field(default="", max_length=500)


class AlertReadIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=500)   # 비우면(None) 모두 읽음


@router.get("/alerts")
async def alert_list(user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """알림(사용자 2026-12-04) — 입금 예정일 지남·입금일자 협의 필요·대여 반납일 지남(영업팀 전원)·승인 요청(받는 관리자).
    부를 때 오늘 몫을 만들고(해결된 건은 닫고) 목록을 준다."""
    from .sales_deals import alerts as al

    today = svc.kst_today()
    data = await svc.list_deals(db, today, include_free=True)      # 무상 대여도 반납일 알림
    await al.refresh(db, user.id, data["rows"], today)
    await db.commit()
    return await al.listing(db, user.id)


@router.post("/alerts/read")
async def alert_read(body: AlertReadIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """[읽음](ids) · [모두 읽음](ids 없음)."""
    from .sales_deals import alerts as al

    n = await al.mark_read(db, user.id, body.ids)
    await db.commit()
    return {"read": n, **await al.listing(db, user.id)}


@router.post("/alerts/snooze")
async def alert_snooze(user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """팝업 [×] — 하루 동안 팝업 안 띄움(읽음은 그대로)."""
    from .sales_deals import alerts as al

    await al.snooze(db, user.id)
    await db.commit()
    return await al.listing(db, user.id)


@router.get("/approvals/admins")
async def approval_admins(_: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    """연장 요청을 받을 수 있는 관리자 목록(요청 창의 체크 목록)."""
    from .sales_deals import approvals as ap

    return {"admins": await ap.admins(db)}


@router.get("/approvals/count")
async def approval_count(user: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    """나에게 온 대기 요청 수 — [검토·승인] 탭 빨간 숫자. 관리자가 아니면 0."""
    from .sales_deals import approvals as ap

    if not is_admin(user):
        return {"admin": False, "pending": 0, "me": user.id, "items": []}
    # items = 나에게 온 대기 요청 요약 — 관리자 화면 팝업이 아직 안 본 요청을 한 번 띄운다
    return {"admin": True, "pending": await ap.pending_count(db, user.id), "me": user.id, "items": await ap.pending_brief(db, user.id)}


class SeenIn(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=100)


@router.post("/approvals/seen")
async def approval_seen(body: SeenIn, user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)) -> dict:
    """승인 요청 팝업을 봤음 — 다음부터 이 요청은 팝업에 안 뜬다(DB 기록, 사용자 2026-10-13)."""
    from .sales_deals import approvals as ap

    return {"marked": await ap.mark_alerted(db, user.id, body.ids)}


@router.get("/approvals")
async def approval_list(user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)) -> dict:
    """[검토·승인 > 승인 요청] — 대기 중(나에게 온 것 먼저) + 최근 처리 내역. 관리자만."""
    from .sales_deals import approvals as ap

    return await ap.list_requests(db, user.id)


@router.post("/approvals/{request_id}/decide")
async def approval_decide(request_id: int, body: DecideIn, user: User = Depends(require_admin),
                          db: AsyncSession = Depends(get_db)) -> dict:
    """승인(날짜 조정 가능)·거절(사유) — 승인하면 그 회차 입금 예정일이 바로 바뀐다."""
    from .sales_deals import approvals as ap

    try:
        await ap.decide(db, request_id, user.id, body.approve, body.date, body.note)
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    return await ap.list_requests(db, user.id)


@router.get("")
async def list_deals(biz: Literal["sale", "rental"] | None = None, user: User = Depends(require_sales_read),
                     db: AsyncSession = Depends(get_db)) -> dict:
    # me.admin — 화면이 관리자 전용 버튼(삭제·되돌리기·취소)을 숨기는 데 쓴다(실제 막는 것은 각 API)
    # biz — 제품 영업 건 관리 / 제품 대여 관리 탭(사용자 2026-10-22)
    return {**await svc.list_deals(db, svc.kst_today(), biz), "me": {"admin": is_admin(user), "name": user.alias or user.username}}


@router.get("/export")
async def export_deals(_: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)):
    """제품 영업 건 관리 리스트 전체 → 엑셀(사용자 2026-10-08). 금액은 공급가액."""
    from fastapi.responses import Response

    from .sales_deals import export

    data = export.build_xlsx(await svc.list_deals(db, svc.kst_today()))
    name = f"제품영업건_{svc.kst_today():%Y%m%d}.xlsx"
    return Response(content=data, media_type=PO_TYPES[".xlsx"], headers={
        "Content-Disposition": f"attachment; filename=\"deals.xlsx\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}",
        "Cache-Control": "private, no-store"})


@router.get("/revenue-export")
async def revenue_export(year: int, unit: Literal["year", "quarter", "month"] = "month", value: int | None = None,
                         _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)):
    """매출 내역 엑셀(사용자 2026-11-20, 재무 연계) — 잔금 세금계산서 발행일 기준, 연도별·분기별·월별."""
    from fastapi.responses import Response

    from .sales_deals import revenue_xlsx as rx

    rows = (await svc.list_deals(db, svc.kst_today()))["rows"]     # 영업 건 관리 위 분기별 매출액과 같은 건들(판매·유상 대여, 무상 대여 제외)
    try:
        title, data = rx.build_xlsx(rows, year, unit, value)
    except rx.RevenueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    name = f"매출내역_{title.replace(' ', '')}.xlsx"
    return Response(content=data, media_type=PO_TYPES[".xlsx"], headers={
        "Content-Disposition": f"attachment; filename=\"revenue.xlsx\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}",
        "Cache-Control": "private, no-store"})


class InitialsIn(BaseModel):
    name: str | None = Field(default=None, max_length=50)          # 없으면 로그인한 사람(제품 추천 확정의 담당자와 같게)
    initials: str = Field(min_length=2, max_length=4)


@router.get("/initials")
async def list_initials(_: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    from sqlalchemy import text

    rs = (await db.execute(text("SELECT name, initials FROM sales_initials ORDER BY name"))).mappings().all()
    return {"items": [dict(r) for r in rs]}


@router.post("/initials")
async def set_initials(body: InitialsIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """담당자 건 번호 이니셜 — 처음 정하는 것은 누구나, 이미 있는 이니셜을 바꾸는 것은 관리자만."""
    try:
        await svc.set_initials(db, (body.name or "").strip() or user.alias or user.username, body.initials, overwrite=is_admin(user))
    except svc.DealError as e:
        raise _fail(e) from e
    return await list_initials(user, db)


@router.get("/photos/{name}")
async def photo(name: str, _: User = Depends(require_sales_read)) -> FileResponse:
    path = PHOTO_DIR / name
    if not PHOTO_NAME.match(name) or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="사진을 찾을 수 없습니다.")
    return FileResponse(path, media_type="image/jpeg")


@router.post("/delete")
async def delete_deals(body: DeleteIn, user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)) -> dict:
    """리스트에서 체크한 건들 삭제 — 지운 건은 sales_deal_trash 에 보관(되살릴 수 있게)."""
    try:
        nos = await svc.delete_deals(db, body.ids, user.id)
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    return {"deleted": len(nos), "deal_nos": nos}


# ── 제품 시리얼·A/S(사용자 2026-10-19) — '/{deal_id}' 보다 먼저 둔다(units·as-cases 가 건 번호로 읽히지 않게) ──

class UnitIn(BaseModel):
    id: int | None = None
    part_name: str = Field(default="", max_length=120)
    serial: str = Field(default="", max_length=80)              # 제조사 S/N
    und_serial: str = Field(default="", max_length=80)          # UND S/N(사용자 2026-11-18 — 두 줄 함께)
    photos: list[str] = Field(default_factory=list, max_length=200)   # S/N 사진(ship-photos 로 올린 이름)
    item_photos: list[str] = Field(default_factory=list, max_length=200)   # 낱개 품목 사진(사용자 2026-11-19)
    maker: str = Field(default="UND", max_length=40)
    purpose: str = Field(default="S", max_length=12)   # 상태 이니셜(units.UNIT_STATES)
    warranty_months: int | None = Field(default=None, ge=0, le=120)
    note: str = Field(default="", max_length=300)


class UnitLineIn(BaseModel):
    line_no: int = Field(ge=0, le=500)
    units: list[UnitIn] = Field(default_factory=list, max_length=500)


class UnitsIn(BaseModel):
    quote_id: int
    revision: int = Field(ge=0, le=1000)
    lines: list[UnitLineIn] = Field(default_factory=list, max_length=500)
    # 출하 기록의 품목 줄마다 [S/N 등록](사용자 2026-10-23) — 보낸 줄만 바꾸고 다른 줄은 그대로
    partial: bool = False
    # 이미 남긴 출하 기록에 S/N 등록(사용자 2026-10-23) — 그 출하 번호(0부터). 보낸 줄의 안 묶인 S/N 을 그 출하로 묶는다
    shipment_index: int | None = Field(default=None, ge=0, le=500)
    shipment_expect: Expect = None
    # 재고(판매용·자체 개발용 입고) 제품과 같은 S/N 을 이 건으로 가져오기(사용자 2026-11-20) — 처음엔 False 로 보내 STOCK_MATCH 를 받고,
    # 화면이 '판매하시겠습니까?/대여하시겠습니까?'를 확인하면 True 로 다시 보낸다
    take_stock: bool = False


class CaseIn(BaseModel):
    received_on: dt.date | None = None
    symptom: str | None = Field(default=None, max_length=1000)
    cause: Literal["확인 중", "제품 결함", "고객 과실", "기타"] | None = None
    charge: Literal["미정", "무상", "유상"] | None = None
    status: Literal["접수", "진행 중", "완료"] | None = None
    action: str | None = Field(default=None, max_length=1000)
    closed_on: dt.date | None = None
    note: str | None = Field(default=None, max_length=300)
    # A/S 접수서(사용자 2026-10-19) — 고객사(비우면 시리얼의 고객사)·고객 담당자(이름·연락처)·사진(/as-photos 로 올린 id)
    customer: str | None = Field(default=None, max_length=100)
    contact: str | None = Field(default=None, max_length=200)
    photos: list[str] | None = Field(default=None, max_length=10)
    # A/S 금액(원, 사용자 2026-10-30) — 영업이 수기로 적는다. null = 비움
    amount: int | None = Field(default=None, ge=0, le=100_000_000_000)


class CaseNewIn(CaseIn):
    unit_id: int


class CaseBatchIn(CaseIn):
    """한 접수서로 여러 시리얼(영업 건 상세 [A/S 접수], 사용자 2026-10-22)"""
    unit_ids: list[int] = Field(min_length=1, max_length=50)


class PolicyIn(BaseModel):
    keyword: str = Field(default="", max_length=60)
    months: int | None = Field(default=None, ge=0, le=120)
    note: str = Field(default="", max_length=300)


class PoliciesIn(BaseModel):
    rows: list[PolicyIn] = Field(default_factory=list, max_length=200)


async def _units_call(db: AsyncSession, coro):
    try:
        return await coro
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e


async def _checked(db: AsyncSession, deal_id: int, kind: str, index: int | None, expect: Expect, coro):
    """줄 번호 요청 — 그 줄이 화면에서 본 것과 같을 때만 coro 를 실행(svc.check_entry)."""
    try:
        if index is not None:
            await svc.check_entry(db, deal_id, kind, index, expect)
    except BaseException:
        coro.close()
        raise
    return await coro


UNIT_LIST_MAX, CASE_LIST_MAX = 50, 200


@router.get("/rental-units")
async def rental_units(_: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    """[대여 제품 목록] 탭(사용자 2026-10-30) — 대여 건의 제품 한 줄씩: 제품·S/N·상태 코드·고객사·담당자·대여 기간·반납일. 금액 없음."""
    from .sales_deals import rental_query
    return await rental_query.rental_units(db, svc.kst_today())


@router.get("/rental-deals")
async def rental_deals(_: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    """[대여 제품 목록] 탭(사용자 2026-11-10) — 대여 건(유상·무상) 한 줄씩, 상태는 대여 시작일·반납일로 자동. 금액 없음."""
    from .sales_deals import rental_deals as rd
    return await rd.rental_list(db, svc.kst_today())


@router.get("/rental-products")
async def rental_products(_: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    """[대여 제품 목록] 탭(사용자 2026-11-10) — 대여 건(유상·무상)의 제품을 품목 줄마다 한 줄씩. 금액 없음."""
    from .sales_deals import rental_deals as rd
    return await rd.rental_products(db, svc.kst_today())


@router.get("/units/search")
async def search_units(q: str = "", _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    # 보이는 수보다 많으면 more = True — 화면이 '최근 N개만'이라고 알린다(검증 2026-10-26: 말없이 잘리던 일)
    items = await units.search_units(db, q, svc.kst_today(), limit=UNIT_LIST_MAX + 1)
    return {"items": items[:UNIT_LIST_MAX], "more": len(items) > UNIT_LIST_MAX}


@router.get("/units/{unit_id}")
async def unit_detail(unit_id: int, _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    return await _units_call(db, units.unit_detail(db, unit_id, svc.kst_today()))


@router.get("/as-cases")
async def list_cases(case_status: Literal["접수", "진행 중", "완료"] | None = None, user: User = Depends(require_sales_read),
                     db: AsyncSession = Depends(get_db)) -> dict:
    # admin — 화면이 [삭제]를 관리자에게만 보인다(실제 막는 것은 /as-cases/delete)
    items = await units.list_cases(db, status=case_status, limit=CASE_LIST_MAX + 1)
    return {"items": items[:CASE_LIST_MAX], "more": len(items) > CASE_LIST_MAX, "admin": is_admin(user)}


@router.post("/as-cases/delete")
async def delete_cases(body: DeleteIn, user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)) -> dict:
    """A/S 기록 지우기(관리자, 사용자 2026-10-22) — 보관함으로 옮긴다. 시리얼은 지우지 않는다."""
    return {"deleted": await _units_call(db, units.delete_cases(db, body.ids, user.id))}


@router.post("/as-cases", status_code=status.HTTP_201_CREATED)
async def create_case(body: CaseNewIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    p = body.model_dump(exclude_unset=True)
    return await _units_call(db, units.create_case(db, user.id, p.pop("unit_id"), p))


@router.post("/as-cases/batch", status_code=status.HTTP_201_CREATED)
async def create_cases(body: CaseBatchIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    p = body.model_dump(exclude_unset=True)
    return {"items": await _units_call(db, units.create_cases(db, user.id, p.pop("unit_ids"), p))}


@router.post("/as-cases/{case_id}")
async def update_case(case_id: int, body: CaseIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    return await _units_call(db, units.update_case(db, user.id, case_id, body.model_dump(exclude_unset=True)))


@router.get("/warranty-policies")
async def get_policies(user: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    return {"rows": await units.policies(db), "can_edit": is_admin(user)}


@router.post("/warranty-policies")
async def set_policies(body: PoliciesIn, user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)) -> dict:
    rows = await _units_call(db, units.save_policies(db, user.id, [r.model_dump() for r in body.rows]))
    return {"rows": rows, "can_edit": True}


@router.post("/as-photos")
async def upload_as_photo(file: UploadFile = File(...), _: User = Depends(require_sales)) -> dict:
    """A/S 접수서 사진 한 장 — 저장소에 올리고 id 를 돌려준다(접수·고치기 때 photos 에 넣는다)."""
    ext = PurePosixPath(file.filename or "").suffix.lower()
    if ext not in SHIP_PHOTO_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="사진은 JPG·PNG·WEBP 만 올릴 수 있습니다.")
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    if not 0 < size <= SHIP_PHOTO_MAX:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="사진은 15MB 까지 올릴 수 있습니다.")
    pid = f"{uuid.uuid4().hex}{ext}"
    try:
        put_object(key=f"as-cases/{pid}", data=file.file, length=size, mime=SHIP_PHOTO_TYPES[ext])
    except Exception as e:  # pragma: no cover — 저장소 장애
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="사진 저장에 실패했습니다. 잠시 뒤 다시 시도해 주세요.") from e
    return {"id": pid}


@router.get("/as-photos/{pid}")
async def as_photo(pid: str, _: User = Depends(require_sales_read)) -> StreamingResponse:
    if not units.AS_PHOTO_ID.match(pid):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="사진을 찾을 수 없습니다.")
    try:
        obj = get_object_stream(f"as-cases/{pid}")
    except Exception as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="사진을 찾을 수 없습니다.") from e

    def stream():
        try:
            yield from obj.stream(amt=64 * 1024)
        finally:
            obj.close()
            obj.release_conn()
    return StreamingResponse(stream(), media_type=SHIP_PHOTO_TYPES["." + pid.rsplit(".", 1)[1]],
                             headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.get("/{deal_id}/units")
async def get_units(deal_id: int, quote_id: int, revision: int, _: User = Depends(require_sales_read),
                    db: AsyncSession = Depends(get_db)) -> dict:
    return await _units_call(db, units.issue_units(db, deal_id, quote_id, revision))


@router.post("/{deal_id}/units")
async def save_units(deal_id: int, body: UnitsIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    return await _units_call(db, _checked(db, deal_id, "shipments", body.shipment_index, body.shipment_expect,
                                          units.save_units(db, deal_id, user.id, body.quote_id, body.revision,
                                                           [ln.model_dump() for ln in body.lines], partial=body.partial,
                                                           shipment_index=body.shipment_index, take_stock=body.take_stock)))


@router.get("/{deal_id}/rental")
async def rental_detail(deal_id: int, _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    """대여 건 상세 — 발행한 견적서 판의 제품 목록, 품목 줄마다 등록한 S/N 과 견적서 Remark 에서 읽은 S/N(사용자 2026-11-10)."""
    from .sales_deals import rental_deals as rd
    return await _units_call(db, rd.rental_detail(db, deal_id, svc.kst_today()))


@router.post("/{deal_id}/rental/serials")
async def rental_load_serials(deal_id: int, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """[S/N 불러오기] — 견적서 Remark 의 'S/N: …'을 품목 줄의 빈 S/N 칸에. 짝짓기 어려운 것은 비워 두고 알린다."""
    from .sales_deals import rental_deals as rd
    return await _units_call(db, rd.load_serials(db, deal_id, user.id, svc.kst_today()))


@router.get("/{deal_id}")
async def get_deal(deal_id: int, _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    try:
        return await svc.get_deal(db, deal_id, svc.kst_today())
    except svc.DealError as e:
        raise _fail(e) from e


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_deal(body: DealIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    try:
        new_id = await svc.create_deal(db, user.id, body.model_dump())
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    return await svc.get_deal(db, new_id, svc.kst_today())


async def _act(db: AsyncSession, deal_id: int, coro) -> dict:
    try:
        await coro
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    return await svc.get_deal(db, deal_id, svc.kst_today())


@router.post("/{deal_id}/won")
async def set_won(deal_id: int, body: WonIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    if body.won is False:                                        # 실주는 없앴다 — 수주까지 못 간 건은 드랍(사용자 2026-10-08)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="수주까지 못 간 건은 [드랍]으로 처리해 주세요.")
    # 수주를 미확인으로 되돌리기 — 되돌리기·취소는 영업팀 누구나(사용자 2026-11-17 — 실수·수정이 잦음, 이력에 남음)
    pick = {"quote_id": body.quote_id, "revision": body.revision} if body.quote_id is not None else None
    note: dict[str, str] = {}

    async def run() -> None:
        note["v"] = await svc.set_won(db, deal_id, user.id, body.won, body.date, pick)
    # 다른 판으로 수주 바꾸며 S/N 을 옮겼으면 그 안내(sn_note) — 화면 위에 보인다(QA 2026-11-16)
    return {**await _act(db, deal_id, run()), "sn_note": note.get("v") or ""}


class TermIn(BaseModel):
    label: str = Field(min_length=1, max_length=10)
    pct: float = Field(gt=0, le=100)
    when: str | None = Field(default=None, max_length=30)   # 시점 — 자유 글(예: 발주 시), 비워도 됨(사용자 2026-10-08)
    expected_date: dt.date | None = None


class TermsIn(BaseModel):
    terms: list[TermIn] = Field(min_length=1, max_length=6)


class RentalStartIn(BaseModel):
    date: dt.date


class RentalReturnIn(BaseModel):
    """대여 건 회수 — start 회수 시작 · done 회수 완료 · cancel 기록 지우기(관리자)"""
    step: Literal["start", "done", "cancel"]
    date: dt.date | None = None


class TermConfirmIn(BaseModel):
    index: int = Field(ge=0, le=10)
    date: dt.date | None = None
    expect: Expect = None


class MeetingIn(BaseModel):
    customer: str | None = Field(default=None, max_length=200)
    contact: str | None = Field(default=None, max_length=200)
    meeting_date: dt.date | None = None
    writer: str | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=50)
    robot: str | None = Field(default=None, max_length=300)
    requirements: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)


class DropIn(BaseModel):
    dropped: bool
    reason: str | None = Field(default=None, max_length=200)


@router.post("/{deal_id}/terms")
async def set_terms(deal_id: int, body: TermsIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """결제 조건 — 선금·중도금·잔금 %(합 100)·시점·예정 입금일(사용자 2026-10-08)."""
    raw = [{**t.model_dump(), "expected_date": t.expected_date.isoformat() if t.expected_date else None} for t in body.terms]
    return await _act(db, deal_id, svc.set_terms(db, deal_id, user.id, raw, admin=is_admin(user)))


@router.post("/new")
async def create_skeleton(body: SkeletonIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """[+ 새 건 등록] — 뼈대(고객사·프로젝트명·담당)만, 단계 '견적 전'(사용자 2026-11-18)."""
    try:
        new_id = await svc.create_skeleton(db, user.id, body.model_dump())
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    return await svc.get_deal(db, new_id, svc.kst_today())


@router.post("/{deal_id}/info")
async def set_info(deal_id: int, body: InfoIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """고객사·프로젝트명 고치기 — 영업팀 누구나(사용자 2026-11-18). 견적서·명세서의 고객사명과는 연동하지 않는다."""
    return await _act(db, deal_id, svc.set_info(db, deal_id, user.id, body.model_dump()))


@router.post("/{deal_id}/terms/clear")
async def clear_terms(deal_id: int, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """결제 조건 지우기 → 정하기 전으로 — 영업팀 누구나(사용자 2026-11-18, 이력에 남음)."""
    return await _act(db, deal_id, svc.clear_terms(db, deal_id, user.id))


@router.post("/{deal_id}/statement/cancel")
async def cancel_statement(deal_id: int, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """거래명세서 발급 취소 → 발급 전으로 — 영업팀 누구나(사용자 2026-11-18, 취소한 발급본은 이력에 남음)."""
    return await _act(db, deal_id, svc.cancel_statement(db, deal_id, user.id))


@router.post("/{deal_id}/due-extend")
async def due_extend(deal_id: int, body: DueExtendIn, user: User = Depends(require_admin),
                     db: AsyncSession = Depends(get_db)) -> dict:
    """입금 예정일이 지난 회차의 예정일 연장 — 관리자만(고객사와 협의한 날짜)."""
    from .sales_deals import approvals as ap

    return await _act(db, deal_id, _checked(db, deal_id, "pay_terms", body.index, body.expect,
                                            ap.extend_due(db, deal_id, user.id, body.index, body.date, body.reason)))


@router.post("/{deal_id}/due-request")
async def due_request(deal_id: int, body: DueExtendIn, user: User = Depends(require_sales),
                      db: AsyncSession = Depends(get_db)) -> dict:
    """입금 예정일 연장 요청 — 받을 관리자(recipients)를 골라 보낸다. 관리자는 [기한 연장]으로 바로 바꾸면 된다."""
    from .sales_deals import approvals as ap

    return await _act(db, deal_id, _checked(db, deal_id, "pay_terms", body.index, body.expect,
                                            ap.request_extend(db, deal_id, user.id, body.index, body.date, body.reason,
                                                              body.recipients)))


@router.post("/{deal_id}/rental-start")
async def rental_start(deal_id: int, body: RentalStartIn, user: User = Depends(require_sales),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """대여 시작일 정하기(사용자 2026-10-22) — 끝나는 날 다시 계산."""
    return await _act(db, deal_id, svc.set_rental_start(db, deal_id, user.id, body.date))


@router.post("/{deal_id}/rental-return")
async def rental_return(deal_id: int, body: RentalReturnIn, user: User = Depends(require_sales),
                        db: AsyncSession = Depends(get_db)) -> dict:
    """대여 건 회수 단계(사용자 2026-10-22) — 대여 중 → 회수 중 → 회수 완료."""
    return await _act(db, deal_id, svc.set_rental_return(db, deal_id, user.id, body.step, body.date, admin=True))   # 회수 기록 취소도 영업팀 누구나(2026-11-17)


@router.post("/{deal_id}/confirm-term")
async def confirm_term(deal_id: int, body: TermConfirmIn, user: User = Depends(require_sales),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """회차 입금 확인 — 회사가 따로 확인한 뒤 버튼으로."""
    return await _act(db, deal_id, _checked(db, deal_id, "pay_terms", body.index, body.expect,
                                            svc.confirm_term(db, deal_id, user.id, body.index, body.date or svc.kst_today())))


@router.post("/{deal_id}/unconfirm-term")
async def unconfirm_term(deal_id: int, body: TermConfirmIn, user: User = Depends(require_sales),
                         db: AsyncSession = Depends(get_db)) -> dict:
    """회차 입금 확인 취소 — 누구나(사용자 2026-11-11 — 견적서·발주서가 바뀌며 금액이 바뀔 수 있어 담당자가 직접 취소). 완납이었으면 함께 풀린다."""
    return await _act(db, deal_id, _checked(db, deal_id, "pay_terms", body.index, body.expect,
                                            svc.unconfirm_term(db, deal_id, user.id, body.index)))


class TaxTermIn(BaseModel):
    label: str = Field(default="", max_length=20)
    pct: float | None = None


class TaxTermsIn(BaseModel):
    terms: list[TaxTermIn] = Field(default_factory=list, max_length=12)


class TaxConfirmIn(BaseModel):
    index: int = Field(ge=0, le=11)
    date: dt.date | None = None


@router.post("/{deal_id}/tax-terms")
async def tax_terms(deal_id: int, body: TaxTermsIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """세금계산서 회차(선금·중도금 1·2…·잔금 %, 합 100) 저장 — 사용자 2026-11-20."""
    return await _act(db, deal_id, svc.set_tax_terms(db, deal_id, user.id, [t.model_dump() for t in body.terms]))


@router.post("/{deal_id}/tax-confirm")
async def tax_confirm(deal_id: int, body: TaxConfirmIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """세금계산서 회차 [확인] — 발행일 필수. 마지막 회차까지 확인하면 그 발행일이 매출일."""
    if body.date is None:
        raise HTTPException(status_code=400, detail="세금계산서 발행일을 달력에서 골라 주세요.")
    return await _act(db, deal_id, svc.confirm_tax(db, deal_id, user.id, user.alias or user.username, body.index, body.date))


@router.post("/{deal_id}/tax-unconfirm")
async def tax_unconfirm(deal_id: int, body: TaxConfirmIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """세금계산서 회차 확인 취소 — 영업팀 누구나, 이력에 남음."""
    return await _act(db, deal_id, svc.unconfirm_tax(db, deal_id, user.id, body.index))


@router.post("/{deal_id}/meeting")
async def set_meeting(deal_id: int, body: MeetingIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """미팅 정보 직접 입력 — AI 제품 추천 기록이 없는 건(수기 견적으로 시작)에 담당자가 적는다."""
    data = {**body.model_dump(), "meeting_date": body.meeting_date.isoformat() if body.meeting_date else None}
    return await _act(db, deal_id, svc.set_meeting(db, deal_id, user.id, data))


@router.post("/{deal_id}/drop")
async def set_drop(deal_id: int, body: DropIn, user: User = Depends(require_sales), db: AsyncSession = Depends(get_db)) -> dict:
    """드랍(진행을 접음)은 누구나 — 출하·입금 기록이 있는 건은 관리자만(사용자 2026-10-27). 되살리기는 되돌리기·취소는 영업팀 누구나(사용자 2026-11-17 — 실수·수정이 잦음, 이력에 남음)."""
    return await _act(db, deal_id, svc.set_dropped(db, deal_id, user.id, body.dropped, body.reason, admin=is_admin(user)))


@router.post("/{deal_id}/invoices")
async def add_invoice(deal_id: int, body: InvoiceIn, user: User = Depends(require_sales),
                      db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(db, deal_id, svc.add_invoice(db, deal_id, user.id, body.model_dump()))


@router.post("/{deal_id}/payments")
async def add_payment(deal_id: int, body: PaymentIn, user: User = Depends(require_sales),
                      db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(db, deal_id, svc.add_payment(db, deal_id, user.id, body.model_dump()))


@router.post("/{deal_id}/paid-full")
async def set_paid_full(deal_id: int, body: PaidFullIn, user: User = Depends(require_sales),
                        db: AsyncSession = Depends(get_db)) -> dict:
    # 완납 해제 — 되돌리기·취소는 영업팀 누구나(사용자 2026-11-17 — 실수·수정이 잦음, 이력에 남음)
    return await _act(db, deal_id, svc.set_paid_full(db, deal_id, user.id, body.full))


@router.post("/{deal_id}/shipments")
async def add_shipment(deal_id: int, body: ShipmentIn, user: User = Depends(require_sales),
                       db: AsyncSession = Depends(get_db)) -> dict:
    if any(not SHIP_PHOTO_ID.match(p) for ln in body.lines for p in ln.photos):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="출하 사진을 다시 올려 주세요.")
    return await _act(db, deal_id, svc.add_shipment(db, deal_id, user.id, body.model_dump()))


class ShipmentEditIn(ShipmentIn):
    index: int = Field(ge=0, le=500)
    expect: Expect = None


@router.post("/{deal_id}/shipment-edit")
async def edit_shipment(deal_id: int, body: ShipmentEditIn, user: User = Depends(require_sales),
                        db: AsyncSession = Depends(get_db)) -> dict:
    """이미 남긴 출하 기록 고치기 {index, …출하 입력}."""
    if any(not SHIP_PHOTO_ID.match(p) for ln in body.lines for p in ln.photos):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="출하 사진을 다시 올려 주세요.")
    p = body.model_dump()
    index, expect = p.pop("index"), p.pop("expect")
    return await _act(db, deal_id, _checked(db, deal_id, "shipments", index, expect,
                                            svc.update_shipment(db, deal_id, user.id, index, p)))


@router.post("/{deal_id}/reset-to-quote")
async def reset_to_quote(deal_id: int, user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)) -> dict:
    """(테스트용) 수주 확인 이후 기록을 모두 지우고 견적 상태로. 올린 출하 사진·발주서 파일도 저장소에서 지운다."""
    from .config import settings
    from .storage import get_client

    try:
        keys = await svc.reset_to_quote(db, deal_id, user.id)
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    try:   # 출하 사진은 기록에 안 붙은 것(작성하다 만 것)까지 이 건 폴더째
        keys += [o.object_name for o in get_client().list_objects(settings.minio_bucket, prefix=f"sales-deals/{deal_id}/ship/", recursive=True)]
        for k in keys:
            remove_object(k)
    except Exception:  # 기록은 이미 되돌렸다 — 저장소 정리 실패는 화면 동작을 막지 않는다
        pass
    return await svc.get_deal(db, deal_id, svc.kst_today())


@router.post("/{deal_id}/remove")
async def remove_entry(deal_id: int, body: RemoveIn, user: User = Depends(require_sales),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """[잘못 입력함] 한 줄 지우기(계산서·입금·출하·발주서) — 되돌리기·취소는 영업팀 누구나(사용자 2026-11-17 — 실수·수정이 잦음, 이력에 남음). 지운 내용은 이력에 남는다."""
    try:
        await svc.check_entry(db, deal_id, body.kind, body.index, body.expect)
        await svc.remove_entry(db, deal_id, user.id, body.kind, body.index)
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    # 발주서 파일은 지우지 않는다 — 히스토리 되돌리기로 그 줄이 다시 살아날 수 있어서(사용자 2026-10-08)
    return await svc.get_deal(db, deal_id, svc.kst_today())


@router.post("/{deal_id}/po")
async def upload_po(deal_id: int, file: UploadFile = File(...), user: User = Depends(require_sales),
                    db: AsyncSession = Depends(get_db)) -> dict:
    """발주서(고객사 주문서) 파일 첨부. 저장소에 먼저 올리고, 기록에 실패하면 올린 파일을 지운다."""
    name = (file.filename or "발주서").strip()[:200]
    ext = PurePosixPath(name).suffix.lower()
    if ext not in PO_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="발주서는 PDF·사진(JPG·PNG)·엑셀·워드·한글 파일만 올릴 수 있습니다.")
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    if size <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="빈 파일입니다.")
    if size > PO_MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="발주서 파일은 20MB 까지 올릴 수 있습니다.")
    head = file.file.read(16)
    file.file.seek(0)
    if not head.startswith(PO_MAGIC[ext]) or (ext == ".webp" and head[8:12] != b"WEBP"):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail=f"파일 내용이 {ext} 형식이 아닙니다. 원본 파일을 올려 주세요.")
    key = f"sales-deals/{deal_id}/po/{uuid.uuid4().hex}{ext}"
    try:
        put_object(key=key, data=file.file, length=size, mime=PO_TYPES[ext])
    except Exception as e:  # pragma: no cover — 저장소 장애
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="파일 저장에 실패했습니다. 잠시 뒤 다시 시도해 주세요.") from e
    entry = {"key": key, "filename": name, "mime": PO_TYPES[ext], "size": size,
             "uploaded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
             "uploaded_by": user.alias or user.username}
    try:
        await svc.add_po_file(db, deal_id, user.id, entry)
    except Exception as e:
        await db.rollback()
        try:
            remove_object(key)
        except Exception:
            pass
        if isinstance(e, svc.DealError):
            raise _fail(e) from e
        raise
    return await svc.get_deal(db, deal_id, svc.kst_today())


@router.post("/{deal_id}/po/{index}/compare")
async def compare_po(deal_id: int, index: int, user: User = Depends(require_sales),
                     db: AsyncSession = Depends(get_db)) -> dict:
    """발주서 ↔ 견적 품목 대조(사용자 2026-10-08) — 사내 AI 가 발주서 품목을 읽고 코드가 수량·단가를 비교해 저장한다."""
    from .sales_deals import po_compare

    try:
        d = await svc.get_deal(db, deal_id, svc.kst_today())
        f = await svc.get_po_file(db, deal_id, index)
    except svc.DealError as e:
        raise _fail(e) from e
    obj = get_object_stream(f["key"])
    try:
        data = obj.read()
    finally:
        obj.close()
        obj.release_conn()
    await db.rollback()                                   # AI 판독 동안 트랜잭션을 잡아 두지 않는다
    result = await po_compare.run(data, f.get("filename") or "", f.get("mime") or "", (d.get("quote") or {}).get("items") or [])
    try:
        await svc.set_po_compare(db, deal_id, user.id, index, f["key"], result)
    except svc.DealError as e:
        await db.rollback()
        raise _fail(e) from e
    return await svc.get_deal(db, deal_id, svc.kst_today())


@router.get("/{deal_id}/po/{index}")
async def download_po(deal_id: int, index: int, _: User = Depends(require_sales_read),
                      db: AsyncSession = Depends(get_db)) -> StreamingResponse:
    try:
        f = await svc.get_po_file(db, deal_id, index)
    except svc.DealError as e:
        raise _fail(e) from e
    obj = get_object_stream(f["key"])
    original = f.get("filename") or "발주서"
    ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch != '"' else "_" for ch in original) or "po"
    mode = "inline" if f.get("mime") in PO_INLINE else "attachment"
    headers = {"Content-Disposition": f"{mode}; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(original, safe='')}",
               "Cache-Control": "private, max-age=0, no-store", "X-Content-Type-Options": "nosniff"}

    def stream():
        try:
            yield from obj.stream(amt=64 * 1024)
        finally:
            obj.close()
            obj.release_conn()
    return StreamingResponse(stream(), media_type=f.get("mime") or "application/octet-stream", headers=headers)


@router.post("/{deal_id}/review")
async def set_review(deal_id: int, body: ReviewIn, user: User = Depends(require_sales),
                     db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(db, deal_id, svc.set_review_done(db, deal_id, user.id, body.done))


# ── 수주 뒤 진행: 거래명세서 · 결제 방식 · 입금 확인 · 출하 사진 (사용자 2026-10-07) ──────────────

SHIP_PHOTO_MAX = 15 * 1024 * 1024
SHIP_PHOTO_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
SHIP_PHOTO_ID = re.compile(r"^[0-9a-f]{32}\.(jpg|jpeg|png|webp)$")


@router.get("/{deal_id}/statement/draft")
async def statement_draft(deal_id: int, user: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    try:   # 발행자 이니셜은 로그인 계정 값으로 미리 채운다(폼에서 고칠 수 있음)
        return await svc.statement_draft(db, deal_id, (await get_profile(db, user.id))["initials"])
    except svc.DealError as e:
        raise _fail(e) from e


@router.post("/{deal_id}/statement")
async def set_statement(deal_id: int, body: StatementIn, user: User = Depends(require_sales),
                        db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(db, deal_id, svc.set_statement(db, deal_id, user.id, body.model_dump()))


@router.get("/{deal_id}/statement/file")
async def statement_file(deal_id: int, fmt: Literal["pdf", "xlsx"] = "pdf", prev: int | None = None,
                         _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)):
    from fastapi.responses import Response

    from .company_knowledge import quote_xlsx as qx

    try:
        name, data = await svc.statement_file(db, deal_id, prev)   # prev = 예전 발급본(사용자 2026-11-17)
    except svc.DealError as e:
        raise _fail(e) from e
    if fmt == "pdf":
        try:
            data = await qx.to_pdf(data)
        except qx.QuoteError as e:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e
    mime = "application/pdf" if fmt == "pdf" else PO_TYPES[".xlsx"]
    full = f"{name}.{fmt}"
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename=\"statement.{fmt}\"; filename*=UTF-8''{urllib.parse.quote(full, safe='')}",
        "Cache-Control": "private, no-store"})


@router.post("/{deal_id}/ship-photos")
async def upload_ship_photo(deal_id: int, file: UploadFile = File(...), _: User = Depends(require_sales),
                            db: AsyncSession = Depends(get_db)) -> dict:
    """출하 사진 한 장 — 저장소에 올리고 id 를 돌려준다(출하 기록을 저장할 때 제품 줄에 붙인다)."""
    try:
        await svc.get_deal(db, deal_id, svc.kst_today())
    except svc.DealError as e:
        raise _fail(e) from e
    ext = PurePosixPath(file.filename or "").suffix.lower()
    if ext not in SHIP_PHOTO_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="사진은 JPG·PNG·WEBP 만 올릴 수 있습니다.")
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    if not 0 < size <= SHIP_PHOTO_MAX:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="사진은 15MB 까지 올릴 수 있습니다.")
    pid = f"{uuid.uuid4().hex}{ext}"
    try:
        put_object(key=f"sales-deals/{deal_id}/ship/{pid}", data=file.file, length=size, mime=SHIP_PHOTO_TYPES[ext])
    except Exception as e:  # pragma: no cover — 저장소 장애
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="사진 저장에 실패했습니다. 잠시 뒤 다시 시도해 주세요.") from e
    return {"id": pid}


@router.get("/{deal_id}/ship-photos/{pid}")
async def ship_photo(deal_id: int, pid: str, _: User = Depends(require_sales_read)) -> StreamingResponse:
    if not SHIP_PHOTO_ID.match(pid):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="사진을 찾을 수 없습니다.")
    try:
        obj = get_object_stream(f"sales-deals/{deal_id}/ship/{pid}")
    except Exception as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="사진을 찾을 수 없습니다.") from e

    def stream():
        try:
            yield from obj.stream(amt=64 * 1024)
        finally:
            obj.close()
            obj.release_conn()
    return StreamingResponse(stream(), media_type=SHIP_PHOTO_TYPES["." + pid.rsplit(".", 1)[1]],
                             headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


# ── 수주 진행 탭 — AI 와 대화하며 수주 뒤 절차(사용자 2026-10-07, sales_deals/order_agent.py) ────────────

class OrderDraftIn(BaseModel):
    """왼쪽에서 직접 고친 명세서 초안(발급 전이라 빈 칸이 있어도 된다)."""
    no: str = Field(default="", max_length=40)            # 발급한 번호(보기용 — 새로 발급하면 서버가 새 번호)
    initials: str = Field(default="", max_length=4)       # 발행자 이니셜
    date: dt.date
    buyer: dict[Literal["reg_no", "name", "ceo", "address"], str] = Field(default_factory=dict)
    items: list[OrderItemIn] = Field(default_factory=list, max_length=500)
    parts: list[OrderItemIn] = Field(default_factory=list, max_length=500)


class OrderAgentIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class OrderShipIn(BaseModel):
    """수주 진행 왼쪽 출하 칸에서 작성 중인 내용(대화 전에 저장 — AI 가 덮어쓰지 않게)."""
    ship: dict = Field(default_factory=dict)


class OrderNoteIn(BaseModel):
    event: Literal["issue", "payment", "ship", "case"]


_NOTE = {"issue": "거래명세서를 발급했습니다.", "payment": "입금을 확인했습니다.", "ship": "출하를 기록했습니다.",
         "case": "결제 조건을 정했습니다."}


@router.post("/{deal_id}/quote-upload")
async def quote_upload(deal_id: int, file: UploadFile = File(...), _: User = Depends(require_sales),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """밖에서 고친 견적서 파일 올리기(사용자 2026-10-12) — 저장하고 AI 가 품목·금액을 읽어 돌려준다(아직 발행 전)."""
    from .sales_deals import quote_upload as qu

    try:
        await svc.get_deal(db, deal_id, svc.kst_today())
    except svc.DealError as e:
        raise _fail(e) from e
    await db.rollback()                                   # AI 판독 동안 트랜잭션을 잡아 두지 않는다
    from .company_knowledge import product_recommend as pr

    try:
        res = await qu.store_and_read(file, f"sales-deals/{deal_id}/quote/")
        res["sync"] = await pr.upload_sync_preview(qid=None, deal_id=deal_id, user_id=None, owner_check=False, read=res["read"])
        return res
    except qu.UploadError as e:
        raise HTTPException(e.status, detail=str(e)) from e


@router.post("/{deal_id}/quote-upload/confirm")
async def quote_upload_confirm(deal_id: int, body: "QuoteUploadConfirm", user: User = Depends(require_sales),
                               db: AsyncSession = Depends(get_db)) -> dict:
    """확인한 품목으로 발행 — 견적서 발행 한 번(새 발행번호·판 +1·영업 건 견적 갱신)."""
    from .company_knowledge import product_recommend as pr

    try:
        res = await pr.quote_issue_upload(qid=None, deal_id=deal_id, user_id=user.id, owner_check=False,
                                    upload=body.upload.model_dump(), items=[x.model_dump() for x in body.items],
                                    initials=body.initials, doc_no=body.doc_no, overwrite=body.overwrite, sync=body.sync,
                                    rental_start=body.rental_start, rental_checked=body.rental_checked, forced=body.forced)
    except svc.DealError as e:
        raise _fail(e) from e
    except pr.OverwriteNeeded as e:                       # 같은 건의 같은 번호 — 화면이 덮어쓸지 묻는다
        raise HTTPException(status.HTTP_409_CONFLICT, detail={"message": str(e), "overwrite": True,
                                                               "doc_no": e.doc_no, "revision": e.revision}) from e
    except pr.DuplicateDocNo as e:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(e)) from e
    except pr.RecommendError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    # 같은 번호 교체로 S/N 을 다시 짝지었으면 그 안내(sn_note) — 올리기 창이 보여 준다(QA 2026-11-16)
    return {**await svc.get_deal(db, deal_id, svc.kst_today()), "sn_note": res.get("sn_note") or ""}


@router.get("/{deal_id}/quote-file")
async def deal_quote_file(deal_id: int, quote: int, revision: int | None = None, fmt: Literal["pdf", "xlsx"] = "pdf",
                          replaced: int | None = None, _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)):
    """이 건의 견적서 발행본 내려받기(영업부 누구나 — 발행·건 연결 견적서는 견적서 작업 화면도 영업부끼리 같이 쓴다, 2026-10-28). 이 건의 견적서가 아니면 404."""
    from fastapi.responses import Response

    from .company_knowledge import product_recommend as pr

    try:
        d = await svc.get_deal(db, deal_id, svc.kst_today())
    except svc.DealError as e:
        raise _fail(e) from e
    if not any(q["id"] == quote for q in d.get("quotes") or []):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="이 건의 견적서가 아닙니다.")
    try:
        name, data = await pr.quote_file(quote, user_id=None, revision=revision, fmt=fmt, replaced=replaced)
    except pr.QuotePdfError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e
    except pr.RecommendError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    mime = "application/pdf" if name.lower().endswith(".pdf") else PO_TYPES[".xlsx"]   # 올린 PDF 는 엑셀로 달라도 PDF
    fmt = "pdf" if mime == "application/pdf" else "xlsx"
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename=\"quote.{fmt}\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}",
        "Cache-Control": "private, no-store"})


@router.get("/{deal_id}/order")
async def order_open(deal_id: int, user: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)) -> dict:
    try:   # admin — 화면이 관리자 전용 버튼(입금 확인 취소)을 보일지 정한다(실제 막는 것은 각 API)
        res = await svc.order_open(db, deal_id, (await get_profile(db, user.id))["initials"])
        return {**res, "admin": is_admin(user)}
    except svc.DealError as e:
        raise _fail(e) from e


@router.post("/{deal_id}/order/draft")
async def order_draft(deal_id: int, body: OrderDraftIn, _: User = Depends(require_sales),
                      db: AsyncSession = Depends(get_db)) -> dict:
    try:
        res = await svc.order_open(db, deal_id)
        draft = body.model_dump()
        draft["date"] = body.date.isoformat()
        draft["buyer"] = {k: str(draft["buyer"].get(k) or "").strip()[:200] for k in ("reg_no", "name", "ceo", "address")}
        res["state"]["draft"] = draft
        await svc.save_order_state(db, deal_id, res["state"])
        return res
    except svc.DealError as e:
        raise _fail(e) from e


_SHIP_KEYS = ("mode", "date", "carrier", "tracking", "receiver", "address", "set_name", "set_qty", "set_photos", "lines")


@router.post("/{deal_id}/order/ship")
async def order_ship_draft(deal_id: int, body: OrderShipIn, _: User = Depends(require_sales),
                           db: AsyncSession = Depends(get_db)) -> dict:
    """작성 중인 출하 내용 저장(기록은 아직 아님 — [출하 기록 저장]에서). 알려진 칸만, 사진은 올린 사진 id 만."""
    import json as _json

    ship = {k: body.ship[k] for k in _SHIP_KEYS if k in body.ship}
    if len(_json.dumps(ship, ensure_ascii=False)) > 20_000:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="출하 작성 내용이 너무 깁니다.")
    photos = [*(ship.get("set_photos") or []), *(p for ln in ship.get("lines") or [] if isinstance(ln, dict) for p in ln.get("photos") or [])]
    if any(not isinstance(p, str) or not SHIP_PHOTO_ID.match(p) for p in photos):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="출하 사진을 다시 올려 주세요.")
    try:
        res = await svc.order_open(db, deal_id)
        res["state"]["ship"] = ship
        await svc.save_order_state(db, deal_id, res["state"])
        return res
    except svc.DealError as e:
        raise _fail(e) from e


@router.post("/{deal_id}/order/note")
async def order_note(deal_id: int, body: OrderNoteIn, _: User = Depends(require_sales),
                     db: AsyncSession = Depends(get_db)) -> dict:
    try:
        return await svc.order_note(db, deal_id, _NOTE[body.event])
    except svc.DealError as e:
        raise _fail(e) from e


@router.post("/{deal_id}/order/agent")
async def order_agent_turn(deal_id: int, body: OrderAgentIn, user: User = Depends(require_sales),
                           db: AsyncSession = Depends(get_db)):
    """수주 진행 대화 한 번 — 생각·단계·답을 한 줄에 JSON 하나씩 흘려 보낸다. 끝나면 대화 상태를 저장한다."""
    import logging

    from .company_knowledge import product_recommend as pr
    from .company_knowledge.atc_agent import ndjson
    from .proposal_llm import ProposalLLMError
    from .sales_deals import order_agent

    from .database import SessionLocal

    try:
        res = await svc.order_open(db, deal_id)
    except svc.DealError as e:
        raise _fail(e) from e

    # 흘려 보내는 동안에는 요청의 DB 세션이 이미 닫혀 있을 수 있어 따로 연다
    async def gen():
        async with SessionLocal() as sdb:
            async def set_case(terms: list) -> None:     # 대화에서 받은 결제 조건 저장(사용자 2026-10-08)
                try:
                    await svc.set_terms(sdb, deal_id, user.id, terms, admin=is_admin(user))
                except svc.DealError:
                    await sdb.rollback()
                    raise
            try:
                async for ev in order_agent.agent_turn(res["deal"], res["state"], body.message.strip(),
                                                       stream=pr._default_stream(), set_case=set_case):
                    if ev["t"] == "done":
                        await svc.save_order_state(sdb, deal_id, ev["state"])
                        ev = {**ev, **(await svc.order_open(sdb, deal_id))}
                    yield ndjson(ev)
            except ProposalLLMError as e:
                yield ndjson({"t": "error", "text": str(e)})
            except Exception:                               # 흘려 보내는 중이라 HTTP 오류로 못 바꾼다 — 화면에 알리고 로그
                logging.getLogger("order_agent").exception("order agent 실패")
                yield ndjson({"t": "error", "text": "답을 만들지 못했습니다. 잠시 뒤 다시 말씀해 주세요."})

    return StreamingResponse(gen(), media_type="application/x-ndjson; charset=utf-8",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/{deal_id}/order/preview")
async def order_preview(deal_id: int, _: User = Depends(require_sales_read), db: AsyncSession = Depends(get_db)):
    """발급 전 거래명세서 미리보기(PDF, 파일로 남기지 않음) — 저장한 초안 그대로, 빈 칸은 빈 채로."""
    from fastapi.responses import Response

    from .company_knowledge import quote_xlsx as qx
    from .sales_deals import statement_xlsx as sx

    try:
        draft = (await svc.order_open(db, deal_id))["state"].get("draft") or {}
    except svc.DealError as e:
        raise _fail(e) from e
    if not draft.get("date"):
        draft = {**draft, "date": svc.kst_today().isoformat()}
    draft = {**draft, "no": draft.get("no") or "(발급 시 부여)"}
    try:
        data = await qx.to_pdf(sx.build_xlsx(draft, strict=False))
    except qx.QuoteError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="preview.pdf"', "Cache-Control": "no-store"})
