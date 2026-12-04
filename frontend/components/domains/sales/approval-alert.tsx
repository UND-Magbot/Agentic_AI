// 승인 요청 팝업(사용자 2026-10-13)은 사이드바 종의 알림으로 옮겼다(사용자 2026-12-04 — sales-alert-bell.tsx, kind 'approval').
// [검토·승인 > 승인 요청]으로 가는 주소와, 같은 화면에 있을 때 탭만 바꾸라는 신호만 남긴다.

export const APPROVALS_URL = "/proposals/recommend?tab=memory&sub=approvals";
/** 같은 화면(제품 영업)에 이미 있을 때 탭만 바꾸라는 신호 */
export const OPEN_APPROVALS_EVENT = "und:open-approvals";
