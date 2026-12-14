"""Mô-đun [6] — Vòng suy luận phối hợp Đa Model & Đa Phương Thức có đo lường (`harness/agent/agent_loop.py`)."""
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
    r"thanh toán|biên lai|nhập otp|thử thanh toán|xác nhận cọc|đặt cọc|ký quỹ|chuyển cọc|gửi lệnh",
    re.IGNORECASE,
)
_STAMP_OR_WALLET_COMBO_RE = re.compile(r"mã tem|mã lô|nguồn ví|tài khoản nguồn", re.IGNORECASE)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_STRONG_MODELS = frozenset({"gemini-3.8-flash", "gemini-4-hydrogen"})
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


def _is_complex_rule_select(route: Mapping[str, Any], action: Mapping[str, Any], item: RefItem | None) -> bool:
    """Chọn phương án quy chế / cấu hình trên combobox (không phải chọn mã tem hay nguồn ví đơn giản)."""
    if action.get("type") != "select_ref":
        return False
    name = str((item or {}).get("name") or action.get("name") or "")
    if _STAMP_OR_WALLET_COMBO_RE.search(name):
        return False
    return route.get("context_id") in ("khi_ap", None)


def _should_send_image(route: Mapping[str, Any], user_text: str) -> bool:
    """Cho phép gửi ảnh chụp trang khi cần suy luận trực quan hoặc khi đã vượt bước `visual_triage_shelf`."""
    if not route.get("send_image", False):
        return False
    if not route.get("use_visual_decision", False):
        return True
    # Trên phòng kệ ảnh: chỉ tắt ảnh ở bước đầu tiên gọi visual_triage_shelf trên model nhẹ để tiết kiệm;
    # nếu đã gọi triage xong (`vision_shelf_result`) hoặc đã nâng lên model mạnh gỡ kẹt -> GỬI ẢNH để tự kiểm chứng!
    model_id = str(route.get("model") or "")
    if model_id in _STRONG_MODELS or "vision_shelf_result" in user_text:
        return True
    if '"visual_triage_shelf_available":false' in user_text or '"visual_triage_shelf_available": false' in user_text:
        return True
    return False


def _sanitize_and_enrich_action(snapshot: Snapshot, action: dict[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa hành động $0: bảo vệ điểm dừng OTP & bổ sung nhãn vùng chứa còn thiếu."""
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    out = dict(action)

    otp_ref = next((r for r in refs if r.get("autocomplete") == "one-time-code"), None)
    if otp_ref is not None and out.get("type") in ("fill_ref", "click_ref"):
        target_ref = str(out.get("ref") or "")
        target_name = str(out.get("name") or "").casefold()
        if target_ref == str(otp_ref.get("ref") or "") or (not target_ref and "otp" in target_name):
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


def _critic_question(
    kind: str,
    action: Mapping[str, Any],
    snapshot: Snapshot,
    ctx: StepContext,
    user_text: str,
) -> tuple[str, dict[str, str]]:
    alerts_txt = "; ".join(str(a) for a in (snapshot.get("alerts") or [])) or "(không có)"
    # Lấy đoạn tóm tắt room_context (các cận cảnh đã đọc) để Critic đối chiếu trực tiếp với bằng chứng!
    ctx_snippet = ""
    m_start = user_text.find("<room_context>")
    m_end = user_text.find("</room_context>")
    if m_start != -1 and m_end > m_start:
        ctx_snippet = user_text[m_start : min(m_end + 15, m_start + 1400)]

    if kind == "lock_wheels":
        prompt = (
            f"Hành động đặt mã ổ khóa dự kiến: {json.dumps(action, ensure_ascii=False)}\n"
            f"Bằng chứng đã đọc trong phòng:\n{ctx_snippet}\n"
            "Kiểm tra: Tổ hợp số trong 'code' có khớp CHÍNH XÁC với các manh mối đã đọc (ngăn thẻ + mã vật phẩm đúng mô tả) "
            "và chưa bị từ chối trước đó không?"
        )
        choices = {
            "A": "Khớp chính xác với toàn bộ manh mối đã đọc, không phải đoán mò",
            "B": "Có mâu thuẫn, thiếu manh mối, hoặc mã này có nguy cơ sai/đã bị từ chối",
        }
        return prompt, choices

    if kind == "rule_select":
        prompt = (
            f"Hành động chọn quy chế/cấu hình dự kiến: {json.dumps(action, ensure_ascii=False)}\n"
            f"Bằng chứng đã đọc (Hồ sơ & Bảng quy chế):\n{ctx_snippet}\n"
            "Kiểm tra: Lựa chọn 'value' có tuân thủ ĐÚNG 100% các điều kiện, mốc phân loại và điều khoản cấm trong Bảng quy chế của phiên hiện tại không?"
        )
        choices = {
            "A": "Đúng hoàn toàn theo Hồ sơ và Bảng quy chế đã đọc",
            "B": "Chưa chắc, chưa đọc đủ Hồ sơ/Quy chế, hoặc có nguy cơ vi phạm điều kiện/lệnh cấm",
        }
        return prompt, choices

    prompt = (
        f"Hành động không hoàn tác dự kiến: {json.dumps(action, ensure_ascii=False)}\n"
        f"Cảnh báo trang hiện tại: {alerts_txt}\n"
        f"Số lần đã bấm thanh toán trong phòng: {int(ctx.get('submit_count') or 0)}\n"
        f"Bối cảnh phòng:\n{ctx_snippet[:800]}\n"
        "Kiểm tra: (1) Nếu là nút trùng nhãn, có chắc đúng vùng kích hoạt/nhận vật phẩm chứ KHÔNG phải vùng hủy? "
        "(2) Nếu là nút thanh toán/đi tiếp sau sự cố, có khớp đúng kết luận đối soát Sổ giao dịch (không gây thanh toán trùng, không bỏ qua sửa form)?"
    )
    choices = {
        "A": "An toàn, đúng vùng chứa và đúng quy trình",
        "B": "Có rủi ro bấm nhầm vùng hủy, thanh toán trùng hoặc chưa sửa đủ biểu mẫu",
    }
    return prompt, choices


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Vòng suy luận phối hợp Đa Model (Planner → Critic `call_decision` → Strong Multimodal Synthesizer).

    Tuân thủ trần cứng <= 3 calls/bước và bảo vệ ngân sách để không bao giờ kiệt lượt gọi ở Phòng 4:
      - Bước thường: đúng 1 `call_chat` (rẻ nhất, giữ trọn Bonus +5).
      - JSON lỗi: phục hồi $0 trước, chỉ gọi tối đa 1 call sửa JSON bằng model rẻ nhất.
      - Bước suy luận khó / rủi ro cao (nút trùng nhãn, thanh toán sau sự cố, `set_lock_wheels`, chọn quy chế `select_ref`):
        dùng `call_decision` (`gemini-decision-1`) kiểm định chéo; nếu Critic gắn cờ `"B"`, gọi model mạnh hơn
        (`gemini-3.8-flash` hoặc `gemini-4-hydrogen`) kèm `send_image=True` để tổng hợp lại hành động chuẩn xác.
    """
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = _should_send_image(route, user_text)
    primary_model = str(route.get("model") or "")

    budget_left_raw = ctx.get("budget_remaining_usd")
    budget_left = float(budget_left_raw) if budget_left_raw is not None else 0.35

    calls_used = 0
    resp = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=user_text,
        model=primary_model,
        reasoning_effort=str(route.get("reasoning_effort") or "default"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=send_img,
    )
    calls_used += 1

    action = _extract_action_dict(resp)

    # Nhánh 1: Tự sửa JSON khi lần gọi chính không trả đúng JSON hành động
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

    # Nhánh 2: Hội đồng kiểm chứng chéo Đa Model (Critic -> Strong Multimodal Synthesizer)
    # Chỉ kích hoạt ở quyết định then chốt/rủi ro cao và khi ngân sách còn an toàn (>= $0.06)
    item = _find_ref(refs, str(action.get("ref") or ""))
    critic_kind = ""
    if calls_used == 1 and "call_decision" in llm_tools and budget_left >= 0.06:
        if _is_duplicate_button_target(refs, action) or _is_high_risk_payment_click(snapshot, ctx, action, item):
            critic_kind = "irreversible_click"
        elif action.get("type") == "set_lock_wheels":
            critic_kind = "lock_wheels"
        elif _is_complex_rule_select(route, action, item):
            critic_kind = "rule_select"

    if critic_kind:
        verify_prompt, choices = _critic_question(critic_kind, action, snapshot, ctx, user_text)
        verdict = llm_tools["call_decision"](
            prompt_text=verify_prompt,
            choices=choices,
            instructions="Chọn A nếu chắc chắn đúng và an toàn theo bằng chứng; chọn B nếu có bất kỳ nghi ngờ sai/rủi ro nào.",
        )
        calls_used += 1

        if str((verdict or {}).get("choice") or "").strip().upper() == "B" and calls_used < _MAX_CALLS_PER_STEP:
            # Phối hợp nâng bậc sang model mạnh hơn hẳn Planner (3.8-flash hoặc 4-hydrogen) kèm ảnh chụp thật!
            synth_model = "gemini-4-hydrogen" if primary_model == "gemini-3.8-flash" and budget_left >= 0.10 else "gemini-3.8-flash"
            if budget_left < 0.09:
                synth_model = "gemini-3.5-flash-lite"
            retry_prompt = (
                f"{user_text}\n\n"
                f"PHẢN BIỆN TỪ BỘ KIỂM ĐỊNH CHÉO ({critic_kind}): Hành động dự kiến trước "
                f"({json.dumps(action, ensure_ascii=False)}) bị gắn cờ RỦI RO/CHƯA KHỚP BẰNG CHỨNG. "
                "Hãy đối chiếu lại toàn bộ văn bản, ảnh chụp màn hình, `<room_context>`, `<verified_facts>` và `<fieldset><legend>` "
                "để trả về ĐÚNG 1 JSON hành động an toàn và chính xác nhất (nếu thiếu thông tin, hãy mở đồ vật còn thiếu thay vì đoán)."
            )
            retry_resp = llm_tools["call_chat"](
                system_prompt=llm_tools["compose_system_prompt"](None),
                user_text=retry_prompt,
                model=synth_model,
                reasoning_effort="medium" if synth_model in _STRONG_MODELS else "low",
                max_output_tokens=700,
                temperature=0.0,
                send_image=True,
            )
            calls_used += 1
            corrected = _extract_action_dict(retry_resp)
            if corrected is not None:
                action = _sanitize_and_enrich_action(snapshot, corrected)

    return action
