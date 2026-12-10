// 영업 건 리스트·상세·등록이 함께 쓰는 표시 도우미 + 저장 요청.
import type { DealEvent, DealRow, DealStage } from "@/lib/shared/sales-deals";
import { rentalPhase, UNIT_STATE_TONE, unitStateText } from "@/lib/shared/unit-states";
import { cn } from "@/lib/shared/utils";
import { REQ_SCOPE, reqField } from "@/components/domains/sales/required";

/** 제품 상태 코드 배지 — 코드와 뜻을 색으로(S · 판매 / R · 대여 / A · A/S 중 …, 사용자 2026-10-22). 시리얼 찾기·출하에서 같이 쓴다.
 *  status(S/N 진행)를 주면 대여 단계도 붙인다(사용자 2026-10-27): R · 대여 전 / 대여 중 / 대여 완료, 대여 건의 A/S 중이면 'A/S 중 · 대여 중'. */
export function UnitStateBadge({ code, status, rentalDeal = false }: { code: string; status?: string | null; rentalDeal?: boolean }) {
  const phase = rentalPhase(code, status, rentalDeal);
  const text = phase ? (code === "R" ? `R · ${phase}` : `${unitStateText(code)} · ${phase}`) : unitStateText(code);
  return <span className={cn("whitespace-nowrap rounded px-1.5 py-0.5 font-mono text-[11.5px] font-semibold", UNIT_STATE_TONE[code] ?? UNIT_STATE_TONE.O)}
               title="제품 상태 코드">{text}</span>;
}

/** 회차를 줄 번호로 고칠 때 함께 보내는 '화면에서 본 그 회차'(검증 2026-10-26 — 여러 명이 같이 쓰다 회차가 바뀌면
 *  서버가 409 로 막는다. 백엔드 svc.check_entry). */
export function termExpect(t: { label: string; pct: number }): { label: string; pct: number } {
  return { label: t.label, pct: t.pct };
}

// 단계 이름(백엔드 sales_deals/status.STAGES 와 같게). 이 상수는 화면 코드에서 쓰므로 여기 둔다 —
// lib/shared/sales-deals.ts 는 서버 전용(next/headers)이라 타입만 가져와야 한다(값을 가져오면 브라우저 번들이 깨짐).
/** 출하·완납까지 끝난 단계(완료 팝업·목록 제외에 씀) */
export const STAGE_DONE: DealStage = "완료 (출하·완납)";
export const STAGE_SHIP_ONLY: DealStage = "출하 기록만 (이전)";

export const STAGE_TONE: Record<DealStage, string> = {
  "견적 전": "bg-amber-500/12 text-amber-700 dark:text-amber-300",       // [+ 새 건 등록]으로 만든 뼈대 건(사용자 2026-11-18)
  "제품 추천 확정": "bg-teal-500/12 text-teal-700 dark:text-teal-300",
  견적: "bg-slate-500/12 text-slate-700 dark:text-slate-300",
  수주: "bg-blue-500/12 text-blue-700 dark:text-blue-300",
  "출하 후 입금 대기": "bg-violet-500/12 text-violet-700 dark:text-violet-300",
  "완료 (출하·완납)": "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
  드랍: "bg-zinc-500/15 text-zinc-600 line-through decoration-1 dark:text-zinc-300",
  "출하 기록만 (이전)": "bg-foreground/8 text-foreground-muted",
};

export function won(n: number | null | undefined, currency: "KRW" | "USD" = "KRW"): string {
  if (n == null) return "-";
  // 달러는 센트가 있으면 둘째 자리까지 맞춰 보인다($4,600.5 → $4,600.50, 사용자 2026-12-10)
  return currency === "USD" ? `$${n.toLocaleString("en-US", { minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 2 })}`
    : n.toLocaleString("ko-KR");
}

export function shortDate(iso: string | null | undefined): string {
  return iso ? iso.slice(2).replaceAll("-", ".") : "-";
}

export function Muted({ children }: { children: React.ReactNode }) {
  return <span className="text-foreground-subtle">{children}</span>;
}

/** 견적 단계면 견적서 판(견적 V1·V2) — 사용자 2026-10-08 */
export const quoteVer = (stage: DealStage | null, rev: number | null | undefined) => (stage === "견적" && rev ? rev : null);

/** 단계 칩 — 견적 단계는 판까지('견적 V2') */
export function StageChip({ stage, version, className }: { stage: DealStage; version?: number | null; className?: string }) {
  return (
    <span className={cn("inline-flex items-center rounded-full px-2 py-0.5 text-[12px] font-semibold", STAGE_TONE[stage], className)}>
      {stage}{version != null && ` V${version}`}
    </span>
  );
}

/** 이력 시각 — 26.10.08 14:03(보는 사람 시각) */
export function stamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16).replace("T", " ");
  const p = (n: number) => String(n).padStart(2, "0");
  return `${String(d.getFullYear()).slice(2)}.${p(d.getMonth() + 1)}.${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export const ACTION_LABEL: Record<string, string> = {
  import: "엑셀에서 이관", create: "새 건 등록", units: "S/N 등록", as_case: "A/S 접수", won: "수주 상태 변경", invoice: "세금계산서 기록", rental_return: "대여 회수", rental_start: "대여 시작일", as_case_delete: "A/S 기록 삭제",
  as_case_status: "A/S 진행",
  payment: "입금 확인", paid_full: "완납 표시 변경", shipment: "출하 기록", remove_invoice: "계산서 기록 삭제",
  remove_payment: "입금 기록 삭제", remove_shipment: "출하 기록 삭제", statement_cancel: "거래명세서 발급 취소", info: "고객사·프로젝트명 수정", pay_terms_clear: "결제 조건 지움", tax_terms: "세금계산서 회차", tax_confirm: "세금계산서 발행 확인", tax_unconfirm: "세금계산서 확인 취소", review_done: "확인 완료", review_reopen: "확인 되돌리기",
  po_upload: "발주서 첨부", remove_po_file: "발주서 삭제", po_compare: "발주서 품목 대조", shipment_edit: "출하 기록 수정",
  reset_to_quote: "견적 상태로 되돌림(테스트)",
  statement: "거래명세서 발급", pay_case: "결제 방식 선택", pay_terms: "결제 조건 저장", drop: "드랍", undrop: "드랍 되살리기", recommend: "제품 추천 확정", recommend_new: "제품 추천 확정", quote: "견적서 발행", quote_revision: "견적서 재발행", quote_upload: "견적서 첨부(외부 수정본)", quote_replace: "견적서 파일 교체", sn_rebind: "S/N 품목 다시 짝짓기",
  meeting: "미팅 정보 입력",
  due_extend: "입금기한 연장", due_request: "입금기한 연장 요청", due_reject: "입금기한 연장 거절",
};
const PAY_CASE_KO: Record<string, string> = { after: "납품 후 입금", split: "선금 50% → 납품 → 잔금", prepay: "전액 입금 → 납품" };

const RETURN_STEP: Record<string, string> = { start: "회수 시작", done: "회수 완료 (반납 확인)", cancel: "회수 기록 취소" };

/** 이력 한 줄의 이름 — 대여 회수·A/S 진행은 단계까지(사용자 2026-10-30: 회수 시작 등도 이력으로 보이게) */
export function eventLabel(e: DealEvent): string {
  const d = e.detail as Record<string, unknown>;
  if (e.action === "rental_return") return RETURN_STEP[String(d.step)] ?? ACTION_LABEL.rental_return;
  if (e.action === "as_case_status") return d.to === "완료" ? "A/S 완료" : d.to === "진행 중" ? "A/S 진행 중" : "A/S 접수로 되돌림";
  return ACTION_LABEL[e.action] ?? e.action;
}

/** 이력 한 줄의 덧붙임 글 */
export function eventDetail(e: DealEvent): string {
  const d = e.detail as Record<string, unknown>;
  if (e.action === "won") return d.to === true ? `→ 수주${d.no ? ` (${d.no} 견적서)` : ""}` : d.to === false ? "→ 드랍" : "→ 미확인";
  if (e.action === "due_extend" || e.action === "due_request")
    return `${d.label ?? ""} ${d.from ?? "-"} → ${d.to}${d.reason ? ` · ${d.reason}` : ""}`;
  if (e.action === "due_reject") return `${d.reason ?? ""}`;
  if (e.action === "rental_start") return `${d.from ?? "미정"} → ${d.to} (끝나는 날 ${d.end})`;
  if (e.action === "rental_return") return d.step === "cancel" ? "" : `${d.date ?? ""} 기준`;
  if (e.action === "as_case_status") return `${d.serial ?? ""} · ${d.from ?? ""} → ${d.to ?? ""}`;
  if (e.action === "invoice") return `${d.date} · 공급가 ${won(d.supply as number)}`;
  if (e.action === "payment") return `${d.date} · ${won(d.amount as number)}원${d.full ? " · 완납" : ""}`;
  if (e.action === "shipment") return `${d.date} · ${d.carrier ?? ""}${d.forced ? " · 입금 확인 전" : ""}`;
  if (e.action === "paid_full") return d.to ? "→ 완납" : "→ 완납 해제";
  if (e.action === "import" && d.legacy_no) return `옛 번호 ${d.legacy_no}`;
  if (e.action === "po_upload" || e.action === "remove_po_file") return String(d.filename ?? "");
  if (e.action === "statement") return `합계 ${won(d.total as number)}원${d.same_no ? " · 같은 번호로 교체" : d.again ? " · 다시 발급" : ""}${d.from_quote ? " (견적서 고치기)" : ""}`;
  if (e.action === "pay_case") return `→ ${PAY_CASE_KO[String(d.to)] ?? d.to}`;
  if (e.action === "pay_terms" || e.action === "pay_terms_clear" || e.action === "tax_terms") return Array.isArray(d.terms) ? d.terms.join(" · ") : "";
  if (e.action === "tax_confirm") return `${d.label ?? ""} · 발행 ${d.date ?? ""} · 공급가 ${won(d.supply as number)}원${d["매출일"] ? ` · 매출일 ${d["매출일"]}` : ""}`;
  if (e.action === "tax_unconfirm") return `${d.label ?? ""}${d.date ? ` · ${d.date}` : ""}`;
  if (e.action === "info") return Object.entries(d).map(([k, v]) => `${k === "customer" ? "고객사" : "프로젝트명"}: ${(v as { from?: string })?.from ?? "-"} → ${(v as { to?: string })?.to ?? "-"}`).join(" · ");
  if (e.action === "statement_cancel") return `${d.no ?? ""}${d.total != null ? ` · 합계 ${won(d.total as number)}원` : ""}`;
  if (e.action === "drop") return d.reason ? String(d.reason) : "";
  if (e.action === "remove_payment" && d.term != null) return `${Number(d.term) + 1}회차 입금 확인 취소`;
  if (e.action === "quote_replace") return `v${d.revision} · ${String(d.file ?? "")}`;
  if (e.action === "units") return `${d.no ?? ""} 기준 ${d.count ?? 0}개${d.removed ? ` · ${d.removed}개 뺌` : ""}`;
  if (e.action === "as_case") return [d.serial, d.status, d.charge].filter(Boolean).join(" · ");
  return "";
}

export function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** 영업 건 저장 요청 — 성공하면 갱신된 건, 실패하면 화면에 보여줄 문구로 Error. */
export async function dealRequest(path: string, body?: unknown): Promise<DealRow> {
  const r = await fetch(`/api/sales-deals${path}`, body === undefined
    ? { cache: "no-store" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => null);
  // 로그인이 끊기면 로그인 화면(HTML, 200)으로 넘어간다 — 그걸 영업 건으로 받으면 상세 창이 깨진다
  if (r.ok && (data === null || typeof data !== "object")) {
    throw new Error(r.redirected ? "로그인이 만료되었습니다. 다시 로그인해 주세요." : "응답을 읽지 못했습니다.");
  }
  if (!r.ok) {
    const d = data?.detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? "입력값을 확인해 주세요." : "저장하지 못했습니다.";
    throw new DealRequestError(msg, typeof data?.code === "string" ? data.code : undefined);
  }
  return data as DealRow;
}

/** 화면이 따로 처리하는 막힘 — code(SHIP_HAS_AS 등)를 보고 팝업으로 알리고 해결할 곳으로 이어 준다(사용자 2026-11-17) */
export class DealRequestError extends Error {
  constructor(message: string, readonly code?: string) { super(message); }
}

export const INPUT = "h-9 w-full rounded-lg border border-border bg-surface px-3 outline-none focus:border-accent";

export function Field({ label, children, wide, className }: {
  label: string; children: React.ReactNode; wide?: boolean; className?: string;
}) {
  const [lab, child, on] = reqField(label, children);
  return (
    // 이름 끝이 ' *' 이면 필수 — 굵은 이름·'필수' 알약 + 칸이 비면 빨간 테두리(required.tsx, 사용자 2026-11-16)
    <label className={cn("flex flex-col gap-1", wide && "md:col-span-2", on && REQ_SCOPE, className)}>
      <span className={cn("text-[12px]", !on && "text-foreground-muted")}>{lab}</span>
      {child}
    </label>
  );
}

/** 국내·해외 표시(사용자 2026-11-10) — 영업 건·대여 건 목록과 상세. 해외 = 달러 견적서 */
export function RegionBadge({ overseas, className }: { overseas: boolean; className?: string }) {
  return (
    <span className={cn("shrink-0 rounded px-1.5 text-[11px] font-semibold",
      overseas ? "bg-indigo-500/12 text-indigo-700 dark:text-indigo-300" : "bg-foreground/8 text-foreground-muted", className)}>
      {overseas ? "해외" : "국내"}
    </span>
  );
}
