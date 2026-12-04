"use client";

// 알림(사용자 2026-12-04) — 사이드바 접기 버튼 오른쪽(접으면 펴기 버튼 아래) 종. 영업팀 전원.
// - 입금 예정일 지남 · 입금일자 협의 필요!! · 대여 반납일 지남(하루 한 번) · 승인 요청(받는 관리자, 한 번)을
//   서버가 사람마다 건·종류별 하루 한 줄로 만든다(sales_alerts).
// - 읽지 않은 알림이 있으면 화면 가운데 팝업이 뜬다 — [읽음]·[모두 읽음]으로 지우거나, [×]로 그냥 닫으면 하루(24시간) 동안 안 뜬다
//   (읽음은 그대로 '읽지 않음', 사용자 2026-12-04). 바깥 누름·Esc 로는 안 닫힘. 닫은 시각은 DB(sales_alert_snooze) — 어느 PC 에서든.
// - 종을 누르면 카톡 대화창처럼 지난 알림까지 말풍선 목록으로 본다. 해결되지 않았으면 다음 날 다시 뜬다.
import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { APPROVALS_URL, OPEN_APPROVALS_EVENT } from "@/components/domains/sales/approval-alert";
import { Icon } from "@/components/shared/ui/icon";
import { cn } from "@/lib/shared/utils";

type Alert = { id: number; deal_id: number; kind: "overdue" | "undecided" | "return_late" | "approval"; day: string; title: string; body: string;
               created_at: string; read_at: string | null; resolved: boolean };
type AlertList = { unread: number; items: Alert[]; snoozed?: boolean };

const POLL_MS = 5 * 60_000;
// 알림 종류별 이동 — 영업 건 상세 · 대여 제품 목록 상세 · [검토·승인 > 승인 요청]
const LINK: Record<Alert["kind"], (id: number) => string> = {
  overdue: (id) => `/proposals/recommend?tab=deals&deal=${id}`,
  undecided: (id) => `/proposals/recommend?tab=deals&deal=${id}`,
  return_late: (id) => `/proposals/recommend?tab=rentals&deal=${id}`,
  approval: () => APPROVALS_URL,
};
const ICON: Record<Alert["kind"], { mark: string; tone: string }> = {
  overdue: { mark: "⏰", tone: "bg-red-500/15 text-red-600" },
  undecided: { mark: "💬", tone: "bg-amber-500/15 text-amber-700" },
  return_late: { mark: "📦", tone: "bg-red-500/15 text-red-600" },
  approval: { mark: "✅", tone: "bg-sky-500/15 text-sky-700" },
};

async function call(path: string, body?: unknown): Promise<AlertList | null> {
  try {
    const r = await fetch(`/api/sales-deals/${path}`, body === undefined ? { cache: "no-store" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return r.ok ? ((await r.json()) as AlertList) : null;
  } catch {
    return null;
  }
}

const timeOf = (iso: string) => new Date(iso).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });

/** 말풍선 목록 — 팝업과 종 창이 같이 쓴다 */
function Bubbles({ items, busy, onRead, onOpen }: {
  items: Alert[]; busy: boolean; onRead: (id: number) => void; onOpen: (a: Alert) => void;
}) {
  if (!items.length) return <p className="px-4 py-10 text-center text-[12.5px] text-foreground-subtle">알림이 없습니다.</p>;
  return (
    <ul className="flex flex-col gap-2.5 px-3 py-3">
      {items.map((a) => {
        const unread = !a.read_at;
        const icon = ICON[a.kind] ?? ICON.undecided;
        return (
          <li key={a.id} className={cn("flex items-end gap-2", !unread && "opacity-60")}>
            <span className={cn("grid h-8 w-8 shrink-0 place-items-center rounded-full text-[14px]", icon.tone)} aria-hidden>{icon.mark}</span>
            <div className={cn("min-w-0 flex-1 rounded-2xl rounded-bl-sm border px-3 py-2 text-[12.5px] shadow-sm",
              unread ? "border-red-500/30 bg-surface-raised" : "border-border bg-surface")}>
              <p className={cn("font-semibold", unread ? "text-red-600 dark:text-red-400" : "text-foreground")}>{a.title}</p>
              <p className="mt-0.5 leading-relaxed text-foreground-muted">{a.body}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-2">
                <button type="button" onClick={() => onOpen(a)} className="text-[12px] font-semibold text-accent hover:underline">
                  {a.kind === "approval" ? "검토·승인 열기 →" : "건 열기 →"}</button>
                {unread && (
                  <button type="button" disabled={busy} onClick={() => onRead(a.id)}
                          className="ml-auto h-7 rounded-lg bg-accent px-3 text-[12px] font-semibold text-white hover:brightness-105 disabled:opacity-50">읽음</button>
                )}
                {!unread && <span className="ml-auto text-[11px] text-foreground-subtle">{a.resolved ? "해결됨" : "읽음"}</span>}
              </div>
            </div>
            <span className="shrink-0 pb-1 text-[10.5px] text-foreground-subtle">{timeOf(a.created_at)}</span>
          </li>
        );
      })}
    </ul>
  );
}

export function SalesAlertBell({ collapsed }: { collapsed: boolean }) {
  const router = useRouter();
  const pathname = usePathname();
  const [data, setData] = useState<AlertList | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  // [×]로 닫음 — 하루 동안 팝업 안 띄움(종 숫자·창은 그대로). 서버에 기록하고, 응답 전에도 바로 닫는다
  const snooze = async () => {
    setData((d) => (d ? { ...d, snoozed: true } : d));
    const d = await call("alerts/snooze", {});
    if (d) setData(d);
  };
  const panelRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    const d = await call("alerts");
    if (d) setData(d);                                // snoozed — 하루가 지났으면 서버가 false 로 준다
  }, []);
  useEffect(() => {
    const first = window.setTimeout(() => void load(), 0);
    const t = window.setInterval(() => void load(), POLL_MS);
    const onFocus = () => { if (document.visibilityState === "visible") void load(); };
    document.addEventListener("visibilitychange", onFocus);
    return () => { window.clearTimeout(first); window.clearInterval(t); document.removeEventListener("visibilitychange", onFocus); };
  }, [load]);
  // 화면을 옮기면(입금 확인·예정일 기입 뒤 목록으로) 다시 확인 — 해결된 건은 서버가 닫는다
  useEffect(() => { const t = window.setTimeout(() => void load(), 0); return () => window.clearTimeout(t); }, [pathname, load]);
  // 종 창 — 바깥 누르면 닫힘(읽지 않은 팝업과 달리 지난 알림 보기용)
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (panelRef.current && !panelRef.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);

  async function read(ids: number[] | null) {
    setBusy(true);
    const d = await call("alerts/read", { ids });
    if (d) setData(d);
    setBusy(false);
  }
  function openDeal(a: Alert) {
    if (!a.read_at) void read([a.id]);
    setOpen(false);
    // 이미 제품 영업 화면이면 탭만 바꾸라는 신호도(승인 요청)
    if (a.kind === "approval" && pathname === "/proposals/recommend") window.dispatchEvent(new Event(OPEN_APPROVALS_EVENT));
    router.push((LINK[a.kind] ?? LINK.overdue)(a.deal_id));
  }

  const unread = data?.items.filter((a) => !a.read_at) ?? [];
  const count = data?.unread ?? 0;
  return (
    <>
      <button type="button" onClick={() => setOpen((v) => !v)} aria-label={count ? `알림 ${count}건` : "알림"} aria-expanded={open}
              title="알림"
              className={cn("relative grid h-8 w-8 shrink-0 place-items-center rounded-md hover:bg-sidebar-hover hover:text-sidebar-fg",
                count ? "text-red-500" : "text-sidebar-fg/80")}>
        <Icon name="bell" className="h-4 w-4" />
        {count > 0 && (
          <span className="absolute -right-1 -top-1 min-w-[17px] rounded-full bg-red-500 px-1 text-center text-[10px] font-bold leading-[17px] text-white">
            {count > 99 ? "99+" : count}</span>
        )}
      </button>

      {/* 종 창 — 지난 알림까지 */}
      {open && (
        <div ref={panelRef} role="dialog" aria-label="알림"
             className={cn("anim-fade-in-up fixed top-14 z-[65] flex max-h-[min(640px,calc(100vh-80px))] w-[380px] max-w-[calc(100vw-24px)] flex-col",
               "overflow-hidden rounded-2xl border border-border bg-background shadow-[0_30px_70px_-30px_rgba(15,30,70,0.55)]",
               collapsed ? "left-[68px]" : "left-[268px]")}>
          <AlertHead count={count} busy={busy} onReadAll={() => void read(null)} onClose={() => setOpen(false)} />
          <div className="scroll-thin min-h-0 flex-1 overflow-y-auto bg-foreground/[0.025]">
            <Bubbles items={data?.items ?? []} busy={busy} onRead={(id) => void read([id])} onOpen={openDeal} />
          </div>
        </div>
      )}

      {/* 읽지 않은 알림 팝업 — [읽음]·[모두 읽음]으로만 사라진다 */}
      {!open && !data?.snoozed && unread.length > 0 && (
        <div role="alertdialog" aria-modal="true" aria-label="읽지 않은 알림"
             className="anim-fade-in fixed inset-0 z-[70] grid place-items-center bg-black/40 px-4">
          <div className="anim-fade-in-up flex max-h-[min(680px,calc(100vh-48px))] w-full max-w-[460px] flex-col overflow-hidden rounded-2xl border border-border bg-background shadow-[0_30px_70px_-30px_rgba(15,30,70,0.55)]">
            <AlertHead count={unread.length} busy={busy} onReadAll={() => void read(null)} onClose={() => void snooze()} closeLabel="닫기(하루 동안 안 띄움)" />
            <p className="border-b border-border px-4 py-2 text-[12px] text-foreground-muted">
              [읽음]을 누르면 알림이 지워집니다. [×]로 닫으면 읽지 않은 채로 하루 동안 팝업이 뜨지 않고, 종에서 계속 볼 수 있습니다.
            </p>
            <div className="scroll-thin min-h-0 flex-1 overflow-y-auto bg-foreground/[0.025]">
              <Bubbles items={unread} busy={busy} onRead={(id) => void read([id])} onOpen={openDeal} />
            </div>
          </div>
        </div>
      )}
    </>
  );
}

function AlertHead({ count, busy, onReadAll, onClose, closeLabel = "닫기" }: {
  count: number; busy: boolean; onReadAll: () => void; onClose?: () => void; closeLabel?: string;
}) {
  return (
    <div className="flex items-center gap-2 border-b border-border px-4 py-3">
      <Icon name="bell" className="h-4 w-4 text-foreground-muted" />
      <h2 className="text-[14.5px] font-semibold text-foreground">알림</h2>
      {count > 0 && <span className="rounded-full bg-red-500 px-2 py-0.5 text-[11.5px] font-bold text-white">{count}</span>}
      {count > 1 && (
        <button type="button" disabled={busy} onClick={onReadAll}
                className="ml-auto h-7 rounded-lg border border-border px-2.5 text-[12px] font-semibold text-foreground hover:border-accent hover:text-accent disabled:opacity-50">모두 읽음</button>
      )}
      {onClose && (
        <button type="button" aria-label={closeLabel} title={closeLabel} onClick={onClose}
                className={cn("grid h-7 w-7 place-items-center rounded-md text-foreground-subtle hover:bg-foreground/5 hover:text-foreground", count <= 1 && "ml-auto")}>×</button>
      )}
    </div>
  );
}
