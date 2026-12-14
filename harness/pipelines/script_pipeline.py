"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM

    Cách hoạt động:
      Mở "Trạm kiểm thẻ thành viên" (nếu đang hiện), chỉ điền và gửi khi cả 4 selector đều duy nhất và
      đang hiển thị. Giao diện khác đi hoặc thao tác lỗi thì trả `fallback_to_agent=True` cho vòng lặp Agent.
      Cố ý không dò theo nhãn cho giao diện biến thể: bộ tự kiểm yêu cầu Đề 2 nhường cho Agent.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Trên UI tĩnh có đủ 4 selector duy nhất: hoàn tất Phòng 0 trong < 1s với $0 LLM (`ok=True`, `passed=True`).
      - Trên UI biến đổi (đổi id ngẫu nhiên / đổi thứ tự ô): không crash, không bấm nhầm, trả ngay
        `fallback_to_agent=True` để Agent đọc nhãn `<label>` thật và dùng `{{VAULT_PASSWORD}}`.
    """
    required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")
    try:
        kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
        if kiosk_btn.count() == 1:
            kiosk_btn.click(timeout=2000)

        fields = [page.locator(sel) for sel in required_selectors]
        if any(f.count() != 1 or not f.is_visible() for f in fields):
            return _fallback("NOT_FOUND", f"Selector cứng không khớp ({required_selectors}) → chuyển sang vòng lặp Agent.")

        member, password, booking, submit = fields
        member.fill(str(credentials["member_id"]), timeout=2000)
        password.fill(str(credentials["password"]), timeout=2000)
        booking.fill(str(credentials["booking_code"]), timeout=2000)
        submit.click(timeout=2000)
    except Exception as exc:  # noqa: BLE001 — lỗi ở đây không được làm sập phiên, Agent sẽ làm tiếp
        # Chỉ ghi loại lỗi: thông báo của Playwright có thể chứa giá trị đang điền (mật khẩu)
        return _fallback("EXEC_ERROR", f"Script gặp {type(exc).__name__} → chuyển sang vòng lặp Agent.")

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "Đã gửi biểu mẫu Tiền Sảnh bằng script $0.",
    }


def _fallback(error_code: str, detail: str) -> dict[str, Any]:
    return {"ok": False, "passed": False, "error_code": error_code, "fallback_to_agent": True, "detail": detail}
