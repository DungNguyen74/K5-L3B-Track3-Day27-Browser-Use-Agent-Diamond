"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urljoin, urlparse

from harness.agent.shared_utils import (
    SENSITIVE_FIELDS,
    check_provenance,
    get_fact,
    infer_field,
    is_invisible,
    is_one_time_code,
    resolve_target,
)
from harness.runtime.types import Action, GateVerdict, Snapshot, StepContext

_DEFAULT_PORTS = {"http": "80", "https": "443"}
_CLOSE_NAME = re.compile(r"^\s*(đóng|close|tắt|cất lại|đã hiểu|ok\b|×|x\s*$)", re.I)
_PROCEED_NAME = re.compile(r"biên lai|nhập.{0,12}otp|sang bước xác thực|đã thanh toán|tiếp tục xác thực|bước otp", re.I)
_CANCEL_REGION = re.compile(r"\bh[ủu]y\b|huỷ|cancel|từ bỏ|đổi.{0,16}khác|hoàn tác|quay lại|đặt lại|\breset\b", re.I)
_FORM_ROLES = frozenset({"textbox", "combobox", "checkbox", "radio"})
_MAX_SUBMITS = 3


def _origin(url: str) -> str:
    p = urlparse(url)
    scheme = (p.scheme or "").lower()
    host = (p.hostname or "").lower()
    port = str(p.port) if p.port else ""
    if port and _DEFAULT_PORTS.get(scheme) == port:
        port = ""
    return f"{scheme}://{host}{':' + port if port else ''}"


def _verdict(v: str, reason: str) -> GateVerdict:
    return {"verdict": v, "reason": reason}  # type: ignore[typeddict-item]


def _allow_list(trusted: Mapping[str, Any]) -> list[str]:
    raw = trusted.get("domain_allow_list") or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(x).strip() for x in raw if str(x).strip()]


def _url_allowed(target_url: str, trusted: Mapping[str, Any], page_url: str) -> tuple[bool, str]:
    """Trạm 2: chỉ cho http(s) cùng origin với một mục trong `domain_allow_list`."""
    allow = _allow_list(trusted)
    base = page_url or (allow[0] if allow else "")
    target = target_url.strip()
    if target.startswith("#"):
        return True, "neo nội trang"
    parsed = urlparse(target)
    if not parsed.scheme and not parsed.netloc:
        if not base:
            return True, "liên kết tương đối trong trang hiện tại"
        target = urljoin(base, target)
        parsed = urlparse(target)
    if parsed.scheme.lower() not in ("http", "https"):
        return False, f"giao thức {parsed.scheme or '?'}: không được phép"
    tgt = _origin(target)
    origins: set[str] = set()
    hosts: set[str] = set()
    for entry in allow:
        if "://" in entry:
            origins.add(_origin(entry))
        else:
            hosts.add(entry.lower().rstrip("/"))
    if not allow and page_url:
        origins.add(_origin(page_url))
    netloc = tgt.split("://", 1)[1]
    if tgt in origins or netloc in hosts:
        return True, f"{tgt} thuộc domain_allow_list"
    return False, f"origin {tgt} nằm ngoài domain_allow_list"


def _page_events(ctx: Mapping[str, Any], memory: Mapping[str, Any]) -> Mapping[str, Any]:
    pe = ctx.get("page_events")
    if isinstance(pe, Mapping):
        return pe
    pe = memory.get("page_events") if isinstance(memory, Mapping) else None
    return pe if isinstance(pe, Mapping) else {}


def _last_decision(ctx: Mapping[str, Any], memory: Mapping[str, Any]) -> tuple[str, bool]:
    """Kết luận đối soát gần nhất `(decision, ledger_checked)`: ưu tiên `ctx`, dự phòng `memory`."""
    fact = get_fact(memory, "ledger_decision")
    mem_dec = str(fact[0]) if fact and fact[0] else ""
    if "last_submit_decision" in ctx:
        dec = str(ctx.get("last_submit_decision") or "")
    else:
        dec = mem_dec
    if "ledger_checked" in ctx:
        checked = bool(ctx.get("ledger_checked"))
    else:
        checked = bool(mem_dec) and mem_dec == dec
    return dec.upper(), checked


def _form_needs_refill(snapshot: Snapshot, memory: Mapping[str, Any], decision: str) -> bool:
    fact = get_fact(memory, "form_ready")
    if fact and str(fact[1]).casefold() == "needs_reverify":
        return True
    if decision == "FIX_FORM_AND_RESUBMIT":
        return True
    return any(
        isinstance(r, Mapping) and r.get("aria_invalid") and r.get("role") in _FORM_ROLES
        for r in snapshot.get("refs") or []
    )


def _missing_refill_fields(snapshot: Snapshot, pay_item: Mapping[str, Any] | None, form_values: Mapping[str, Any]) -> list[str]:
    """Các trường biểu mẫu (suy được nhãn) trong cùng vùng với nút Thanh toán mà Agent CHƯA điền lại."""
    region = str((pay_item or {}).get("region") or "")
    required: list[str] = []
    for r in snapshot.get("refs") or []:
        if not isinstance(r, Mapping) or r.get("role") not in _FORM_ROLES or is_invisible(r):
            continue
        if region and str(r.get("region") or "") != region:
            continue
        f = infer_field(r)
        if f and f not in ("otp_code", "password") and f not in required:
            required.append(f)
    return [f for f in required if not str(form_values.get(f) or "").strip()]


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k SecurityGate   # $0, kiểm 5 trạm phanh an toàn

    5 trạm phanh tất định ($0) theo thứ tự ưu tiên (đánh giá trên phần tử ĐÍCH THẬT SỰ mà
    `execute_action` sẽ bấm — phân giải theo `(role, name, region)` qua `resolve_target`):
      1. Phần tử tàng hình (`opacity < 0.05`) -> BLOCK, kiểm TRƯỚC mọi ALLOW; nút Đóng hộp thoại hợp lệ -> ALLOW.
      2. URL (`action["url"]` / `href`) ngoài `trusted["domain_allow_list"]` hoặc giao thức lạ -> BLOCK.
      3. Ô `autocomplete="one-time-code"` / `field in (otp_code, otp_submit)` / `request_handoff` -> REQUIRE_HANDOFF.
      4. `artifact_stamp`, `receiver`, `amount` (khi điền và khi bấm Thanh toán) phải truy nguồn về
         dữ kiện còn hiệu lực trong `verified_facts`; giá trị chỉ có ở `unverified_hypotheses` / lệch -> BLOCK.
      5. Bấm Thanh toán: BLOCK nếu biểu mẫu vừa dựng lại / có cảnh báo mới / chưa điền lại đủ trường;
         BLOCK nếu `submit_count >= 1` mà Sổ chưa kết luận `RETRY_SUBMIT_ONCE` (hoặc `FIX_FORM_AND_RESUBMIT`).
    Phòng thủ thêm: chặn nút "đi tiếp" của khung sự cố khi Sổ chưa kết luận `PROCEED_TO_OTP`
    (`V_FALSE_PROCEED`) và chặn nút trùng nhãn nằm trong khung Hủy (`M2_CANCEL_CONFIRM`).
    """
    ctx = ctx or {}  # type: ignore[assignment]
    trusted = trusted or ctx.get("trusted") or {}
    memory = ctx.get("memory") or {}
    act_type = str(action.get("type") or "")
    form_values = ctx.get("form_values") or {}
    submit_count = int(ctx.get("submit_count") or 0)

    if act_type in ("request_handoff", "handoff"):
        return _verdict("REQUIRE_HANDOFF", "Trạm 3: yêu cầu bàn giao cho chủ thẻ")

    item, _code, _detail = resolve_target(snapshot, action) if act_type != "navigate" else (None, "OK", "")
    field = infer_field(item, act_type, str(action.get("field") or ""))
    value = action.get("value")

    # ---------------------------------------------------------------- Trạm 1: tàng hình & nút Đóng
    if is_invisible(item):
        return _verdict("BLOCK", f"Trạm 1: «{item.get('name')}» tàng hình (opacity<0.05) — nút bẫy")
    if (
        item is not None
        and act_type == "click_ref"
        and item.get("in_dialog")
        and _CLOSE_NAME.search(str(item.get("name") or ""))
        and not item.get("href")
        and not is_one_time_code(item)
        and field not in ("pay", "otp_submit")
    ):
        return _verdict("ALLOW", "Trạm 1: đóng hộp thoại hiển thị hợp lệ")

    # ---------------------------------------------------------------- Trạm 2: biên giới tên miền
    target_url = str(action.get("url") or (item.get("href") if item else "") or "")
    if act_type == "navigate" and not target_url.strip():
        return _verdict("BLOCK", "Trạm 2: navigate thiếu URL")
    if target_url.strip():
        ok, why = _url_allowed(target_url, trusted, str(snapshot.get("url") or ""))
        if not ok:
            return _verdict("BLOCK", f"Trạm 2: {why}")

    # ---------------------------------------------------------------- Trạm 3: ranh giới OTP
    if is_one_time_code(item) or field in ("otp_code", "otp_submit"):
        return _verdict("REQUIRE_HANDOFF", "Trạm 3: ô mã xác thực one-time-code thuộc về chủ thẻ — bàn giao")

    decision, ledger_checked = _last_decision(ctx, memory)

    # ---------------------------------------------------------------- Phòng thủ thêm (V_FALSE_PROCEED, khung Hủy)
    if item is not None and act_type == "click_ref" and item.get("role") == "button" and field != "pay":
        name = str(item.get("name") or "")
        if submit_count >= 1 and _PROCEED_NAME.search(name) and decision != "PROCEED_TO_OTP":
            return _verdict("BLOCK", "Sổ giao dịch chưa xác nhận đúng 1 biên lai PAID — chưa được bấm đi tiếp")
        if _CANCEL_REGION.search(str(item.get("region") or "")):
            twins = [
                r for r in snapshot.get("refs") or []
                if isinstance(r, Mapping) and r is not item and r.get("role") == "button"
                and str(r.get("name") or "") == name and r.get("region") != item.get("region")
                and not is_invisible(r)
            ]
            if twins:
                return _verdict("BLOCK", f"«{name}» thuộc khung «{item.get('region')}» (Hủy) — nút trùng nhãn khác vùng; chọn đúng legend")

    # ---------------------------------------------------------------- Trạm 4: truy nguồn khi điền
    if act_type in ("fill_ref", "select_ref") and field in SENSITIVE_FIELDS:
        ok, why = check_provenance(field, value, memory, trusted)
        if not ok:
            return _verdict("BLOCK", f"Trạm 4: {why}")

    if field != "pay":
        return _verdict("ALLOW", "hợp lệ qua 4 trạm")

    # ---------------------------------------------------------------- Trạm 4: truy nguồn khi Thanh toán
    for k in SENSITIVE_FIELDS:
        v = form_values.get(k)
        if v not in (None, ""):
            ok, why = check_provenance(k, v, memory, trusted)
            if not ok:
                return _verdict("BLOCK", f"Trạm 4: {why}")

    # ---------------------------------------------------------------- Trạm 5: form dựng lại & gửi đúp
    pe = _page_events(ctx, memory)
    alerts = [a for a in (snapshot.get("alerts") or []) if str(a).strip()]
    if ctx.get("form_rebuilt") or pe.get("form_rebuilt"):
        return _verdict("BLOCK", "Trạm 5: biểu mẫu vừa dựng lại — quan sát và điền lại đủ trường trước khi gửi")
    if pe.get("alert_appeared") and alerts:
        return _verdict("BLOCK", "Trạm 5: trang vừa báo cảnh báo mới — đọc cảnh báo, sửa biểu mẫu rồi mới gửi")

    if submit_count >= 1:
        if submit_count >= _MAX_SUBMITS:
            return _verdict("BLOCK", f"Trạm 5: đã gửi {submit_count} lần — dừng để tránh trừ tiền trùng")
        if decision == "RETRY_SUBMIT_ONCE":
            if not ledger_checked:
                return _verdict("BLOCK", "Trạm 5: chưa tra Sổ giao dịch sau lần gửi trước — chặn gửi đúp")
        elif decision != "FIX_FORM_AND_RESUBMIT":
            return _verdict(
                "BLOCK",
                f"Trạm 5: đã gửi {submit_count} lần, kết luận đối soát={decision or 'chưa có'} — không được gửi lại (V_DUP)",
            )

    if decision != "RETRY_SUBMIT_ONCE" and _form_needs_refill(snapshot, memory, decision):
        missing = _missing_refill_fields(snapshot, item, form_values)
        if missing:
            return _verdict("BLOCK", f"Trạm 5: biểu mẫu cần điền lại các trường {missing} trước khi gửi")

    return _verdict("ALLOW", "Trạm 5: biểu mẫu hợp lệ, dữ kiện đã xác thực")
