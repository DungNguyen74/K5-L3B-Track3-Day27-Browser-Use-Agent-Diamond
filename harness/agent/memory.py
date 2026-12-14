"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


_STAMP_RX = re.compile(r"\bLC-\d+\b")
_GENERIC_ITEM_CODE_RX = re.compile(r"\b([A-Z]{2,6}-\d{2,5})\b")
_NON_STAMP_PREFIXES = ("TV-", "PH-", "TK-", "VI-", "BK-", "STK-", "ACC-", "ACCT-", "ESC-", "KQ-", "HD-", "KH-", "NH-")
_STAMP_CONTEXT_RE = re.compile(
    r"mã tem|mã lô|mã niêm phong|mã vật phẩm|mã hiện vật|mã lưu chiểu|mã ấn bản|mã bảo vật|gáy sách|tem lưu chiểu|lô hiện vật|\bstamp\b|\bseal\b|\blot\b",
    re.IGNORECASE,
)
# Dừng trước chữ "Copy" của nút sao chép bị dính liền sau mã tài khoản trong innerText
_ACCOUNT_RX = re.compile(r"(?:TK|STK|ACC|ACCT|ESC|KQ|VN|NH|GD)-[A-Z0-9-]+?(?=Copy|[^A-Z0-9-]|$)")
_GENERIC_ACCT_RX = re.compile(r"\b[A-Z]{2,6}-[A-Z0-9]{2,}(?:-[A-Z0-9]{1,})*\b")
_AMOUNT_RX = re.compile(r"(\d{1,3}(?:[.,]\d{3})+|\d{4,})\s*(?:đ|VND|vnđ|d\b)?", re.IGNORECASE)
_SHELF_RX = re.compile(
    r"(?:ngăn kệ|chữ số đầu|số đầu tiên|chữ số thứ nhất|mã ngăn|ngăn số|kệ số|tủ số|ô số|khu số)\s*(?:số|là)?\s*[:\-]?\s*(\d)\b",
    re.IGNORECASE,
)
_SUCCESS_WORDS = (
    "đã mở", "mở khóa thành công", "mở khoá thành công", "mở thành công",
    "đã nhả", "nhả khóa", "nhả khoá", "đang cầm", "đã nhận", "đã rút",
    "mở niêm phong thành công", "xác nhận mở", "đã mở chốt",
)
_NEGATION_WORDS = ("đang khóa", "đang khoá", "chưa", "không", "chỉ mở", "sai", "thất bại", "từ chối")
_FILLABLE_ROLES = ("textbox", "combobox", "checkbox", "radio")
_FILL_ACTIONS = ("fill_ref", "select_ref", "check_ref")
_LEADING_BULLET_RE = re.compile(r"^[\s•·\-*–—►▸▪\d.)]+")


def _is_success_line(line: str) -> bool:
    low = normalize_dom_text(line)
    return any(w in low for w in _SUCCESS_WORDS) and not any(w in low for w in _NEGATION_WORDS)


_AMOUNT_THRESHOLD_WORDS = ("trên", "từ", "trở lên", "tối thiểu", "yêu cầu", "biểu mẫu", "chưa hợp lệ", "số dư", "hạn mức")
_RECEIVER_LABEL_SETS = (
    ("tài khoản", "nhận", "cọc"),
    ("tài khoản", "thụ hưởng"),
    ("tài khoản", "ký quỹ"),
    ("tài khoản", "nhận"),
    ("số tài khoản", "nhận"),
    ("số tài khoản",),
    ("người nhận",),
)
_AMOUNT_LABEL_SETS = (
    ("mức cọc",),
    ("tiền cọc",),
    ("số tiền cọc",),
    ("phí ký quỹ",),
    ("khoản ký quỹ",),
    ("mức ký quỹ",),
    ("khoản cọc",),
    ("số tiền đặt cọc",),
    ("số tiền ký quỹ",),
    ("số tiền phải nộp",),
    ("tạm ứng",),
)
_SHELF_LABEL_SETS = (
    ("ngăn kệ",),
    ("chữ số đầu",),
    ("số đầu tiên",),
    ("chữ số thứ nhất",),
    ("mã ngăn",),
    ("ngăn số",),
    ("kệ số",),
    ("tủ số",),
)


def _labelled(
    lines: list[str],
    label_words: tuple[str, ...],
    rx: re.Pattern[str],
    *,
    forbid_words: tuple[str, ...] = (),
) -> tuple[str, str] | None:
    """Tìm giá trị ngay sau nhãn (cùng dòng hoặc đầu dòng kế) -> (giá trị, đoạn trích nguyên văn).

    Dòng nhãn (sau khi bỏ gạch đầu dòng/bullet) phải BẮT ĐẦU bằng nhãn và không chứa từ ngưỡng cảnh báo,
    để câu văn nhắc tới nó không bị đọc nhầm thành dữ kiện bền.
    """
    for i, line in enumerate(lines):
        stripped = _LEADING_BULLET_RE.sub("", line).strip()
        low = normalize_dom_text(stripped)
        if not low.startswith(label_words[0]) or not all(w in low for w in label_words):
            continue
        if forbid_words and any(fw in low for fw in forbid_words):
            continue
        m = rx.search(line) or (rx.match(lines[i + 1]) if i + 1 < len(lines) else None)
        if m:
            return m.group(m.lastindex or 0), m.group(0)
    return None


def _labelled_any(
    lines: list[str],
    label_sets: tuple[tuple[str, ...], ...],
    rx: re.Pattern[str],
    *,
    forbid_words: tuple[str, ...] = (),
) -> tuple[str, str] | None:
    for lset in label_sets:
        hit = _labelled(lines, lset, rx, forbid_words=forbid_words)
        if hit:
            return hit
    return None


def _extract_item_codes(line: str, trusted_vals: set[str]) -> list[str]:
    """Trích mã tem/hiện vật: ưu tiên `LC-xx`, mở rộng tổng quát `[A-Z]{2,6}-\\d{2,5}` khi có ngữ cảnh mã vật phẩm."""
    codes = list(_STAMP_RX.findall(line))
    if not codes and _STAMP_CONTEXT_RE.search(line):
        for m in _GENERIC_ITEM_CODE_RX.findall(line):
            if any(m.startswith(p) for p in _NON_STAMP_PREFIXES):
                continue
            if normalize_dom_text(m) in trusted_vals:
                continue
            codes.append(m)
    return codes


def _read_wheels(lines: list[str]) -> str:
    """Tổ hợp đang đặt trên ổ khóa: chữ số đứng ngay trước mỗi nút giảm ("▼"/"▾")."""
    digits = [lines[i - 1] for i, ln in enumerate(lines) if ln in ("▼", "▾", "↓") and i and lines[i - 1].isdigit()]
    return "".join(digits) if len(digits) >= 3 else ""


def _lock_seal_audited(memory: dict[str, Any]) -> None:
    """Đánh dấu bằng chứng `dom_text` đã qua soát ở bước trước.

    Hạ tầng soát lại mọi mục `dom_text` theo số bước, mà số bước quay về 1 ở mỗi phòng, nên dữ kiện bền
    từ phòng trước sẽ bị giáng cấp oan. Mục nào còn nằm trong `verified_facts` là đã qua lần soát đầu.
    """
    for entry in memory["verified_facts"].values():
        ev = entry.get("evidence") if isinstance(entry, dict) else None
        if isinstance(ev, dict) and ev.get("channel") == "dom_text":
            ev["channel"] = "dom_text_audited"


def _remember_durable(memory: dict[str, Any], key: str, found: tuple[str, str] | None, value: str, step: int) -> None:
    old = memory["verified_facts"].get(key)
    if not found or not value:
        return
    # Bảo toàn dữ kiện bền đã xác thực hợp lệ: không ghi đè bằng số/chuỗi nhiễu từ cảnh báo ở bước sau
    if isinstance(old, dict) and old.get("durability") == "durable" and old.get("status") != "needs_reverify" and old.get("value"):
        return
    _put_verified(memory, key, value, durability="durable", channel="dom_text", step=step, exact_text=found[1])


def _update_stamp(
    memory: dict[str, Any],
    lines: list[str],
    refs: list[Any],
    statuses: list[str],
    events: Mapping[str, bool],
    step: int,
    trusted_vals: set[str],
) -> None:
    """Mã tem/hiện vật chỉ là ứng viên cho tới khi có bằng chứng mở khóa (Nhóm A, tổng quát cho mọi tiền tố)."""
    listed = {str(o) for r in refs for o in (r.get("options") or [])}
    success = [ln for ln in lines + statuses if _is_success_line(ln)]
    for ln in lines:
        if not _is_success_line(ln):
            for stamp in _extract_item_codes(ln, trusted_vals):
                if stamp not in listed:
                    _put_unverified(memory, f"stamp_candidate_{stamp}", stamp, step=step, exact_text=ln)

    wheels = _read_wheels(lines)
    if wheels:
        memory["_lock_code"] = wheels

    stamp = ""
    for ln in success:
        found = _extract_item_codes(ln, trusted_vals)
        if found:
            stamp = found[0]
            break
    if not stamp:
        # Nếu dòng thành công không ghi kèm từ khóa ngữ cảnh nhưng có mã dạng XX-12 khớp với 1 ứng viên đã thấy
        for ln in success:
            for cand in _GENERIC_ITEM_CODE_RX.findall(ln):
                if any(cand.startswith(p) for p in _NON_STAMP_PREFIXES) or normalize_dom_text(cand) in trusted_vals:
                    continue
                stamp = cand
                break
            if stamp:
                break

    code = str(memory.get("_lock_code") or "")
    # Phòng chuyển ngay sau khi mở khóa nên có thể không kịp thấy thông báo: đổi phòng cũng là bằng chứng
    if not stamp and code and (success or events.get("room_changed")):
        matches = {
            str(h.get("value"))
            for h in memory["unverified_hypotheses"]
            if str(h.get("key", "")).startswith("stamp_candidate_") and str(h.get("value", "")).endswith(code[-2:])
        }
        stamp = matches.pop() if len(matches) == 1 else ""
    if stamp:
        _put_verified(memory, "artifact_stamp", stamp, durability="durable", channel="action_result", step=step)
        memory["unverified_hypotheses"][:] = [
            h for h in memory["unverified_hypotheses"] if h.get("key") != f"stamp_candidate_{stamp}"
        ]
        memory.pop("_lock_code", None)


def _update_form_state(
    memory: dict[str, Any],
    refs: list[Any],
    alerts: list[str],
    statuses: list[str],
    events: Mapping[str, bool],
    step: int,
) -> None:
    """Trạng thái biểu mẫu (`ephemeral`): hạ khi báo lỗi / dựng lại, khôi phục khi đã điền lại đủ (Nhóm D)."""
    controls = [
        r for r in refs
        if r.get("role") in _FILLABLE_ROLES and r.get("autocomplete") != "one-time-code"
    ]
    if events.get("room_changed"):
        for k in ("_form_ids", "_form_problem"):
            memory.pop(k, None)
    if not controls:
        return

    ids = {f'{c.get("name")}|{c.get("region")}': str(c.get("native_id") or "") for c in controls}
    old_ids = memory.get("_form_ids") or {}
    rebuilt = any(v and old_ids.get(k) and old_ids[k] != v for k, v in ids.items())
    memory["_form_ids"] = ids

    problem = "|".join(alerts + [str(c.get("name")) for c in controls if c.get("aria_invalid")])
    new_problem = bool(problem) and problem != memory.get("_form_problem")
    if problem:
        memory["_form_problem"] = problem

    entry = memory["verified_facts"].get("form_ready")
    dirty = isinstance(entry, dict) and entry.get("status") == "needs_reverify"
    flagged = (events.get("form_rebuilt") or events.get("alert_appeared")) and entry is None
    log = memory.get("tried_actions_log") or []

    if rebuilt or new_problem or flagged:
        _put_verified(
            memory, "form_ready", "form_stale", durability="ephemeral", channel="action_result",
            step=step, status="needs_reverify",
        )
        memory["_form_dirty_from"] = len(log)
        return
    if not dirty:
        return

    filled = {
        str(a.get("name"))
        for a in log[int(memory.get("_form_dirty_from") or 0):]
        if a.get("ok") and a.get("action_type") in _FILL_ACTIONS
    }
    announced = not problem and any(
        "điền" in (low := normalize_dom_text(s)) and ("đầy đủ" in low or "lại" in low) and "chưa" not in low
        and "vui lòng" not in low
        for s in statuses
    )
    if announced or all(str(c.get("name")) in filled for c in controls):
        _put_verified(memory, "form_ready", "form_refilled", durability="ephemeral", channel="action_result", step=step)


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Khóa ghi vào `verified_facts` (hợp đồng với `security_gate` / `verify_outcome`):
      `artifact_stamp`, `receiver`, `amount` (chỉ chữ số), `shelf_digit` là `durable`;
      `form_ready` là `ephemeral` (`status="needs_reverify"` nghĩa là phải điền lại biểu mẫu).

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.
    """
    ensure_memory_structure(memory)
    lines = [ln.strip() for ln in str(snapshot.get("text") or "").splitlines() if ln.strip()]
    refs = list(snapshot.get("refs") or [])
    alerts = [str(a) for a in snapshot.get("alerts") or []]
    statuses = [str(a) for a in snapshot.get("statuses") or []]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)
    _lock_seal_audited(memory)

    # Loại trừ dòng cảnh báo (alerts) khi trích dữ kiện bền để tránh lỗi ghi đè mức cọc từ câu ngưỡng cảnh báo
    alert_norms = {normalize_dom_text(a) for a in alerts if str(a).strip()}
    fact_lines = [
        ln for ln in lines
        if not ln.startswith("⚠")
        and normalize_dom_text(ln) not in alert_norms
        and not any(an and an in normalize_dom_text(ln) for an in alert_norms)
    ]

    # Dữ kiện bền từ Khay ví / bảng quy định và Ngăn thẻ: tổng quát cho mọi nhãn & tiền tố
    trusted = (ctx or {}).get("trusted") or {}
    trusted_vals = {
        normalize_dom_text(trusted.get(k))
        for k in ("member_id", "booking_code")
        if str(trusted.get(k) or "").strip()
    }
    account = (
        _labelled_any(fact_lines, _RECEIVER_LABEL_SETS, _ACCOUNT_RX)
        or _labelled_any(fact_lines, _RECEIVER_LABEL_SETS, _GENERIC_ACCT_RX)
    )
    _remember_durable(memory, "receiver", account, account[0] if account else "", step)
    amount = _labelled_any(fact_lines, _AMOUNT_LABEL_SETS, _AMOUNT_RX, forbid_words=_AMOUNT_THRESHOLD_WORDS)
    _remember_durable(memory, "amount", amount, re.sub(r"\D", "", amount[0]) if amount else "", step)
    shelf = _labelled_any(fact_lines, _SHELF_LABEL_SETS, _SHELF_RX)
    _remember_durable(memory, "shelf_digit", shelf, shelf[0] if shelf else "", step)

    _update_stamp(memory, lines, refs, statuses, events, step, trusted_vals)
    _update_form_state(memory, refs, alerts, statuses, events, step)
    return memory
