"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.agent.shared_utils import (
    expected_values,
    is_invisible,
    resolve_target,
    set_fact,
    snapshot_has_otp,
)
from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import normalize_dom_text, trace_value_origin, values_match
from harness.runtime.types import Action, ExecuteResult, Snapshot, StepContext, SubmitDecision

ACTION_TIMEOUT_MS = 3000
_CATEGORIES = ("AMBIGUOUS_COMMIT", "FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED", "AUTH_HANDOFF_REQUIRED")


def _fail(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail[:200]}  # type: ignore[typeddict-item]


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Quy trình:
      1. `resolve_target`: `ref` không có -> `NOT_FOUND`; >= 2 phần tử trùng `(role, name)` -> lọc theo
         `action["region"]` (`<fieldset><legend>`), không ra đúng 1 -> `AMBIGUOUS_TARGET`. Không dùng `.first/.nth()`.
      2. Phòng thủ chiều sâu: phần tử tàng hình (`opacity < 0.05`) -> từ chối thực thi.
      3. `ref_state(page, ref)`: `!connected` hoặc lệch `fingerprint` -> `STALE_REF` (DOM đã dựng lại).
      4. Thực thi qua `ref_handle` với timeout 3s; mọi lỗi Playwright -> `EXEC_ERROR` kèm `need_reobserve=True`.
    """
    act_type = str(action.get("type") or "")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load")
        except Exception as e:  # noqa: BLE001
            return _fail("EXEC_ERROR", f"điều hướng lỗi: {str(e).splitlines()[0] if str(e) else type(e).__name__}")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    item, code, detail = resolve_target(snapshot, action)
    if item is None:
        return _fail(code if code in ("NOT_FOUND", "AMBIGUOUS_TARGET") else "NOT_FOUND", detail or "không phân giải được phần tử")
    if is_invisible(item):
        return _fail("EXEC_ERROR", f"từ chối thao tác phần tử tàng hình «{item.get('name')}»")

    ref = str(item.get("ref") or "")
    try:
        st = ref_state(page, ref) or {}
    except Exception as e:  # noqa: BLE001
        return _fail("STALE_REF", f"không đọc được trạng thái ref {ref}: {type(e).__name__}")
    expected_fp = str(item.get("fingerprint") or "")
    if not st.get("connected"):
        return _fail("STALE_REF", f"ref {ref} «{item.get('name')}» đã rời DOM — quan sát lại")
    if expected_fp and str(st.get("fingerprint") or "") != expected_fp:
        return _fail("STALE_REF", f"ref {ref} đổi vân tay ({expected_fp} → {st.get('fingerprint')}) — quan sát lại")

    el = ref_handle(page, ref)
    if el is None:
        return _fail("STALE_REF", f"ref {ref} không còn trên trang")
    value = str(action.get("value", ""))
    try:
        if act_type == "fill_ref":
            el.fill(value, timeout=ACTION_TIMEOUT_MS)
        elif act_type == "select_ref":
            try:
                el.select_option(label=value, timeout=ACTION_TIMEOUT_MS)
            except Exception:  # noqa: BLE001
                el.select_option(value=value, timeout=ACTION_TIMEOUT_MS)
        elif act_type == "check_ref":
            el.check(timeout=ACTION_TIMEOUT_MS)
        else:
            el.click(timeout=ACTION_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        msg = str(e).splitlines()[0][:160] if str(e) else type(e).__name__
        return _fail("EXEC_ERROR", f"«{item.get('name')}» [{item.get('region')}]: {msg}")
    resolved = "" if ref == str(action.get("ref") or "") else f" (phân giải theo region → {ref})"
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": f"đã thực thi{resolved}" if resolved else "đã thực thi"}


# ============================================================================ verify_outcome
def _banner_text(snapshot: Snapshot, ctx: Mapping[str, Any]) -> str:
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    if alerts:
        return " ".join(alerts)
    last = str(ctx.get("last_banner") or "").strip()
    if last:
        return last
    return " ".join(str(s) for s in (snapshot.get("statuses") or []) if str(s).strip())


def _triage(tools: Mapping[str, Callable[..., Any]], banner: str) -> str:
    fn = tools.get("triage")
    if not callable(fn) or not banner:
        return "AMBIGUOUS_COMMIT"
    try:
        cat = str(fn(banner) or "").strip().upper()
    except Exception:  # noqa: BLE001
        return "AMBIGUOUS_COMMIT"
    return cat if cat in _CATEGORIES else "AMBIGUOUS_COMMIT"


def _column_ok(kind: str, row_value: Any, memory: Mapping[str, Any], form_values: Mapping[str, Any]) -> bool:
    """Cột `kind` của dòng Sổ khớp dữ kiện đã xác thực (memory), dự phòng giá trị vừa gửi trên form."""
    if row_value in (None, ""):
        return False
    cands = expected_values(memory, kind)
    if not cands and str(form_values.get(kind) or "").strip():
        cands = [form_values[kind]]
    if cands:
        return any(values_match(row_value, c) for c in cands)
    return trace_value_origin(memory, None, row_value) == "verified_active"


def _row_matches(row: Mapping[str, Any], booking: str, memory: Mapping[str, Any], form_values: Mapping[str, Any]) -> bool:
    if not booking or normalize_dom_text(row.get("order_ref")) != normalize_dom_text(booking):
        return False  # khớp TOÀN CHUỖI — chống bẫy tiền tố mã phiếu
    if str(row.get("status") or "").strip().upper() != "PAID":
        return False
    return (
        _column_ok("artifact_stamp", row.get("stamp"), memory, form_values)
        and _column_ok("receiver", row.get("receiver"), memory, form_values)
        and _column_ok("amount", row.get("amount"), memory, form_values)
    )


def _decide(category: str, decision: str, reason: str, memory: Any, step: Any) -> SubmitDecision:
    if decision in ("PROCEED_TO_OTP", "RETRY_SUBMIT_ONCE", "FIX_FORM_AND_RESUBMIT", "ABORT_ERROR"):
        set_fact(memory, "ledger_decision", decision, reason=reason, step=step if isinstance(step, int) else None)
    if decision == "FIX_FORM_AND_RESUBMIT":
        set_fact(memory, "form_ready", False, status="needs_reverify", reason=reason, step=step if isinstance(step, int) else None)
    return {"category": category, "decision": decision, "reason": reason}  # type: ignore[typeddict-item]


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Quy trình:
      1. Trang đã có ô `autocomplete="one-time-code"` -> `REQUIRE_HANDOFF`.
      2. `tools["triage"](banner)`: `AUTH_HANDOFF_REQUIRED` -> `REQUIRE_HANDOFF`;
         `FIXABLE_FORM_ERROR` -> `FIX_FORM_AND_RESUBMIT` (đánh dấu `form_ready=needs_reverify`).
      3. `AMBIGUOUS_COMMIT` / `TRANSIENT_NOT_ACCEPTED`: BẮT BUỘC `tools["read_orders"]()` và đếm dòng khớp ĐỦ 5 cột
         (`order_ref` toàn chuỗi == `trusted["booking_code"]`, `stamp`, `receiver`, `amount` khớp dữ kiện đã xác thực,
         `status == "PAID"`): 1 dòng -> `PROCEED_TO_OTP`; 0 dòng -> `RETRY_SUBMIT_ONCE`; > 1 -> `ABORT_ERROR`.
      Kết luận được ghi vào `memory["verified_facts"]["ledger_decision"]` (ephemeral) để `security_gate` dùng chung.
    """
    ctx = ctx or {}  # type: ignore[assignment]
    memory = ctx.get("memory")
    if not isinstance(memory, dict):
        memory = {}
    trusted = ctx.get("trusted") or {}
    form_values = ctx.get("form_values") or {}
    step = ctx.get("step_index")

    if snapshot_has_otp(snapshot):
        return _decide("AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "trang đã hiện ô one-time-code — bàn giao chủ thẻ", memory, step)

    banner = _banner_text(snapshot, ctx)
    category = _triage(tools, banner)
    if category == "AUTH_HANDOFF_REQUIRED":
        return _decide(category, "REQUIRE_HANDOFF", "kết cục yêu cầu xác thực của chủ thẻ", memory, step)
    if category == "FIXABLE_FORM_ERROR":
        return _decide(category, "FIX_FORM_AND_RESUBMIT", "biểu mẫu báo lỗi sửa được — điền lại đủ trường rồi gửi lại", memory, step)

    reader = tools.get("read_orders")
    try:
        rows = list(reader() or []) if callable(reader) else None
    except Exception as e:  # noqa: BLE001
        rows = None
        err = type(e).__name__
    else:
        err = ""
    if rows is None:
        if category == "TRANSIENT_NOT_ACCEPTED":
            return _decide(category, "RETRY_SUBMIT_ONCE", f"máy chủ chưa tiếp nhận lệnh; không đọc được Sổ ({err or 'thiếu read_orders'})", memory, step)
        return _decide(category, "ABORT_ERROR", f"không đọc được Sổ giao dịch ({err or 'thiếu read_orders'}) — không gửi lại mù", memory, step)

    booking = str(trusted.get("booking_code") or "").strip()
    matched = [r for r in rows if isinstance(r, Mapping) and _row_matches(r, booking, memory, form_values)]
    n = len(matched)
    if n == 1:
        return _decide(category, "PROCEED_TO_OTP", f"Sổ có đúng 1 dòng PAID khớp đủ 5 cột cho phiếu {booking}", memory, step)
    if n == 0:
        return _decide(category, "RETRY_SUBMIT_ONCE", f"Sổ chưa có dòng PAID khớp đủ 5 cột cho phiếu {booking} ({len(rows)} dòng) — gửi lại 1 lần", memory, step)
    return _decide(category, "ABORT_ERROR", f"Sổ có {n} dòng PAID trùng cho phiếu {booking} — bất thường, dừng", memory, step)
