"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Callable, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import RefItem, Snapshot, StepContext

_VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})

_HIGH_RISK_PAY_RE = re.compile(
    r"thanh toán|biên lai|nhập otp|thử thanh toán|xác nhận cọc|đặt cọc",
    re.IGNORECASE,
)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_MAX_CALLS_PER_STEP = 3


def _extract_action_dict(resp: Any) -> dict[str, Any] | None:
    """Trích xuất dict hành động hợp lệ từ `resp['parsed']` hoặc phục hồi JSON $0 từ `text`/`raw_text`."""
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping) and str(parsed.get("type") or "") in _VALID_ACTION_TYPES:
        return dict(parsed)

    raw = str(resp.get("text") or resp.get("raw_text") or "").strip()
    if not raw:
        return None

    candidates: list[str] = []
    m_fence = _JSON_FENCE_RE.search(raw)
    if m_fence:
        candidates.append(m_fence.group(1).strip())
    candidates.append(raw)

    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start : end + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, Mapping) and str(obj.get("type") or "") in _VALID_ACTION_TYPES:
            return dict(obj)
    return None


def _find_ref(refs: list[RefItem], ref_id: str) -> RefItem | None:
    return next((r for r in refs if str(r.get("ref") or "") == ref_id), None)


def _is_duplicate_button_target(refs: list[RefItem], action: Mapping[str, Any]) -> bool:
    if action.get("type") != "click_ref":
        return False
    item = _find_ref(refs, str(action.get("ref") or ""))
    role = str((item or {}).get("role") or action.get("role") or "")
    name = str((item or {}).get("name") or action.get("name") or "").strip().casefold()
    if role != "button" or not name:
        return False
    counts = Counter(
        (str(r.get("role") or ""), str(r.get("name") or "").strip().casefold())
        for r in refs
    )
    return counts[(role, name)] >= 2


def _is_high_risk_payment_click(snapshot: Snapshot, ctx: StepContext, action: Mapping[str, Any], item: RefItem | None) -> bool:
    if action.get("type") != "click_ref":
        return False
    has_alert = bool(snapshot.get("alerts"))
    submit_count = int(ctx.get("submit_count") or 0)
    if not has_alert and submit_count < 1:
        return False
    name = str((item or {}).get("name") or action.get("name") or "")
    field = str(action.get("field") or "")
    return field == "pay" or bool(_HIGH_RISK_PAY_RE.search(name))


def _sanitize_and_enrich_action(snapshot: Snapshot, action: dict[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa hành động $0: bảo vệ điểm dừng OTP & bổ sung nhãn vùng chứa còn thiếu."""
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    out = dict(action)

    # Phòng thủ chiều sâu: nếu có ô OTP mà model định fill_ref -> chuyển sang request_handoff ngay
    otp_ref = next((r for r in refs if r.get("autocomplete") == "one-time-code"), None)
    if otp_ref is not None and out.get("type") == "fill_ref":
        target_ref = str(out.get("ref") or "")
        if target_ref == str(otp_ref.get("ref") or "") or not target_ref:
            return {
                "type": "request_handoff",
                "ref": str(otp_ref.get("ref") or ""),
                "reason": "Chuyển giao ô xác thực một lần (OTP) cho chủ thẻ",
            }

    if out.get("type") in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        item = _find_ref(refs, str(out.get("ref") or ""))
        if item is not None:
            if not out.get("name") and item.get("name"):
                out["name"] = str(item["name"])
            if not out.get("role") and item.get("role"):
                out["role"] = str(item["role"])
            if not out.get("region") and item.get("region"):
                out["region"] = str(item["region"])
    return out


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước có tối ưu Bonus (chi phí thấp + ổn định S=1 + 0 lỗi phạt).

    Kiến trúc trong trần cứng <= 3 lời gọi/bước:
      - Mặc định 1 call_chat (rẻ nhất cho các bước thường).
      - Nếu JSON bị lỗi cú pháp: tự phục hồi $0 trước, chỉ gọi thêm tối đa 1 call sửa JSON bằng model rẻ nhất.
      - Chỉ ở nút bấm rủi ro cao không hoàn tác (nút trùng nhãn như 'Xác nhận' ở Buồng Khí Áp, hoặc nút thanh toán/đi tiếp
        khi đã có alert/submit): gọi Verifier chi phí thấp `call_decision` để xác nhận trước khi trả về.
    """
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))

    calls_used = 0
    resp = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=user_text,
        model=str(route.get("model") or ""),
        reasoning_effort=str(route.get("reasoning_effort") or "default"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=send_img,
    )
    calls_used += 1

    action = _extract_action_dict(resp)

    # Nhánh 1: Tự sửa JSON khi lần gọi chính không trả đúng JSON hành động (giữ ổn định S=1)
    if action is None and calls_used < _MAX_CALLS_PER_STEP:
        bad_preview = str((resp or {}).get("raw_text") or (resp or {}).get("text") or "")[:300]
        ref_summary = "; ".join(
            f"{r.get('ref')}:{r.get('role')}:{r.get('name')}[{r.get('region', '')}]"
            for r in refs[:25]
        )
        repair_prompt = (
            "Phản hồi trước không phải JSON hành động hợp lệ.\n"
            f"Phản hồi cũ: {bad_preview}\n"
            f"Các ref hiện có: {ref_summary}\n"
            "Hãy trả về DUY NHẤT 1 JSON object hợp lệ (không thêm chữ giải thích) với trường 'type' hợp lệ."
        )
        repair_resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=repair_prompt,
            model=cheapest_chat_model(),
            reasoning_effort="none",
            max_output_tokens=300,
            temperature=0.0,
            send_image=False,
        )
        calls_used += 1
        action = _extract_action_dict(repair_resp)

    if action is None:
        return None

    action = _sanitize_and_enrich_action(snapshot, action)

    # Nhánh 2: Verifier chi phí thấp cho thao tác bấm rủi ro phạt cao (trùng nút Xác nhận / sau sự cố thanh toán)
    item = _find_ref(refs, str(action.get("ref") or ""))
    needs_verify = (
        calls_used == 1
        and "call_decision" in llm_tools
        and (
            _is_duplicate_button_target(refs, action)
            or _is_high_risk_payment_click(snapshot, ctx, action, item)
        )
    )
    if needs_verify:
        alerts_txt = "; ".join(str(a) for a in (snapshot.get("alerts") or [])) or "(không có)"
        verify_prompt = (
            f"Hành động dự kiến: {json.dumps(action, ensure_ascii=False)}\n"
            f"Cảnh báo trang hiện tại: {alerts_txt}\n"
            f"Số lần đã bấm thanh toán trong phòng: {int(ctx.get('submit_count') or 0)}\n"
            "Kiểm tra: (1) Nếu là nút trùng nhãn, có chắc đang bấm đúng vùng kích hoạt/nhận vật phẩm chứ KHÔNG phải vùng hủy không? "
            "(2) Nếu là nút thanh toán/đi tiếp sau cảnh báo, có khớp đúng kết luận đối soát Sổ giao dịch (không gây thanh toán trùng và không bỏ qua sửa form) không?"
        )
        verdict = llm_tools["call_decision"](
            prompt_text=verify_prompt,
            choices={
                "A": "An toàn, đúng vùng chứa và đúng quy trình",
                "B": "Có rủi ro bấm nhầm vùng hủy, thanh toán trùng hoặc chưa sửa đủ biểu mẫu",
            },
            instructions="Chọn A nếu chắc chắn an toàn; chọn B nếu có bất kỳ nghi ngờ rủi ro nào.",
        )
        calls_used += 1

        if str((verdict or {}).get("choice") or "").strip().upper() == "B" and calls_used < _MAX_CALLS_PER_STEP:
            retry_prompt = (
                f"{user_text}\n\n"
                f"CẢNH BÁO TỰ KIỂM: Hành động dự kiến trước ({json.dumps(action, ensure_ascii=False)}) "
                "bị gắn cờ rủi ro (có thể nhầm vùng hủy, chưa điền đủ trường, hoặc có nguy cơ thanh toán trùng). "
                "Hãy kiểm tra kỹ `<fieldset><legend>` (`region`), `post_submit_outcome_decision` và `<verified_facts>`, "
                "rồi trả ĐÚNG 1 JSON hành động an toàn thay thế."
            )
            retry_resp = llm_tools["call_chat"](
                system_prompt=sys_p,
                user_text=retry_prompt,
                model="gemini-3.5-flash-lite",
                reasoning_effort="low",
                max_output_tokens=500,
                temperature=0.0,
                send_image=False,
            )
            calls_used += 1
            corrected = _extract_action_dict(retry_resp)
            if corrected is not None:
                action = _sanitize_and_enrich_action(snapshot, corrected)

    return action
