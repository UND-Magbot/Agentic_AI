"use client";

// 금액 숫자 칸(사용자 2026-12-10) — 치는 중인 글자('12.', '0.0')를 그대로 두고 숫자로 넘긴다.
// 값을 바로 숫자로 되돌려 보여 주면 점이 사라져, 달러는 소수점을 칠 수 없고 원화는 '1500000.5' → 15000005 처럼 숫자가 붙었다.
// - decimals > 0(달러): 소수 그 자리까지만 받는다(발주서·견적서에 US$0.00 으로 찍히는 값과 같게).
// - decimals = 0(원화): 점·소수도 입력은 되지만 값은 원 미만을 버린다 — 엑셀에서 '1,500,000.00'을 붙여 넣어도 1,500,000.
//   칸을 벗어나면 버린 값으로 다시 보여 준다.
// 밖에서 값이 바뀌면(불러오기·되돌리기·저장 뒤) 그 값으로 다시 보여 준다.

import { useState, type InputHTMLAttributes } from "react";

export function parseAmount(text: string, decimals: number): number | null {
  const t = text.replace(/[,\s$₩]/g, "");
  if (t === "" || t === ".") return null;
  const n = Number(t);
  if (Number.isNaN(n)) return null;
  return decimals > 0 ? n : Math.trunc(n);
}

export function NumInput({ value, onValue, decimals, onBlur, ...rest }: Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & {
  value: number | null; onValue: (v: number | null) => void; decimals: number;
}) {
  const [text, setText] = useState(value == null ? "" : String(value));
  const [seen, setSeen] = useState(value);
  if (value !== seen) {                                     // 밖에서 바뀐 값 — 치는 중인 글자와 숫자가 다를 때만 바꿔 보여 준다
    setSeen(value);
    if (parseAmount(text, decimals) !== value) setText(value == null ? "" : String(value));
  }
  const pattern = decimals > 0 ? new RegExp(`^[$\\d,\\s]*(\\.\\d{0,${decimals}})?$`) : /^[₩\d,\s]*(\.\d*)?$/;
  return (
    <input {...rest} inputMode="decimal" value={text}
           onChange={(e) => {
             const t = e.target.value;
             if (!pattern.test(t)) return;                  // 글자·달러 소수 자리 넘침은 받지 않는다
             const v = parseAmount(t, decimals);
             setText(t);
             setSeen(v);
             onValue(v);
           }}
           onBlur={(e) => {
             if (decimals === 0 && text.includes(".")) setText(seen == null ? "" : String(seen));   // 원화 — 버린 값으로 보여 준다
             onBlur?.(e);
           }} />
  );
}
