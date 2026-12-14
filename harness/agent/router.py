"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, RefItem, Snapshot, StepContext

_CASHIER_RE = re.compile(
    r"thu ngân|đặt cọc|sổ giao dịch|biên lai|khay ví|tài khoản nhận|số tiền|nguồn ví|cam kết|thanh toán|cổng chính|xác thực thiết bị|\botp\b",
    re.IGNORECASE,
)
_CATALOG_RE = re.compile(
    r"mục lục|giá trưng bày|ấn bản vị trí|bánh số|hộp kho[áa] đồng|ổ kho[áa] đồng|ngăn thẻ|đèn bàn|tờ dặn|lưu chiểu|mã tem",
    re.IGNORECASE,
)
_CHAMBER_RE = re.compile(
    r"khí áp|quy chế|bảo quản|hồ sơ ấn bản|hồ sơ vật phẩm|bao gói|ngăn tủ|độ ẩm|tủ kính|cảm biến",
    re.IGNORECASE,
)
_LOBBY_RE = re.compile(
    r"tiền sảnh|kiểm thẻ|mã thẻ thành viên|số thẻ|phiếu hẹn đêm nay|vào kho sách|vào thư viện",
    re.IGNORECASE,
)

_MODEL_CHEAP = "gemini-2.5-flash-lite"
_MODEL_TIER2 = "gemini-3.1-flash-lite"
_MODEL_BALANCED = "gemini-3.5-flash-lite"
_MODEL_STRONG = "gemini-3.8-flash"


def _is_visual_shelf(refs: list[RefItem]) -> bool:
    """Phát hiện kệ nhiều ảnh thiếu mô tả trực quan thuần theo WAI-ARIA (`role='img'`)."""
    img_refs = [r for r in refs if r.get("role") == "img"]
    if len(img_refs) < 4:
        return False
    # Ảnh có alt dài chi tiết thì kênh chữ đã đủ; kệ ảnh thường có alt ngắn dạng nhãn vị trí.
    avg_name_len = sum(len(str(r.get("name") or "").strip()) for r in img_refs) / len(img_refs)
    return avg_name_len < 80


def _has_duplicate_buttons(refs: list[RefItem]) -> bool:
    counts = Counter(
        (str(r.get("role") or ""), str(r.get("name") or "").strip().casefold())
        for r in refs
        if r.get("role") == "button" and str(r.get("name") or "").strip()
    )
    return any(v >= 2 for v in counts.values())


def _detect_context_id(snapshot: Snapshot, refs: list[RefItem], is_visual_shelf: bool) -> str | None:
    """Suy `context_id` khớp tiêu đề `## [CONTEXT: <tên>]` trong `SKILL.md` thuần từ WAI-ARIA & văn bản hiển thị."""
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        return "thu_ngan"
    if is_visual_shelf:
        return "muc_luc"
    if any(r.get("input_type") == "password" for r in refs):
        return "tien_sanh"

    blob_parts = [str(snapshot.get("text") or "")[:1500]]
    blob_parts.extend(str(a) for a in (snapshot.get("alerts") or []))
    for r in refs:
        blob_parts.append(str(r.get("name") or ""))
        blob_parts.append(str(r.get("region") or ""))
    blob = " ".join(blob_parts)

    # Ưu tiên tín hiệu cấu trúc + ngữ nghĩa đặc trưng của từng khu vực
    if _CASHIER_RE.search(blob) or any(r.get("role") == "checkbox" for r in refs):
        return "thu_ngan"
    if _CHAMBER_RE.search(blob) or _has_duplicate_buttons(refs):
        return "khi_ap"
    if _CATALOG_RE.search(blob):
        return "muc_luc"
    if _LOBBY_RE.search(blob):
        return "tien_sanh"
    return None


def _count_form_controls(refs: list[RefItem]) -> tuple[int, int, int]:
    textboxes = sum(1 for r in refs if r.get("role") == "textbox")
    comboboxes = sum(1 for r in refs if r.get("role") == "combobox")
    checkboxes = sum(1 for r in refs if r.get("role") == "checkbox")
    return textboxes, comboboxes, checkboxes


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini tối ưu cân bằng Chính xác (A), Ổn định (S) và Chi phí thưởng (+5 khi avg <= 0.5*T0).

    Tuyệt đối không rẽ nhánh theo `screen_index` hay `step_index`.
    """
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    alerts = list(snapshot.get("alerts") or [])
    has_alert = bool(alerts)
    has_otp = any(r.get("autocomplete") == "one-time-code" for r in refs)
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    is_shelf = _is_visual_shelf(refs)
    dup_buttons = _has_duplicate_buttons(refs)
    n_text, n_combo, n_check = _count_form_controls(refs)

    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    submit_count = int(ctx.get("submit_count") or 0)
    budget_left = ctx.get("budget_remaining_usd")
    low_budget = budget_left is not None and float(budget_left) < 0.04

    context_id = _detect_context_id(snapshot, refs, is_shelf)
    base_cheap = cheapest_chat_model() or _MODEL_CHEAP

    # 1. Điểm dừng OTP: thao tác duy nhất là request_handoff -> dùng model rẻ nhất, tắt reasoning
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
            "reason": "otp_handoff: phát hiện autocomplete=one-time-code, dùng model nhẹ để gọi request_handoff",
        }

    # 2. Kệ nhiều ảnh thiếu mô tả trực quan -> kích hoạt công cụ thị giác gemini-decision-1
    if is_shelf:
        return {
            "model": base_cheap,
            "reasoning_effort": "none",
            "max_output_tokens": 400,
            "temperature": 0.0,
            "role": "weak",
            "send_image": True,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "đối chiếu trực quan kệ nhiều ảnh qua công cụ thị giác",
            "reason": "visual_shelf: nhiều phần tử role=img, bật use_visual_decision=True (gemini-decision-1)",
        }

    # 3. Hộp thoại nổi thông thường (không kèm cảnh báo lỗi) -> đóng ngay bằng model rẻ nhất
    if has_dialog and not has_alert and failures == 0:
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
            "reason": "dialog_close: thao tác đóng hộp thoại đơn giản, ưu tiên model rẻ nhất",
        }

    # 4. Nâng bậc khẩn cấp khi thất bại lặp lại hoặc có yêu cầu nâng cấp
    if (failures >= 3 or (upgrade_requested and failures >= 2)) and not low_budget:
        return {
            "model": _MODEL_STRONG,
            "reasoning_effort": "medium",
            "max_output_tokens": 900,
            "temperature": 0.0,
            "role": "strong",
            "send_image": False,
            "use_visual_decision": False,
            "context_id": None,  # nạp toàn bộ SKILL.md để gỡ kẹt
            "subgoal": "gỡ kẹt sau nhiều lần thất bại liên tiếp",
            "reason": f"escalate_strong: consecutive_failures={failures}, nâng lên gemini-3.8-flash",
        }

    if (failures >= 2 or upgrade_requested) and not low_budget:
        return {
            "model": _MODEL_BALANCED,
            "reasoning_effort": "low",
            "max_output_tokens": 700,
            "temperature": 0.0,
            "role": "strong",
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "điều chỉnh hành động sau cảnh báo hoặc lỗi liên tiếp",
            "reason": f"escalate_balanced: failures={failures}, upgrade={upgrade_requested}",
        }

    # 5. Bước suy luận nhiều ràng buộc / rủi ro phạt cao (trạm khí áp có nút trùng tên, cảnh báo, form thu ngân, sau submit)
    high_risk_cashier = context_id == "thu_ngan" and (has_alert or has_invalid or submit_count >= 1 or (n_text + n_combo + n_check) >= 2)
    high_risk_chamber = context_id == "khi_ap" and (dup_buttons or n_combo >= 1)
    if (has_alert or has_invalid or dup_buttons or high_risk_cashier or high_risk_chamber) and not low_budget:
        return {
            "model": _MODEL_BALANCED,
            "reasoning_effort": "low",
            "max_output_tokens": 600,
            "temperature": 0.0,
            "role": "strong",
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đối chiếu quy chế hoặc hoàn tất bước giao dịch rủi ro cao",
            "reason": "high_risk_reasoning: dùng gemini-3.5-flash-lite (reasoning=low) để giữ S=1 và 0 lỗi phạt",
        }

    # 6. Bước biểu mẫu trung bình (đăng nhập biến thể hoặc có 1 lỗi nhẹ)
    if ((context_id == "tien_sanh" and n_text >= 2) or failures == 1) and not low_budget:
        return {
            "model": _MODEL_TIER2,
            "reasoning_effort": "none",
            "max_output_tokens": 400,
            "temperature": 0.0,
            "role": "weak",
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "điền biểu mẫu theo nhãn ngữ nghĩa hoặc xử lý lỗi đơn lẻ",
            "reason": "tier2_form: dùng gemini-3.1-flash-lite gọn nhẹ cho biểu mẫu biến thể",
        }

    # 7. Mặc định: bước điều hướng, mở/đóng cận cảnh, đọc văn bản đơn giản -> model rẻ nhất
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
        "reason": "cheap_default: thao tác đơn giản ưu tiên gemini-2.5-flash-lite tối ưu chi phí Bonus",
    }
