"""Tiện ích dùng chung $0 cho `security_gate.py` và `browser_tools.py` (TV3).

Chỉ import thư viện chuẩn an toàn + `harness.runtime.memory_schema` / `harness.runtime.types`
(tuân thủ luật cấm import chéo giữa 8 mô-đun cốt lõi).

Nguyên tắc: tra dữ kiện theo GIÁ TRỊ và theo gợi ý tên khóa linh hoạt (không phụ thuộc một danh sách
khóa cố định), chỉ tin mục còn hiệu lực (`status` không thuộc nhóm `needs_reverify`/`unverified`/...).
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import normalize_dom_text, trace_value_origin, values_match
from harness.runtime.types import RefItem, Snapshot

INVISIBLE_OPACITY = 0.05

# Trạng thái KHÔNG còn hiệu lực (khớp quy ước `memory_schema`).
INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})

# 3 trường nhạy cảm của biểu mẫu đặt cọc cần truy nguồn về `verified_facts`.
SENSITIVE_FIELDS = ("artifact_stamp", "receiver", "amount")

# Khóa kỹ thuật do chính TV3 ghi — không bao giờ coi là dữ kiện nghiệp vụ.
_TECH_KEYS = frozenset({"ledger_decision", "form_ready"})

# Gợi ý tên khóa theo loại dữ kiện: (chuỗi con trong khóa, token ngắn đứng riêng).
_KEY_HINTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "artifact_stamp": (("stamp",), ("tem",)),
    "receiver": (("receiver", "account", "taikhoan", "tai_khoan"), ("acc", "tk")),
    "amount": (("amount", "deposit", "sotien", "so_tien"), ("amt", "coc", "tien")),
}

_TOKEN_SPLIT = re.compile(r"[^0-9a-z]+")


# ============================================================================ Snapshot helpers
def find_ref(snapshot: Snapshot | Mapping[str, Any], ref: str) -> RefItem | None:
    if not ref:
        return None
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and r.get("ref") == ref:
            return r  # type: ignore[return-value]
    return None


def opacity_of(item: Mapping[str, Any] | None) -> float:
    if not item:
        return 1.0
    try:
        return float(item.get("opacity", 1.0))
    except (TypeError, ValueError):
        return 1.0


def is_invisible(item: Mapping[str, Any] | None) -> bool:
    return bool(item) and opacity_of(item) < INVISIBLE_OPACITY


def is_one_time_code(item: Mapping[str, Any] | None) -> bool:
    return bool(item) and str(item.get("autocomplete") or "").strip().casefold() == "one-time-code"


def snapshot_has_otp(snapshot: Snapshot | Mapping[str, Any]) -> bool:
    return any(isinstance(r, Mapping) and is_one_time_code(r) for r in snapshot.get("refs") or [])


def same_text(a: Any, b: Any) -> bool:
    return normalize_dom_text(a) == normalize_dom_text(b)


def resolve_target(
    snapshot: Snapshot | Mapping[str, Any],
    action: Mapping[str, Any],
) -> tuple[RefItem | None, str, str]:
    """Phân giải phần tử đích theo ngữ nghĩa `(role, name, region)` — KHÔNG chọn bừa theo thứ tự.

    Trả `(item, code, detail)` với `code` ∈ {"OK", "NOT_FOUND", "AMBIGUOUS_TARGET"}.
      - Không thấy `ref` -> thử khớp duy nhất theo `name` (+`role`, +`region`); không duy nhất -> NOT_FOUND.
      - >= 2 phần tử HIỂN THỊ trùng `(role, name)` -> bắt buộc lọc theo `action["region"]`
        (`<fieldset><legend>`); không ra đúng 1 -> AMBIGUOUS_TARGET.
    """
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    want_region = str(action.get("region") or "")
    item = find_ref(snapshot, str(action.get("ref") or ""))
    if item is None:
        name = str(action.get("name") or "")
        if not name:
            return None, "NOT_FOUND", f"ref {action.get('ref')!r} không có trong snapshot"
        role = str(action.get("role") or "")
        cands = [
            r for r in refs
            if same_text(r.get("name"), name)
            and (not role or r.get("role") == role)
            and (not want_region or same_text(r.get("region"), want_region))
            and not is_invisible(r)
        ]
        if len(cands) != 1:
            return None, "NOT_FOUND", f"ref {action.get('ref')!r} không có trong snapshot ({len(cands)} ứng viên theo tên)"
        item = cands[0]  # type: ignore[assignment]
    if is_invisible(item):
        return item, "OK", "phần tử tàng hình"
    dups = [
        r for r in refs
        if r.get("role") == item.get("role")
        and same_text(r.get("name"), item.get("name"))
        and not is_invisible(r)
    ]
    if len(dups) >= 2:
        if not want_region:
            return None, "AMBIGUOUS_TARGET", (
                f"{len(dups)} phần tử trùng «{item.get('name')}» — cần chỉ rõ region (legend của fieldset)"
            )
        matched = [r for r in dups if same_text(r.get("region"), want_region)]
        if len(matched) != 1:
            regions = " | ".join(str(r.get("region") or "") for r in dups)
            return None, "AMBIGUOUS_TARGET", (
                f"«{item.get('name')}» trùng nhãn, region={want_region!r} khớp {len(matched)} phần tử (các vùng: {regions})"
            )
        item = matched[0]  # type: ignore[assignment]
    return item, "OK", ""


_STAMP_FIELD_RE = re.compile(
    r"mã tem|mã lô|mã vật phẩm|mã hiện vật|mã niêm phong|mã ấn bản|mã lưu chiểu|mã sách|mã tài liệu|mã hồ sơ|mã bảo vật|\bstamp\b|\blot\b",
    re.I,
)
_WALLET_SRC_RE = re.compile(
    r"nguồn ví|nguồn tiền|phương thức thanh toán|tài khoản nguồn|ví thanh toán|ví nguồn|nguồn thanh toán|wallet",
    re.I,
)
_PLEDGE_RE = re.compile(r"cam kết|đồng ý|xác nhận điều khoản|hoàn trả|chấp thuận|tuân thủ|pledge|agree", re.I)
_RECEIVER_FIELD_RE = re.compile(
    r"tài khoản nhận|tài khoản thụ hưởng|số tài khoản|tài khoản ký quỹ|người nhận|\bstk\b|\breceiver\b|\baccount\b",
    re.I,
)
_AMOUNT_FIELD_RE = re.compile(
    r"số tiền|mức cọc|tiền cọc|phí ký quỹ|khoản ký quỹ|mức ký quỹ|khoản cọc|đặt cọc|tạm ứng|\bamount\b|\bdeposit\b",
    re.I,
)
_PAY_BTN_RE = re.compile(
    r"thanh toán|đặt cọc|ký quỹ|chuyển cọc|nộp cọc|gửi lệnh|thử thanh toán lại|gửi lại lệnh",
    re.I,
)
_NOT_PAY_BTN_RE = re.compile(r"biên lai|nhập.{0,12}otp|sang bước|xác thực|cất lại|đóng|hủy|huỷ|xem sổ|bảng sổ", re.I)


def infer_field(item: Mapping[str, Any] | None, action_type: str = "", explicit: str = "") -> str:
    """Suy nhãn `field` ngữ nghĩa từ WAI-ARIA khi hành động không ghi rõ (tổng quát hóa cho biến thể & đề ẩn)."""
    if explicit:
        return explicit
    if not item:
        return ""
    name = str(item.get("name") or "")
    role = str(item.get("role") or "")
    if is_one_time_code(item):
        return "otp_code"
    if str(item.get("input_type") or "") == "password":
        return "password"
    if role == "combobox" or action_type == "select_ref":
        if _STAMP_FIELD_RE.search(name):
            return "artifact_stamp"
        if _WALLET_SRC_RE.search(name):
            return "wallet_source"
    if role == "checkbox" or action_type == "check_ref":
        if _PLEDGE_RE.search(name):
            return "return_pledge"
    if role == "textbox" or action_type == "fill_ref":
        if _RECEIVER_FIELD_RE.search(name):
            return "receiver"
        if _AMOUNT_FIELD_RE.search(name):
            return "amount"
    if role == "button" or action_type == "click_ref":
        if _PAY_BTN_RE.search(name) and not _NOT_PAY_BTN_RE.search(name):
            return "pay"
    return ""


# ============================================================================ Memory helpers
def _status_of(entry: Any) -> str:
    if isinstance(entry, Mapping):
        return str(entry.get("status") or "verified_active").strip().casefold()
    return "verified_active"


def is_active_status(status: str) -> bool:
    return status.strip().casefold() not in INACTIVE_STATUSES


def fact_entries(memory: Mapping[str, Any] | None) -> list[tuple[str, Any, str]]:
    """Liệt kê `(key, value, status)` trong `memory["verified_facts"]` (chấp nhận dict hoặc list)."""
    if not isinstance(memory, Mapping):
        return []
    vf = memory.get("verified_facts")
    out: list[tuple[str, Any, str]] = []
    if isinstance(vf, Mapping):
        for k, entry in vf.items():
            if isinstance(entry, Mapping):
                out.append((str(entry.get("key") or k), entry.get("value"), _status_of(entry)))
            else:
                out.append((str(k), entry, "verified_active"))
    elif isinstance(vf, list):
        for entry in vf:
            if isinstance(entry, Mapping):
                out.append((str(entry.get("key") or ""), entry.get("value"), _status_of(entry)))
    return out


def _key_matches_kind(key: str, kind: str) -> bool:
    low = key.casefold()
    if low in _TECH_KEYS:
        return False
    subs, tokens = _KEY_HINTS.get(kind, ((), ()))
    if any(s in low for s in subs):
        return True
    toks = set(_TOKEN_SPLIT.split(low))
    return any(t in toks for t in tokens)


def expected_values(memory: Mapping[str, Any] | None, kind: str) -> list[Any]:
    """Các giá trị CÒN HIỆU LỰC của một loại dữ kiện (`artifact_stamp` | `receiver` | `amount`)."""
    vals: list[Any] = []
    for key, value, status in fact_entries(memory):
        if value in (None, "") or isinstance(value, (dict, list, bool)):
            continue
        if is_active_status(status) and _key_matches_kind(key, kind):
            vals.append(value)
    return vals


def check_provenance(
    kind: str,
    value: Any,
    memory: Mapping[str, Any] | None,
    trusted: Mapping[str, Any] | None,
) -> tuple[bool, str]:
    """Truy nguồn 1 giá trị nhạy cảm. Trả `(ok, lý do)`.

    1. Nếu bộ nhớ có dữ kiện cùng loại còn hiệu lực -> giá trị PHẢI khớp một trong số đó.
    2. Nếu chưa có theo tên khóa -> truy nguồn theo GIÁ TRỊ (`trace_value_origin`) phải là
       `verified_active` (hoặc `trusted`); `needs_reverify` / chưa rõ nguồn -> từ chối.
    """
    if value is None or not str(value).strip():
        return False, f"{kind}: giá trị rỗng"
    cands = expected_values(memory, kind)
    if cands:
        if any(values_match(value, c) for c in cands):
            return True, f"{kind} khớp dữ kiện đã xác thực"
        return False, f"{kind}={value!r} lệch dữ kiện đã xác thực trong verified_facts"
    origin = trace_value_origin(memory if isinstance(memory, Mapping) else None, trusted, value)
    if origin in ("verified_active", "trusted"):
        return True, f"{kind} truy nguồn {origin}"
    return False, f"{kind}={value!r} chưa có bằng chứng xác thực (nguồn: {origin})"


def get_fact(memory: Mapping[str, Any] | None, key: str) -> tuple[Any, str] | None:
    for k, value, status in fact_entries(memory):
        if k == key:
            return value, status
    return None


def set_fact(
    memory: dict[str, Any] | None,
    key: str,
    value: Any,
    *,
    durability: str = "ephemeral",
    status: str = "verified_active",
    reason: str = "",
    step: int | None = None,
) -> None:
    """Ghi/ghi đè 1 dữ kiện kỹ thuật vào `verified_facts` (kênh `action_result`, không bị soát `dom_text`)."""
    if not isinstance(memory, dict):
        return
    entry = {
        "key": key,
        "value": value,
        "source": "browser_tools.verify_outcome",
        "channel": "action_result",
        "evidence": {"channel": "action_result", "step": step if step is not None else 0, "exact_text": ""},
        "durability": durability,
        "status": status,
        "reason": reason[:200],
    }
    vf = memory.get("verified_facts")
    if isinstance(vf, dict):
        vf[key] = entry
    elif isinstance(vf, list):
        memory["verified_facts"] = [e for e in vf if not (isinstance(e, Mapping) and e.get("key") == key)] + [entry]
    else:
        memory["verified_facts"] = {key: entry}
