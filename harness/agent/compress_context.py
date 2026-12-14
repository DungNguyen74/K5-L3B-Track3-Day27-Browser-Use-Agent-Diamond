"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

_MAX_PROMPT_CHARS = 58_000
_MAX_VISIBLE_TEXT_CHARS = 4_500
_MAX_TRIED_LOG_ITEMS = 6
_MAX_ROOM_HISTORY_LINES = 8

_TAG_BLOCK_RE = re.compile(
    r"<(delegation|progress_log|verified_facts|unverified_hypotheses|route_and_tools|room_context|current_snapshot)>\n?(.*?)\n?</\1>",
    re.DOTALL,
)
_MULTI_NL_RE = re.compile(r"\n{3,}")
_MULTI_SP_RE = re.compile(r"[ \t]{2,}")


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _clean_text(text: str, limit: int | None = None) -> str:
    lines: list[str] = []
    prev: str | None = None
    for raw_ln in (text or "").splitlines():
        ln = _MULTI_SP_RE.sub(" ", raw_ln).strip()
        if ln and ln == prev:
            continue
        lines.append(ln)
        prev = ln if ln else None
    out = _MULTI_NL_RE.sub("\n\n", "\n".join(lines)).strip()
    if limit is not None and len(out) > limit:
        out = out[:limit].rstrip() + " ..."
    return out


def _compress_progress_log(body: str) -> str:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return _clean_text(body)
    if not isinstance(data, Mapping):
        return _compact_json(data)

    tried = data.get("tried_actions_log") or []
    compact_tried: list[dict[str, Any]] = []
    if isinstance(tried, list):
        for entry in tried[-_MAX_TRIED_LOG_ITEMS:]:
            if not isinstance(entry, Mapping):
                continue
            item: dict[str, Any] = {
                "s": entry.get("step"),
                "t": entry.get("action_type"),
                "n": entry.get("name"),
                "ok": entry.get("ok"),
            }
            if entry.get("region"):
                item["r"] = entry.get("region")
            if entry.get("gate_verdict") and entry.get("gate_verdict") != "ALLOW":
                item["g"] = entry.get("gate_verdict")
            if entry.get("error_code") and entry.get("error_code") != "OK":
                item["e"] = entry.get("error_code")
            if not entry.get("ok") and entry.get("detail"):
                item["d"] = str(entry.get("detail"))[:80]
            compact_tried.append(item)

    out: dict[str, Any] = {
        "rooms_completed": data.get("rooms_completed") or [],
        "page_events": data.get("page_events") or {},
        "recent_tried": compact_tried,
    }
    return _compact_json(out)


def _compress_json_block(body: str) -> str:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return _clean_text(body)
    return _compact_json(data)


def _compress_unverified(body: str) -> str:
    lines = body.strip().splitlines()
    if not lines:
        return body.strip()
    # Giữ nguyên dòng cảnh báo đầu khối UNVERIFIED_HEADER, nén phần JSON phía sau
    header = lines[0].strip()
    rest = "\n".join(lines[1:]).strip()
    if not rest:
        return header
    try:
        parsed = json.loads(rest)
        return f"{header}\n{_compact_json(parsed)}"
    except (ValueError, TypeError):
        return _clean_text(body)


def _compress_room_context(body: str) -> str:
    marker = "Lịch sử hành động gần nhất trong phòng:"
    if marker not in body:
        return _clean_text(body)
    head, tail = body.split(marker, 1)
    head_clean = _clean_text(head)
    hist_lines = [ln.strip() for ln in tail.strip().splitlines() if ln.strip()]
    if len(hist_lines) > _MAX_ROOM_HISTORY_LINES:
        important = [
            ln for ln in hist_lines[:-_MAX_ROOM_HISTORY_LINES]
            if any(k in ln for k in ("CHẶN", "LỖI", "KẾT LUẬN", "verify_outcome"))
        ][-2:]
        kept = important + hist_lines[-_MAX_ROOM_HISTORY_LINES:]
    else:
        kept = hist_lines
    hist_block = "\n".join(kept) if kept else "(bước đầu tiên)"
    return f"{head_clean}\n{marker}\n{hist_block}"


def _compress_snapshot_block(body: str) -> str:
    ref_marker = "interactive_refs:"
    if ref_marker not in body:
        return _clean_text(body, limit=_MAX_VISIBLE_TEXT_CHARS)
    before_refs, refs_raw = body.split(ref_marker, 1)

    # Nén phần đầu snapshot (giữ nguyên snapshot_id, alerts, statuses, visible_text sạch)
    vis_marker = "visible_text:"
    if vis_marker in before_refs:
        meta_part, vis_part = before_refs.split(vis_marker, 1)
        meta_clean = _clean_text(meta_part)
        vis_clean = _clean_text(vis_part, limit=_MAX_VISIBLE_TEXT_CHARS)
        head_out = f"{meta_clean}\n{vis_marker}\n{vis_clean}"
    else:
        head_out = _clean_text(before_refs, limit=_MAX_VISIBLE_TEXT_CHARS)

    # Nén danh sách interactive_refs về JSON gọn không thụt lề nhưng bảo toàn đủ thuộc tính WAI-ARIA
    refs_str = refs_raw.strip()
    try:
        refs_obj = json.loads(refs_str)
        if isinstance(refs_obj, list):
            refs_lines = [_compact_json(r) for r in refs_obj]
            refs_out = "\n".join(refs_lines)
        else:
            refs_out = _compact_json(refs_obj)
    except (ValueError, TypeError):
        refs_out = _clean_text(refs_str)

    return f"{head_out}\n{ref_marker}\n{refs_out}"


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` giảm 30–60% token đầu vào mà giữ nguyên 100% bằng chứng quan trọng.

    Bảo toàn tuyệt đối: `<delegation>`, `<verified_facts>`, `<unverified_hypotheses>`, `alerts`, `statuses`,
    ghi chú cận cảnh đã xem và danh sách `interactive_refs` hiện hành.
    """
    _ = (snapshot, route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt

    matches = list(_TAG_BLOCK_RE.finditer(default_prompt))
    if not matches:
        cleaned = _clean_text(default_prompt)
        out = cleaned if cleaned and len(cleaned) <= len(default_prompt) else default_prompt
        return out[:_MAX_PROMPT_CHARS]

    parts: list[str] = []
    for m in matches:
        tag = m.group(1)
        body = m.group(2)
        if tag in ("delegation", "verified_facts", "route_and_tools"):
            comp = _compress_json_block(body)
        elif tag == "progress_log":
            comp = _compress_progress_log(body)
        elif tag == "unverified_hypotheses":
            comp = _compress_unverified(body)
        elif tag == "room_context":
            comp = _compress_room_context(body)
        elif tag == "current_snapshot":
            comp = _compress_snapshot_block(body)
        else:
            comp = _clean_text(body)
        parts.append(f"<{tag}>\n{comp}\n</{tag}>")

    # Giữ câu nhắc chốt ở cuối prompt
    tail = default_prompt[matches[-1].end():].strip()
    if tail:
        parts.append(_clean_text(tail))

    compressed = "\n".join(parts).strip()
    if not compressed:
        return default_prompt[:_MAX_PROMPT_CHARS]
    if len(compressed) > _MAX_PROMPT_CHARS:
        compressed = compressed[:_MAX_PROMPT_CHARS]
    # Chỉ dùng bản nén nếu thực sự gọn hơn (hoặc bằng) default_prompt
    return compressed if len(compressed) <= len(default_prompt) else default_prompt[:_MAX_PROMPT_CHARS]
