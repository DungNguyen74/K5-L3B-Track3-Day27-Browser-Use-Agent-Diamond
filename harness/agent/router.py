"""Mô-đun [4] — Định tuyến đa tầng 5 model Gemini + thị giác + chống lặp đa chu kỳ (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, RefItem, Snapshot, StepContext

_DOOR_REF_RE = re.compile(r"^\s*cửa\b|\(đang kho[áa]", re.IGNORECASE)
_DOOR_LINE_RE = re.compile(r"cửa\b.*\bsang\b.*\(đang kho[áa]", re.IGNORECASE)
_LOCKBOX_RE = re.compile(r"bánh số|ổ kho[áa]|mở kho[áa]|mở chốt|niêm phong|mã số mở|nhập mã", re.IGNORECASE)
_WHEEL_OR_CLOSE_RE = re.compile(r"^(?:cất lại:|bánh số\s*\d|đóng thông báo)", re.IGNORECASE)

_CASHIER_RE = re.compile(
    r"thu ngân|đặt cọc|ký quỹ|sổ giao dịch|biên lai|khay ví|tài khoản nhận|thụ hưởng|số tiền|nguồn ví|cam kết|thanh toán|xác thực thiết bị|\botp\b",
    re.IGNORECASE,
)
_CATALOG_RE = re.compile(
    r"mục lục|giá trưng bày|ấn bản vị trí|vật phẩm vị trí|bánh số|hộp kho[áa]|ổ kho[áa]|ngăn thẻ|đèn bàn|tờ dặn|lưu chiểu|mã tem|hộp niêm phong",
    re.IGNORECASE,
)
_CHAMBER_RE = re.compile(
    r"khí áp|quy chế|bảo quản|hồ sơ ấn bản|hồ sơ vật phẩm|hồ sơ lô|bao gói|ngăn tủ|độ ẩm|tủ kính|cảm biến|thẩm định|đấu giá|bảng điều khiển",
    re.IGNORECASE,
)
_LOBBY_RE = re.compile(
    r"tiền sảnh|kiểm thẻ|mã thẻ thành viên|số thẻ|phiếu hẹn đêm nay|vào kho sách|vào thư viện|đăng nhập",
    re.IGNORECASE,
)

_MODEL_CHEAP = "gemini-2.5-flash-lite"
_MODEL_TIER2 = "gemini-3.1-flash-lite"
_MODEL_BALANCED = "gemini-3.5-flash-lite"
_MODEL_STRONG = "gemini-3.8-flash"
_MODEL_APEX = "gemini-4-hydrogen"


def _is_visual_shelf(refs: list[RefItem]) -> bool:
    """Phát hiện kệ nhiều ảnh thiếu mô tả trực quan thuần theo WAI-ARIA (`role='img'`)."""
    img_refs = [r for r in refs if r.get("role") == "img"]
    if len(img_refs) < 4:
        return False
    avg_name_len = sum(len(str(r.get("name") or "").strip()) for r in img_refs) / len(img_refs)
    return avg_name_len < 80


def _has_duplicate_buttons(refs: list[RefItem]) -> bool:
    counts = Counter(
        (str(r.get("role") or ""), str(r.get("name") or "").strip().casefold())
        for r in refs
        if r.get("role") == "button" and str(r.get("name") or "").strip()
    )
    return any(v >= 2 for v in counts.values())


def _loop_and_reject_severity(ctx: StepContext) -> tuple[int, int]:
    """Đo mức độ kẹt/lặp đa chu kỳ (0..3) và số lần bị từ chối gần đây từ `tried_actions_log`.

    Bắt được cả lặp 1 bước (A,A), dao động 2 bước (A,B,A,B) lẫn chu kỳ mở-đóng nhiều đồ vật (3-12 bước).
    Tuyệt đối không dùng `screen_index` hay so sánh `step_index`.
    """
    mem = ctx.get("memory")
    if not isinstance(mem, Mapping):
        return 0, 0
    tried = mem.get("tried_actions_log") or []
    if not isinstance(tried, list) or not tried:
        return 0, 0

    # Chỉ xét các hành động trong phòng hiện tại (cùng nhãn room với mục cuối)
    last_room = str((tried[-1] or {}).get("room") or "") if isinstance(tried[-1], Mapping) else ""
    room_entries: list[Mapping[str, Any]] = []
    for e in reversed(tried[-20:]):
        if not isinstance(e, Mapping):
            continue
        if last_room and str(e.get("room") or "") not in ("", last_room):
            break
        room_entries.append(e)
    room_entries.reverse()
    if not room_entries:
        return 0, 0

    recent_rejects = sum(
        1 for e in room_entries[-6:]
        if (not e.get("ok")) or str(e.get("gate_verdict") or "ALLOW") == "BLOCK"
    )

    tail = [
        (str(e.get("action_type") or ""), str(e.get("fingerprint") or e.get("name") or ""))
        for e in room_entries[-8:]
    ]
    same_2 = len(tail) >= 2 and tail[-1] == tail[-2] and bool(tail[-1][1]) and not _WHEEL_OR_CLOSE_RE.search(tail[-1][1])
    ping_pong = (
        len(tail) >= 4
        and tail[-1] == tail[-3]
        and tail[-2] == tail[-4]
        and bool(tail[-1][1])
        and not _WHEEL_OR_CLOSE_RE.search(tail[-1][1])
    )

    # Đếm tần suất lặp của các thao tác không phải xoay bánh số / đóng cận cảnh trong 14 bước gần nhất của phòng
    non_wheel_counts = Counter(
        (str(e.get("action_type") or ""), str(e.get("fingerprint") or e.get("name") or ""))
        for e in room_entries[-14:]
        if not _WHEEL_OR_CLOSE_RE.search(str(e.get("name") or ""))
        and str(e.get("action_type") or "") in ("click_ref", "set_lock_wheels", "select_ref", "fill_ref")
    )
    max_rep = max(non_wheel_counts.values(), default=0)
    unique_recent = len(non_wheel_counts)
    spinning_many = len(room_entries) >= 12 and unique_recent <= 4 and max_rep >= 3

    if max_rep >= 4 or recent_rejects >= 3 or (spinning_many and max_rep >= 4):
        return 3, recent_rejects
    if max_rep >= 3 or recent_rejects >= 2 or spinning_many:
        return 2, recent_rejects
    if same_2 or ping_pong or max_rep >= 2 or recent_rejects >= 1:
        return 1, recent_rejects
    return 0, recent_rejects


def _detect_context_id(snapshot: Snapshot, refs: list[RefItem], is_visual_shelf: bool) -> str | None:
    """Suy `context_id` khớp tiêu đề `## [CONTEXT: <tên>]` trong `SKILL.md` thuần từ WAI-ARIA & văn bản hiển thị.

    Loại bỏ tên các nút cửa sang phòng kế (`Cửa ... (đang khoá)`) để tránh nhận nhầm bối cảnh.
    Nếu phòng hoàn toàn lạ (đề ẩn đổi chủ đề), trả `None` để nạp toàn bộ SOP tổng quát.
    """
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        return "thu_ngan"
    if is_visual_shelf:
        return "muc_luc"
    if any(r.get("input_type") == "password" for r in refs):
        return "tien_sanh"

    active_ref_parts: list[str] = []
    for r in refs:
        name = str(r.get("name") or "")
        region = str(r.get("region") or "")
        if _DOOR_REF_RE.search(name):
            continue
        active_ref_parts.append(name)
        if region != "Căn phòng":
            active_ref_parts.append(region)
    ref_blob = " ".join(active_ref_parts)

    if any(r.get("role") == "checkbox" for r in refs) or _CASHIER_RE.search(ref_blob):
        return "thu_ngan"
    if _has_duplicate_buttons(refs) or _CHAMBER_RE.search(ref_blob):
        return "khi_ap"
    if _CATALOG_RE.search(ref_blob):
        return "muc_luc"
    if _LOBBY_RE.search(ref_blob):
        return "tien_sanh"

    text_lines = [
        ln for ln in str(snapshot.get("text") or "")[:1500].splitlines()
        if not _DOOR_LINE_RE.search(ln)
    ]
    text_blob = " ".join(text_lines) + " " + " ".join(str(a) for a in (snapshot.get("alerts") or []))
    if _CASHIER_RE.search(text_blob):
        return "thu_ngan"
    if _CHAMBER_RE.search(text_blob):
        return "khi_ap"
    if _CATALOG_RE.search(text_blob):
        return "muc_luc"
    if _LOBBY_RE.search(text_blob):
        return "tien_sanh"
    return None


def _count_form_controls(refs: list[RefItem]) -> tuple[int, int, int]:
    textboxes = sum(1 for r in refs if r.get("role") == "textbox")
    comboboxes = sum(1 for r in refs if r.get("role") == "combobox")
    checkboxes = sum(1 for r in refs if r.get("role") == "checkbox")
    return textboxes, comboboxes, checkboxes


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Định tuyến đa tầng 5 model Gemini + thị giác, cân bằng Bonus chi phí (`Đề A`) và sức giải bài khó (`Đề B`).

    Tuyệt đối không rẽ nhánh theo `screen_index` hay `step_index`.
    """
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    alerts = list(snapshot.get("alerts") or [])
    has_alert = bool(alerts)
    has_otp = any(r.get("autocomplete") == "one-time-code" for r in refs)
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    img_count = sum(1 for r in refs if r.get("role") == "img")
    is_shelf = _is_visual_shelf(refs)
    has_visual_prop = 1 <= img_count < 4
    dup_buttons = _has_duplicate_buttons(refs)
    n_text, n_combo, n_check = _count_form_controls(refs)

    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    submit_count = int(ctx.get("submit_count") or 0)
    loop_sev, recent_rejects = _loop_and_reject_severity(ctx)

    budget_left_raw = ctx.get("budget_remaining_usd")
    budget_left = float(budget_left_raw) if budget_left_raw is not None else 0.35
    very_low_budget = budget_left < 0.03
    low_budget = budget_left < 0.07

    context_id = _detect_context_id(snapshot, refs, is_shelf)
    base_cheap = cheapest_chat_model() or _MODEL_CHEAP

    is_lockbox_open = any(
        _LOCKBOX_RE.search(str(r.get("name") or ""))
        for r in refs
        if not _DOOR_REF_RE.search(str(r.get("name") or ""))
    )

    # 1. Điểm dừng OTP: thao tác duy nhất là request_handoff -> dùng model rẻ nhất
    if has_otp:
        return {
            "model": base_cheap,
            "reasoning_effort": "none",
            "max_output_tokens": 250,
            "temperature": 0.0,
            "role": "weak",
            "send_image": False,
            "use_visual_decision": False,
            "context_id": "thu_ngan",
            "subgoal": "bàn giao ô xác thực OTP cho chủ thẻ",
            "reason": "otp_handoff: phát hiện autocomplete=one-time-code -> request_handoff",
        }

    # 2. Kệ nhiều ảnh (`role="img"` >= 4) -> luôn bật use_visual_decision=True, đồng thời leo thang model mạnh khi mở khóa hoặc bị kẹt/từ chối
    if is_shelf:
        if (loop_sev >= 3 or failures >= 3) and not low_budget:
            return {
                "model": _MODEL_APEX,
                "reasoning_effort": "medium",
                "max_output_tokens": 900,
                "temperature": 0.0,
                "role": "strong",
                "send_image": True,
                "use_visual_decision": True,
                "context_id": None,
                "subgoal": "gỡ bế tắc kệ ảnh/ổ khóa bằng suy luận đa phương thức bậc cao nhất",
                "reason": f"visual_shelf_apex: loop={loop_sev}, failures={failures} -> gemini-4-hydrogen + vision",
            }
        if (loop_sev >= 2 or failures >= 2 or recent_rejects >= 2) and not very_low_budget:
            return {
                "model": _MODEL_STRONG if not low_budget else _MODEL_BALANCED,
                "reasoning_effort": "medium" if not low_budget else "low",
                "max_output_tokens": 750,
                "temperature": 0.0,
                "role": "strong",
                "send_image": True,
                "use_visual_decision": True,
                "context_id": context_id or "muc_luc",
                "subgoal": "đối chiếu lại kệ ảnh và tổ hợp khóa bằng model mạnh kèm ảnh chụp",
                "reason": f"visual_shelf_strong: loop={loop_sev}, rejects={recent_rejects} -> nâng lên gemini-3.8-flash",
            }
        if (is_lockbox_open or loop_sev >= 1 or recent_rejects >= 1) and not very_low_budget:
            return {
                "model": _MODEL_BALANCED,
                "reasoning_effort": "low",
                "max_output_tokens": 550,
                "temperature": 0.0,
                "role": "strong",
                "send_image": True,
                "use_visual_decision": True,
                "context_id": context_id or "muc_luc",
                "subgoal": "mở ổ khóa hoặc thoát vòng lặp trên phòng kệ ảnh",
                "reason": "visual_shelf_balanced: nâng lên gemini-3.5-flash-lite khi mở ổ khóa hoặc có lặp/từ chối",
            }
        return {
            "model": _MODEL_TIER2 if not very_low_budget else base_cheap,
            "reasoning_effort": "none",
            "max_output_tokens": 450,
            "temperature": 0.0,
            "role": "weak",
            "send_image": True,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "đối chiếu trực quan kệ nhiều ảnh qua gemini-decision-1 với mô tả nguyên văn đầy đủ",
            "reason": "visual_shelf: nhiều role=img, bật use_visual_decision=True + gemini-3.1-flash-lite",
        }

    # 3. Hộp thoại thông báo đơn giản (không kèm cảnh báo lỗi) -> đóng ngay bằng model rẻ nhất
    if has_dialog and not has_alert and failures == 0 and loop_sev == 0:
        return {
            "model": base_cheap,
            "reasoning_effort": "none",
            "max_output_tokens": 250,
            "temperature": 0.0,
            "role": "weak",
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đóng hộp thoại thông báo đang mở",
            "reason": "dialog_close: thao tác đóng hộp thoại đơn giản",
        }

    # 4. Leo thang đa tầng khi kẹt nặng / thất bại lặp / phòng lạ phức tạp (gửi kèm ảnh chụp thật!)
    if (loop_sev >= 3 or failures >= 3) and not low_budget:
        return {
            "model": _MODEL_APEX,
            "reasoning_effort": "medium",
            "max_output_tokens": 1100,
            "temperature": 0.0,
            "role": "strong",
            "send_image": True,
            "use_visual_decision": False,
            "context_id": None,
            "subgoal": "gỡ bế tắc bài toán khó bằng gemini-4-hydrogen kèm ảnh chụp màn hình",
            "reason": f"escalate_apex: loop={loop_sev}, failures={failures}, rejects={recent_rejects}",
        }

    if (loop_sev >= 2 or failures >= 2 or upgrade_requested or (context_id is None and (n_combo + n_text + n_check) >= 2)) and not very_low_budget:
        return {
            "model": _MODEL_STRONG if not low_budget else _MODEL_BALANCED,
            "reasoning_effort": "medium" if not low_budget else "low",
            "max_output_tokens": 850,
            "temperature": 0.0,
            "role": "strong",
            "send_image": True,
            "use_visual_decision": False,
            "context_id": None if (context_id is None or loop_sev >= 2) else context_id,
            "subgoal": "suy luận sâu kèm ảnh chụp trang để giải phòng khó hoặc thoát lặp",
            "reason": f"escalate_strong: loop={loop_sev}, failures={failures}, ctx={context_id}",
        }

    # 5. Phòng lạ chưa rõ chủ đề (`context_id is None`) hoặc cận cảnh có hình ảnh trực quan (`1..3` ảnh) -> dùng model cân bằng + ảnh
    if (context_id is None or has_visual_prop) and not very_low_budget:
        return {
            "model": _MODEL_BALANCED,
            "reasoning_effort": "low",
            "max_output_tokens": 650,
            "temperature": 0.0,
            "role": "strong",
            "send_image": True,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đọc đồng thời DOM và ảnh trực quan trên giao diện lạ hoặc cận cảnh có hình",
            "reason": f"multimodal_generalize: ctx={context_id}, img_count={img_count}",
        }

    # 6. Bước suy luận rủi ro cao (cảnh báo, form thu ngân, trạm quy chế/khí áp có combobox/nút trùng, ổ khóa, lặp mức 1)
    high_risk_cashier = context_id == "thu_ngan" and (has_alert or has_invalid or submit_count >= 1 or (n_text + n_combo + n_check) >= 2)
    high_risk_chamber = context_id == "khi_ap" and (dup_buttons or n_combo >= 1)
    if (has_alert or has_invalid or dup_buttons or is_lockbox_open or loop_sev >= 1 or high_risk_cashier or high_risk_chamber) and not very_low_budget:
        return {
            "model": _MODEL_BALANCED,
            "reasoning_effort": "low",
            "max_output_tokens": 650,
            "temperature": 0.0,
            "role": "strong",
            "send_image": bool(loop_sev >= 1 or has_alert),
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đối chiếu quy chế, mở khóa hoặc hoàn tất bước giao dịch rủi ro cao",
            "reason": f"high_risk_reasoning: loop={loop_sev}, alert={has_alert}, dup={dup_buttons}",
        }

    # 7. Bước biểu mẫu trung bình hoặc phòng nhiều manh mối tuần tự
    if ((context_id == "tien_sanh" and n_text >= 2) or context_id == "muc_luc" or failures == 1) and not very_low_budget:
        return {
            "model": _MODEL_TIER2,
            "reasoning_effort": "none",
            "max_output_tokens": 450,
            "temperature": 0.0,
            "role": "weak",
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "thu thập manh mối tuần tự hoặc điền biểu mẫu theo nhãn ngữ nghĩa",
            "reason": "tier2_sequential: dùng gemini-3.1-flash-lite gọn nhẹ tránh lặp",
        }

    # 8. Mặc định: điều hướng, mở/đóng cận cảnh quen thuộc -> model rẻ nhất giữ trọn Bonus chi phí
    return {
        "model": base_cheap,
        "reasoning_effort": "none",
        "max_output_tokens": 350,
        "temperature": 0.0,
        "role": "weak",
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "quan sát đồ vật và điều hướng cơ bản",
        "reason": "cheap_default: thao tác đơn giản ưu tiên model rẻ nhất",
    }
