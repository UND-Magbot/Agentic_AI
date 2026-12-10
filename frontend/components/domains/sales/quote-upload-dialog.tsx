"use client";

// 밖에서 고친 견적서 파일 첨부(사용자 2026-10-12, 영업팀 요청) — 영업 건 상세의 견적서 칸·견적서 탭이 같이 쓴다.
// ① 파일(엑셀·PDF) + 발행자 이니셜(기본 = 로그인 계정) → 올리면 AI 가 품목·금액을 읽는다
// ② 읽은 품목·발행번호를 확인·수정 → [이 내용으로 발행] = 견적서 발행 한 번(판 +1, 영업 건 금액 갱신).
//    발행번호는 견적서에 적힌 번호를 따른다(담당자가 고치면서 정한 번호). 적힌 번호가 없을 때만 새 번호 QT-이니셜+오늘-NN.
// ③ 발행하면 작성 상태도 올린 파일 내용으로 맞춘다(사용자 2026-10-15) — [견적서 고치기]·미리보기·AI 대화가 이어진다(끌 수 있음).
// ④ 대여 견적서는 대여 시작일을 한 번 더 확인해야 발행된다(사용자 2026-10-27) — 날짜를 고르거나 [확인]에 체크.
// ⑤ AI 판독이 실패하거나 이상하면 [버그 신고 후 넘어가기](사용자 2026-11-11) — 버그를 신고하고 발행 버튼을 연다.
//    품목이 덜 채워져도 이 파일 그대로 발행(빈 품명은 '품목 미확인', 수량 1, 단가 0) — 금액은 나중에 [견적서 고치기]·다시 올려 맞춘다.
import { useEffect, useState } from "react";

import { NumInput } from "@/components/domains/sales/num-input";
import { Icon } from "@/components/shared/ui/icon";
import { fileBugReport, readFailureContent } from "@/lib/shared/bug-report";
import { cn } from "@/lib/shared/utils";
import { req, REQ, REQ_SCOPE, ReqLabel, ReqMark } from "@/components/domains/sales/required";

type Item = { name: string; spec: string; qty: number | null; unit_price: number | null };
type Upload = { key: string; filename: string; mime: string; size: number };
type ReadResult = { status: "ok" | "unreadable" | "failed"; items: Item[]; supply_total?: number | null;
                    vat_included?: boolean | null; doc_no?: string | null; summary: string; template?: boolean };
type SyncPreview = { applies: boolean; template: boolean; changes: string[]; warnings: string[]; message: string;
                     /** 대여 견적서 — 개월 수(파일 기준)·지금 정해진 시작일 */
                     rental?: { months: number | null; start: string | null; free?: boolean };
                     /** 판매/대여가 작성 중인 견적과 다름 — 발행 막음 */
                     blocked?: string };

const ACCEPT = ".xlsx,.pdf";
const inputCls = "h-8 w-full min-w-0 rounded-md border border-border bg-surface px-2 text-[12.5px] outline-none focus:border-accent";
const won = (n: number) => n.toLocaleString("ko-KR");

function detail(d: unknown, fallback: string): string {
  const x = (d as { detail?: unknown })?.detail;
  return typeof x === "string" ? x : Array.isArray(x) ? "입력값을 확인해 주세요." : fallback;
}

/** 열 때만 렌더({open && <QuoteUploadDialog …/>}). uploadUrl = multipart 올리기, confirmUrl = JSON 발행. onDone 에 발행 응답. */
export function QuoteUploadDialog({ title, uploadUrl, confirmUrl, onDone, onClose, paidFull = false }: {
  title: string; uploadUrl: string; confirmUrl: string; onDone: (data: unknown) => void; onClose: () => void;
  /** 이어진 영업 건이 완납 — 발행 전에 한 번 확인(사용자 2026-10-26) */
  paidFull?: boolean;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [initials, setInitials] = useState("");
  const [upload, setUpload] = useState<Upload | null>(null);
  const [read, setRead] = useState<ReadResult | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [docNo, setDocNo] = useState("");
  const [sync, setSync] = useState<SyncPreview | null>(null);
  const [doSync, setDoSync] = useState(true);
  const [rentStart, setRentStart] = useState("");
  const [rentOk, setRentOk] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // 이미 있는 발행번호로 발행하려 할 때 팝업(사용자 2026-10-13) — [확인]이면 발행번호 칸으로 돌아가 고친다
  const [dupMsg, setDupMsg] = useState<string | null>(null);
  // 같은 영업 건에 같은 번호의 판이 있을 때 — 덮어쓸지 묻는 팝업(사용자 2026-10-13)
  const [overMsg, setOverMsg] = useState<string | null>(null);
  const [snNote, setSnNote] = useState<{ text: string; data: unknown } | null>(null);
  // 완납한 건에 발행 — [그래도 발행]을 누르면 이번 창에서는 다시 묻지 않는다
  const [paidAsk, setPaidAsk] = useState(false);
  const [paidOk, setPaidOk] = useState(false);
  // [버그 신고 후 넘어가기] 접수 번호 — 있으면 품목이 덜 채워져도 발행 버튼이 열린다
  const [forced, setForced] = useState<string | null>(null);
  // 파일을 끌어다 놓는 중(사용자 2026-10-16) — 끌어 놓으면 accept 가 안 걸러서 확장자를 직접 본다
  const [over, setOver] = useState(false);
  const pick = (f: File | undefined) => {
    if (!f) return;
    if (!/\.(xlsx|pdf)$/i.test(f.name)) { setError("엑셀(xlsx)이나 PDF 파일만 올릴 수 있습니다."); return; }
    setFile(f);
    setError(null);
  };

  // 발행자 이니셜 기본값 = 로그인 계정(내 정보) — 고칠 수 있음
  useEffect(() => {
    let alive = true;
    fetch("/api/my-profile", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (alive && d?.initials) setInitials((v) => v || String(d.initials)); }).catch(() => {});
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy && !dupMsg && !overMsg && !paidAsk) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, dupMsg, overMsg, paidAsk, onClose]);

  function closeDup() {
    setDupMsg(null);
    requestAnimationFrame(() => {
      const el = document.getElementById("qup-docno") as HTMLInputElement | null;
      el?.focus();
      el?.select();
    });
  }

  async function send() {
    if (!file) return;
    setBusy("올리고 AI 가 견적서를 읽는 중…");
    setError(null);
    try {
      const fd = new FormData();
      fd.append("file", file, file.name);
      const r = await fetch(uploadUrl, { method: "POST", body: fd });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(detail(d, "견적서를 올리지 못했습니다."));
      setUpload(d.upload as Upload);
      const rd = d.read as ReadResult;
      setRead(rd);
      setItems(rd.items.length ? rd.items : [{ name: "", spec: "", qty: 1, unit_price: null }]);
      setDocNo(rd.doc_no ?? "");
      const sp = (d.sync as SyncPreview | undefined) ?? null;
      setSync(sp);
      setRentStart(sp?.rental?.start ?? "");
      setRentOk(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "견적서를 올리지 못했습니다.");
    } finally {
      setBusy(null);
    }
  }

  async function issue(overwrite = false, paidConfirmed = paidOk) {
    if (!upload) return;
    if (paidFull && !paidConfirmed) { setPaidAsk(true); return; }
    if (!docNo.trim() && !/^[A-Za-z]{2}$/.test(initials.trim())) {
      setError("견적서에 발행번호가 없으면 발행자 이니셜을 영문 2자로 적어 주세요(예: LU) — 새 번호를 매깁니다.");
      return;
    }
    setOverMsg(null);
    setBusy(overwrite ? "교체하는 중…" : "발행하는 중…");
    setError(null);
    try {
      const r = await fetch(confirmUrl, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ upload, doc_no: docNo.trim(), initials: initials.trim().toUpperCase(),
                               // 무상 대여 — 비운 단가는 0(무상)으로(사용자 2026-11-09)
                               items: free ? items.map((x) => ({ ...x, unit_price: x.unit_price ?? 0 })) : items, overwrite,
                               sync: doSync, rental_start: rentStart || null, rental_checked: rentOk, forced: !!forced }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.status === 409) {
        const x = (d as { detail?: { overwrite?: boolean; message?: string } })?.detail;
        if (x && typeof x === "object" && x.overwrite) setOverMsg(x.message ?? "같은 발행번호의 견적서가 있습니다. 올린 파일로 교체할까요?");
        else setDupMsg(detail(d, "이미 존재하는 발행번호입니다. 견적서의 발행번호를 새 번호로 고쳐 주세요."));
        setBusy(null);
        return;
      }
      if (!r.ok) throw new Error(detail(d, "발행하지 못했습니다."));
      // S/N 을 새 품목 줄로 다시 짝지으며 맞는 품목이 없던 S/N 이 있으면 먼저 알린다(QA 2026-11-16)
      const sn = (d as { sn_note?: string })?.sn_note;
      if (sn) { setSnNote({ text: sn, data: d }); setBusy(null); return; }
      onDone(d);
    } catch (e) {
      setError(e instanceof Error ? e.message : "발행하지 못했습니다.");
      setBusy(null);
    }
  }

  async function reportAndSkip() {
    if (!upload) return;
    setBusy("버그 신고 중…");
    setError(null);
    try {
      const no = await fileBugReport(`[자동] 고친 견적서 파일 AI 판독 실패 — ${upload.filename}`, readFailureContent({
        where: `${title} (${confirmUrl.replace(/^\/api\//, "")})`, filename: upload.filename, storageKey: upload.key,
        status: read?.status, summary: read?.summary,
        lines: (read?.items ?? []).map((x) => [x.name, x.spec, `수량 ${x.qty ?? "?"}`, `단가 ${x.unit_price ?? "?"}`].filter(Boolean).join(" · ")),
      }));
      setForced(no || "신고됨");
    } catch (e) {
      setError(e instanceof Error ? e.message : "버그를 신고하지 못했습니다.");
    } finally {
      setBusy(null);
    }
  }

  const setItem = (i: number, patch: Partial<Item>) => setItems((xs) => xs.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const num = (s: string) => (s.trim() === "" ? null : Number(s.replace(/,/g, "")));
  const total = items.reduce((a, x) => a + (x.qty ?? 0) * (x.unit_price ?? 0), 0);
  const rental = sync?.rental ?? null;
  const free = !!rental?.free;
  const filled = items.length > 0 && items.every((x) => x.name.trim() && x.qty && x.qty > 0 && (free || x.unit_price != null));
  const why = sync?.blocked ? sync.blocked : !filled && !forced ? "품명·수량·단가를 모두 채워 주세요"
    : rental && !rentOk ? "대여 시작일을 확인해 주세요(날짜를 고르거나 확인에 체크)" : "";
  const SHOWN = 8;
  const today = new Date();
  const ymd = `${today.getFullYear()}${String(today.getMonth() + 1).padStart(2, "0")}${String(today.getDate()).padStart(2, "0")}`;

  return (
    <div role="dialog" aria-modal="true" aria-labelledby="qup-title"
         className="anim-fade-in fixed inset-0 z-50 grid place-items-center bg-black/40 px-4"
         onMouseDown={(e) => { if (e.target === e.currentTarget && !busy && !dupMsg && !overMsg) onClose(); }}
         onDragOver={(e) => e.preventDefault()} onDrop={(e) => e.preventDefault()}>
      <div className="anim-fade-in-up max-h-[90vh] w-full max-w-[760px] overflow-y-auto rounded-2xl border border-border bg-surface-raised p-5 text-[13px] shadow-[0_30px_70px_-30px_rgba(15,30,70,0.55)]">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id="qup-title" className="text-[15px] font-semibold text-foreground">{title}</h2>
            <p className="mt-1 text-[12.5px] text-foreground-muted">
              AI 가 만든 견적서를 밖에서 고쳤거나 따로 만든 견적서를, 고객에게 보낸 파일 그대로 올립니다. 견적서에 적힌 발행번호로 발행되고 영업 건 금액도 바뀝니다.
            </p>
          </div>
          <button type="button" onClick={onClose} disabled={!!busy} aria-label="닫기"
                  className="grid h-7 w-7 shrink-0 place-items-center rounded-sm text-foreground-subtle hover:bg-foreground/5 hover:text-foreground">
            <span aria-hidden className="text-[15px] leading-none">×</span>
          </button>
        </div>

        {!upload ? (
          <div className="mt-4 flex flex-col gap-3">
            <label
              onDragOver={(e) => { e.preventDefault(); if (!busy) setOver(true); }}
              onDragLeave={() => setOver(false)}
              onDrop={(e) => { e.preventDefault(); setOver(false); if (!busy) pick(e.dataTransfer.files?.[0]); }}
              className={cn("relative flex cursor-pointer flex-col items-center gap-1.5 rounded-xl border-2 border-dashed px-4 py-7 text-center transition-colors",
              over ? "border-accent bg-accent/[0.06]" : file ? "border-accent/60 bg-accent/[0.04]" : "border-border hover:border-foreground/25")}>
              <input type="file" accept={ACCEPT} className="sr-only" disabled={!!busy}
                     onChange={(e) => pick(e.target.files?.[0])} />
              <Icon name="paperclip" className="h-6 w-6 text-foreground-subtle" />
              {file ? <><b className="text-[14px] text-foreground">{file.name}</b><span className="text-[12px] text-foreground-subtle">{(file.size / 1024).toFixed(0)}KB · 다른 파일을 고르거나 끌어 놓으면 바꿉니다</span></>
                : <><b className="text-[14px] text-foreground">견적서 파일을 고르거나 여기에 끌어 놓으세요</b><span className="text-[12px] text-foreground-subtle">엑셀(xlsx) · PDF, 20MB 까지</span></>}
            </label>
            <label className="flex flex-col gap-1 text-[12.5px]">
              <span className="font-medium text-foreground">발행자 이니셜</span>
              <input value={initials} maxLength={2} placeholder="예: LU" disabled={!!busy} id="qup-initials"
                     onChange={(e) => setInitials(e.target.value.toUpperCase())} className={cn(inputCls, "h-9 w-32 uppercase")} />
              <span className="text-[11.5px] text-foreground-subtle">
                발행번호는 견적서에 적힌 번호를 그대로 씁니다. 견적서에 번호가 없을 때만 이 이니셜로 새 번호 QT-{(initials || "LU").toUpperCase()}{ymd}-NN 을 매깁니다.
              </span>
            </label>
          </div>
        ) : (
          <div className="mt-4 flex flex-col gap-3">
            <div className={cn("rounded-lg border px-3 py-2 text-[12.5px]",
              read?.status === "ok" ? "border-border bg-surface" : "border-amber-500/50 bg-amber-500/[0.06] text-amber-800 dark:text-amber-200")}>
              <b>{upload.filename}</b> — {read?.summary}
              {read?.vat_included && <span className="block text-amber-700 dark:text-amber-300">단가가 부가세 포함으로 적혀 있습니다 — 공급가액(부가세 제외)으로 고쳐 적어 주세요.</span>}
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[620px] text-[12.5px]">
                <thead>
                  <tr className="text-left text-[11.5px] text-foreground-subtle">
                    <th className="px-1 py-1 font-medium"><ReqMark>품명</ReqMark></th><th className="px-1 py-1 font-medium">규격</th>
                    <th className="w-[80px] px-1 py-1 font-medium"><ReqMark>수량</ReqMark></th>
                    <th className="w-[120px] px-1 py-1 font-medium">{free ? "단가(공급가)" : <ReqMark>단가(공급가)</ReqMark>}</th>
                    <th className="w-[110px] px-1 py-1 text-right font-medium">금액</th><th className="w-6" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {items.map((x, i) => (
                    <tr key={i}>
                      <td className="px-1 py-1"><input className={inputCls} {...REQ} value={x.name} aria-label={`${i + 1}번 품명`} placeholder="예: Magbot ATC"
                                                       onChange={(e) => setItem(i, { name: e.target.value })} /></td>
                      <td className="px-1 py-1"><input className={inputCls} value={x.spec} aria-label={`${i + 1}번 규격`} placeholder="예: TCV1 - MASTER T.C"
                                                       onChange={(e) => setItem(i, { spec: e.target.value })} /></td>
                      <td className="px-1 py-1"><input className={inputCls} {...REQ} inputMode="decimal" value={x.qty ?? ""}
                                                       aria-label={`${i + 1}번 수량`} onChange={(e) => setItem(i, { qty: num(e.target.value) })} /></td>
                      <td className="px-1 py-1"><NumInput decimals={0} className={inputCls} {...req(!free)} value={x.unit_price ?? null}
                                                          placeholder={free ? "무상" : undefined}
                                                          aria-label={`${i + 1}번 단가`} onValue={(v) => setItem(i, { unit_price: v })} /></td>
                      <td className="whitespace-nowrap px-1 py-1 text-right tabular-nums">{won((x.qty ?? 0) * (x.unit_price ?? 0))}</td>
                      <td className="px-1 py-1">
                        <button type="button" aria-label={`${i + 1}번 품목 빼기`} className="text-foreground-subtle hover:text-red-600"
                                onClick={() => setItems((xs) => xs.filter((_, j) => j !== i))}><Icon name="trash" className="h-4 w-4" /></button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <button type="button" className="inline-flex items-center gap-1 rounded border border-border px-2 py-0.5 text-[12px] text-foreground-muted hover:text-foreground"
                      onClick={() => setItems((xs) => [...xs, { name: "", spec: "", qty: 1, unit_price: null }])}>
                <Icon name="plus" className="h-3.5 w-3.5" /> 품목 추가
              </button>
              <span className="text-[13px]">
                합계(공급가액) <b className="tabular-nums">{won(total)}원</b>
                {read?.supply_total != null && Math.abs(read.supply_total - total) > 1 && (
                  <span className="ml-1.5 text-[12px] text-amber-700 dark:text-amber-300">· 견적서 공급가액 {won(read.supply_total)}원과 다름</span>
                )}
              </span>
            </div>
            {sync?.applies && (
              <div className="flex flex-col gap-1 rounded-lg border border-border bg-surface px-3 py-2 text-[12.5px]">
                <label className="flex items-center gap-2 font-medium">
                  <input type="checkbox" checked={doSync} disabled={!!busy} onChange={(e) => setDoSync(e.target.checked)} />
                  작성 상태도 이 파일 내용으로 바꾸기 (이어서 고칠 수 있게)
                </label>
                <span className="text-[11.5px] text-foreground-subtle">
                  {doSync ? sync.message : "끄면 발행 기록만 바뀌고, [견적서 고치기]·미리보기는 지금 작성 상태 그대로입니다."}
                </span>
                {doSync && sync.changes.length > 0 && (
                  <ul className="ml-4 list-disc text-[12px] text-foreground-muted">
                    {sync.changes.slice(0, SHOWN).map((c, i) => <li key={i} className="whitespace-pre-line">{c}</li>)}
                    {sync.changes.length > SHOWN && <li>외 {sync.changes.length - SHOWN}개</li>}
                  </ul>
                )}
                {doSync && sync.changes.length === 0 && <span className="text-[12px] text-foreground-muted">작성 상태와 달라진 점이 없습니다.</span>}
                {doSync && sync.warnings.map((w, i) => (
                  <span key={i} className="text-[12px] text-amber-700 dark:text-amber-300">※ {w}</span>
                ))}
              </div>
            )}
            {sync?.blocked && (
              <p className="rounded-lg border border-red-500/40 bg-red-500/[0.05] px-3 py-2 text-[12.5px] text-red-700 dark:text-red-300">{sync.blocked}</p>
            )}
            {rental && (
              <div className="flex flex-col gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/[0.05] px-3 py-2.5 text-[12.5px]">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-full bg-emerald-600 px-2 py-0.5 text-[11px] font-bold text-white">대여</span>
                  <b className="text-emerald-900 dark:text-emerald-200">대여 시작일 확인</b>
                  <span className="text-[11.5px] text-foreground-subtle">
                    대여 {rental.months ? `${rental.months}개월` : "개월 수 미정"} · 견적서 파일에는 시작일이 없어 발행 전에 한 번 더 확인합니다
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <label className="flex items-center gap-2">
                    <span className="font-medium">대여 시작일</span>
                    <input type="date" value={rentStart} disabled={!!busy} aria-label="대여 시작일"
                           onChange={(e) => { setRentStart(e.target.value); setRentOk(true); }}
                           className={cn(inputCls, "w-40 border-emerald-500/40")} />
                  </label>
                  <label className="flex items-center gap-2">
                    <input type="checkbox" checked={rentOk} disabled={!!busy} onChange={(e) => setRentOk(e.target.checked)} />
                    {rentStart ? "이 시작일로 확인했습니다" : "시작일은 아직 미정으로 둡니다"}
                  </label>
                </div>
                <span className="text-[11.5px] text-foreground-subtle">
                  발행하면 이 날짜가 영업 건의 대여 시작일이 되고 끝나는 날을 다시 계산합니다. 비워 두면 미정 — 나중에 영업 건 화면에서 정할 수 있습니다.
                </span>
              </div>
            )}
            <div className="flex flex-col gap-1.5 rounded-lg border border-border bg-surface px-3 py-2 text-[12.5px]">
              <label className="flex flex-wrap items-center gap-2">
                <span className="font-medium">발행번호</span>
                <input value={docNo} maxLength={40} disabled={!!busy} onChange={(e) => setDocNo(e.target.value)} id="qup-docno"
                       placeholder="견적서에 적힌 번호(예: QT-LU20261012-03)" className={cn(inputCls, "w-64 font-mono")} aria-label="발행번호" />
                <span className="text-[11.5px] text-foreground-subtle">
                  {read?.doc_no ? "견적서에서 읽은 번호 — 다르면 고쳐 주세요" : "견적서에서 번호를 찾지 못했습니다 — 적거나 비워 두면 새 번호"}
                </span>
              </label>
              {!docNo.trim() && (
                <label className={cn("flex flex-wrap items-center gap-2", REQ_SCOPE)}>
                  <ReqLabel>발행자 이니셜</ReqLabel>
                  <input {...REQ} value={initials} maxLength={2} disabled={!!busy} onChange={(e) => setInitials(e.target.value.toUpperCase())}
                         className={cn(inputCls, "w-24 uppercase")} aria-label="발행자 이니셜" />
                  <span className="text-[11.5px] text-foreground-subtle">→ 새 번호 QT-{(initials || "??").toUpperCase()}{ymd}-NN</span>
                </label>
              )}
            </div>
          </div>
        )}

        {error && <p className="mt-3 text-[12.5px] text-red-600">{error}</p>}
        <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
          {busy && <span className="mr-auto text-[12.5px] text-foreground-muted">{busy}</span>}
          <button type="button" onClick={onClose} disabled={!!busy} className="h-9 rounded-lg border border-border px-4 text-[13px]">취소</button>
          {!upload ? (
            <button type="button" disabled={!file || !!busy} onClick={() => void send()}
                    className="h-9 rounded-lg bg-accent px-5 text-[13px] font-semibold text-white hover:brightness-105 disabled:opacity-50">
              올리고 읽기
            </button>
          ) : (
            <>
              {forced && !busy && (
                <span className="mr-auto text-[12px] text-amber-700 dark:text-amber-300">
                  버그 신고 {forced} 접수 — 품목이 덜 채워져도 이 파일 그대로 발행할 수 있습니다(빈 품명은 &lsquo;품목 미확인&rsquo;, 금액은 나중에 맞춤).
                </span>
              )}
              {/* AI 판독이 실패하거나 이상할 때 — 버그를 신고하고 발행 버튼을 연다(사용자 2026-11-11) */}
              {!forced && (
                <button type="button" disabled={!!busy} onClick={() => void reportAndSkip()}
                        title="AI 가 품목을 잘못 읽었거나 못 읽었으면 — 버그를 신고하고, 품목이 덜 채워져도 이 파일 그대로 발행할 수 있게 합니다"
                        className="h-9 rounded-lg border border-amber-500/60 px-4 text-[13px] font-semibold text-amber-700 hover:bg-amber-500/10 disabled:opacity-50 dark:text-amber-300">
                  버그 신고 후 넘어가기
                </button>
              )}
              <button type="button" disabled={!!why || !!busy} onClick={() => void issue()}
                      title={why}
                      className="h-9 rounded-lg bg-accent px-5 text-[13px] font-semibold text-white hover:brightness-105 disabled:opacity-50">
                {docNo.trim() ? `${docNo.trim()} 로 발행` : "이 내용으로 발행 (새 번호)"}
              </button>
            </>
          )}
        </div>
      </div>
      {dupMsg && (
        <div role="alertdialog" aria-modal="true" aria-labelledby="qup-dup-title" aria-describedby="qup-dup-msg"
             className="anim-fade-in fixed inset-0 z-[60] grid place-items-center bg-black/30 px-4">
          <div className="anim-fade-in-up w-full max-w-[420px] rounded-2xl border border-border bg-surface-raised p-5 text-[13px] shadow-[0_30px_70px_-30px_rgba(15,30,70,0.55)]">
            <h3 id="qup-dup-title" className="text-[15px] font-semibold text-red-600">이미 존재하는 발행번호</h3>
            <p id="qup-dup-msg" className="mt-2 text-[13px] leading-relaxed text-foreground">{dupMsg}</p>
            <p className="mt-1 text-[12px] text-foreground-muted">다른 영업 건에서 쓴 번호로는 발행할 수 없습니다. 견적서의 발행번호를 고쳐 주세요(비워 두면 이니셜로 새 번호를 매깁니다).</p>
            <div className="mt-4 flex justify-end">
              <button type="button" autoFocus onClick={closeDup}
                      className="h-9 rounded-lg bg-accent px-5 text-[13px] font-semibold text-white hover:brightness-105">확인</button>
            </div>
          </div>
        </div>
      )}
      {paidAsk && (
        <div role="alertdialog" aria-modal="true" aria-labelledby="qup-paid-title"
             className="anim-fade-in fixed inset-0 z-[60] grid place-items-center bg-black/30 px-4">
          <div className="anim-fade-in-up w-full max-w-[440px] rounded-2xl border border-border bg-surface-raised p-5 text-[13px] shadow-[0_30px_70px_-30px_rgba(15,30,70,0.55)]">
            <h3 id="qup-paid-title" className="text-[15px] font-semibold text-amber-700 dark:text-amber-300">완납한 건입니다</h3>
            <p className="mt-2 text-[13px] leading-relaxed text-foreground">완납한 건입니다. 새로 발행해도 이 건의 견적 금액·품목은 바뀌지 않고 견적서 목록에만 남습니다. 추가 주문이면 새 영업 건으로 만들어 주세요.</p>
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" autoFocus onClick={() => setPaidAsk(false)}
                      className="h-9 rounded-lg border border-border px-4 text-[13px] font-semibold hover:bg-foreground/5">취소</button>
              <button type="button" onClick={() => { setPaidAsk(false); setPaidOk(true); void issue(false, true); }}
                      className="h-9 rounded-lg bg-amber-600 px-5 text-[13px] font-semibold text-white hover:brightness-105">그래도 발행</button>
            </div>
          </div>
        </div>
      )}
      {snNote && (
        <div role="alertdialog" aria-modal="true" aria-labelledby="qup-sn-title"
             className="anim-fade-in fixed inset-0 z-[60] grid place-items-center bg-black/30 px-4">
          <div className="anim-fade-in-up w-full max-w-[460px] rounded-2xl border border-border bg-surface-raised p-5 text-[13px] shadow-[0_30px_70px_-30px_rgba(15,30,70,0.55)]">
            <h3 id="qup-sn-title" className="text-[15px] font-semibold text-amber-700 dark:text-amber-300">발행했습니다 — S/N 확인</h3>
            <p className="mt-2 text-[13px] leading-relaxed text-foreground">{snNote.text}</p>
            <p className="mt-1 text-[12px] text-foreground-muted">새 견적서 품목에 맞는 S/N 은 그 품목으로 옮겼습니다. 빈 칸은 영업 건 상세의 S/N 등록에서 채울 수 있습니다.</p>
            <div className="mt-4 flex justify-end">
              <button type="button" autoFocus onClick={() => { const d = snNote.data; setSnNote(null); onDone(d); }}
                      className="h-9 rounded-lg bg-accent px-5 text-[13px] font-semibold text-white hover:brightness-105">확인</button>
            </div>
          </div>
        </div>
      )}
      {overMsg && (
        <div role="alertdialog" aria-modal="true" aria-labelledby="qup-over-title" aria-describedby="qup-over-msg"
             className="anim-fade-in fixed inset-0 z-[60] grid place-items-center bg-black/30 px-4">
          <div className="anim-fade-in-up w-full max-w-[440px] rounded-2xl border border-border bg-surface-raised p-5 text-[13px] shadow-[0_30px_70px_-30px_rgba(15,30,70,0.55)]">
            <h3 id="qup-over-title" className="text-[15px] font-semibold text-amber-700 dark:text-amber-300">같은 발행번호의 견적서가 있습니다</h3>
            <p id="qup-over-msg" className="mt-2 text-[13px] leading-relaxed text-foreground">{overMsg}</p>
            <ul className="mt-2 list-disc space-y-0.5 pl-5 text-[12px] text-foreground-muted">
              <li>번호·판은 그대로이고, 그 판을 받으면 올린 파일이 나가며 품목·금액도 올린 파일 기준으로 바뀝니다.</li>
              <li>교체 전 파일은 보관되어 견적서 카드의 &lsquo;교체 전&rsquo;에서 다시 받을 수 있습니다.</li>
              <li>따로 남기려면 [취소]를 누르고 발행번호를 바꿔 올려 주세요(새 판이 됩니다).</li>
            </ul>
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" onClick={() => { setOverMsg(null); closeDup(); }}
                      className="h-9 rounded-lg border border-border px-4 text-[13px] font-semibold hover:bg-foreground/5">취소</button>
              <button type="button" autoFocus onClick={() => void issue(true, true)}
                      className="h-9 rounded-lg bg-amber-600 px-5 text-[13px] font-semibold text-white hover:brightness-105">교체</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
