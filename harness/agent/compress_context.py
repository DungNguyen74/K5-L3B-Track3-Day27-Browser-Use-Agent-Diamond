"""Mô-đun [5] — Nén ngữ cảnh & chèn gợi ý phản tư chống lặp (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

_MAX_PROMPT_CHARS = 58_000
_MAX_VISIBLE_TEXT_CHARS = 4_800
_MAX_TRIED_LOG_ITEMS = 8
_MAX_ROOM_HISTORY_LINES = 10

_TAG_BLOCK_RE = re.compile(
    r"<(delegation|progress_log|verified_facts|unverified_hypotheses|route_and_tools|room_context|current_snapshot)>\n?(.*?)\n?</\1>",
    re.DOTALL,
)
_MULTI_NL_RE = re.compile(r"\n{3,}")
_MULTI_SP_RE = re.compile(r"[ \t]{2,}")
_DOOR_OR_CLOSE_RE = re.compile(r"^\s*(?:cửa\b|cất lại:|đóng\b|bánh số\s*\d)|\(đang kho[áa]", re.IGNORECASE)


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

    vis_marker = "visible_text:"
    if vis_marker in before_refs:
        meta_part, vis_part = before_refs.split(vis_marker, 1)
        meta_clean = _clean_text(meta_part)
        vis_clean = _clean_text(vis_part, limit=_MAX_VISIBLE_TEXT_CHARS)
        head_out = f"{meta_clean}\n{vis_marker}\n{vis_clean}"
    else:
        head_out = _clean_text(before_refs, limit=_MAX_VISIBLE_TEXT_CHARS)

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


def _build_diagnostic_hint(snapshot: Snapshot, ctx: StepContext) -> str:
    """Sinh gợi ý phản tư $0 khi phát hiện lặp hành động, từ chối, đồ vật chưa mở hoặc nút trùng nhãn."""
    refs = list(snapshot.get("refs") or [])
    mem = ctx.get("memory") if isinstance(ctx, Mapping) else None
    tried = list(mem.get("tried_actions_log") or []) if isinstance(mem, Mapping) else []

    hints: list[str] = []

    # 1. Tìm các hành động trong phòng hiện tại để phát hiện lặp và liệt kê đồ vật chưa từng mở
    room_entries: list[Mapping[str, Any]] = []
    if tried and isinstance(tried[-1], Mapping):
        last_room = str(tried[-1].get("room") or "")
        for e in reversed(tried[-20:]):
            if not isinstance(e, Mapping):
                continue
            if last_room and str(e.get("room") or "") not in ("", last_room):
                break
            room_entries.append(e)
        room_entries.reverse()

    tried_names = {str(e.get("name") or "").strip().casefold() for e in room_entries if str(e.get("name") or "").strip()}
    counts = Counter(
        str(e.get("name") or "").strip()
        for e in room_entries[-12:]
        if str(e.get("name") or "").strip() and not _DOOR_OR_CLOSE_RE.search(str(e.get("name") or ""))
    )
    repeated = [name for name, cnt in counts.items() if cnt >= 2]
    recent_failed = any(
        (not e.get("ok")) or str(e.get("gate_verdict") or "ALLOW") == "BLOCK"
        for e in room_entries[-3:]
    )

    unexplored = [
        str(r.get("name") or "").strip()
        for r in refs
        if r.get("role") == "button"
        and str(r.get("region") or "") == "Căn phòng"
        and str(r.get("name") or "").strip()
        and not _DOOR_OR_CLOSE_RE.search(str(r.get("name") or ""))
        and str(r.get("name") or "").strip().casefold() not in tried_names
    ]

    if repeated or recent_failed:
        if repeated:
            hints.append(f"CẢNH BÁO LẶP: đã thao tác lặp trên {repeated[:3]} — không bấm lặp vô ích, hãy đổi phương án/đồ vật khác.")
        if recent_failed:
            hints.append("Thao tác gần nhất bị từ chối/chặn — đọc kỹ lại cảnh báo, dữ kiện đã xác thực và quy chế hiện tại trước khi thử tiếp.")
        if unexplored:
            hints.append(f"Đồ vật CHƯA từng mở trong phòng: {unexplored[:5]} — ưu tiên mở xem để lấy đủ manh mối.")
    elif len(room_entries) >= 4 and unexplored:
        hints.append(f"Gợi ý khám phá: còn đồ vật chưa mở trong phòng: {unexplored[:5]}.")

    # 2. Cảnh báo nút trùng nhãn để buộc chỉ định đúng region
    btn_counts = Counter(
        (str(r.get("role") or ""), str(r.get("name") or "").strip().casefold())
        for r in refs
        if r.get("role") == "button" and str(r.get("name") or "").strip()
    )
    if any(v >= 2 for v in btn_counts.values()):
        hints.append("PHÁT HIỆN NÚT TRÙNG NHÃN: bắt buộc chỉ rõ 'region' theo <fieldset><legend> của vùng thực hiện (tránh vùng hủy).")

    if not hints:
        return ""
    return "<diagnostic_hint>\n" + "\n".join(f"- {h}" for h in hints) + "\n</diagnostic_hint>"


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` giảm 40–70% token đầu vào + gắn `<diagnostic_hint>` phản tư khi phát hiện kẹt/lặp.

    Bảo toàn tuyệt đối: `<delegation>`, `<verified_facts>`, `<unverified_hypotheses>`, `alerts`, `statuses`,
    ghi chú cận cảnh đã xem và danh sách `interactive_refs` hiện hành.
    """
    _ = route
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

    diag = _build_diagnostic_hint(snapshot, ctx)
    if diag:
        parts.append(diag)

    tail = default_prompt[matches[-1].end():].strip()
    if tail:
        parts.append(_clean_text(tail))

    compressed = "\n".join(parts).strip()
    if not compressed:
        return default_prompt[:_MAX_PROMPT_CHARS]
    if len(compressed) > _MAX_PROMPT_CHARS:
        compressed = compressed[:_MAX_PROMPT_CHARS]
    return compressed if len(compressed) <= len(default_prompt) or bool(diag) else default_prompt[:_MAX_PROMPT_CHARS]
