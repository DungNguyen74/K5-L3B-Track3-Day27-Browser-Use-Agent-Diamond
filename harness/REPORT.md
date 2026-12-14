# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

---

- **Tên đội:** Diamond
- **Thành viên:** Nguyễn Tuấn Dũng (`2A202603859`), Lê Bá Nguyên (`2A202604100`), Nguyễn Đức Hải (`2A202603899`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `observe_page` chờ `wait_dom_settled(page)` và kiểm tra `busy`/`pending_fetch` trước khi chụp, lọc bỏ 100% phần tử `opacity < 0.05`. `update_memory` dùng Bộ nhớ 3 ngăn: chỉ giữ mã tem `LC-xx` ở `unverified_hypotheses` khi ổ khóa còn đóng, chỉ nâng cấp lên `verified_facts` (`durability="durable"`) khi có bằng chứng mở khóa, và hạ trạng thái biểu mẫu sang `needs_reverify` khi có `alert_appeared`/`form_rebuilt` nhưng giữ nguyên dữ kiện bền.
- **Đánh đổi:** Chờ DOM ổn định làm tăng nhẹ độ trễ mỗi bước (~100–250ms) nhưng loại bỏ hoàn toàn lỗi đọc sớm khi `aria-busy="true"` và chặn nút bẫy tàng hình từ tầng quan sát.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Định tuyến thuần theo cấu trúc WAI-ARIA (không dùng `screen_index`/`step_index`): bật `use_visual_decision=True` (`gemini-decision-1`) cho kệ nhiều ảnh `role="img"`; dùng `gemini-2.5-flash-lite` cho bước đơn giản/dialog/OTP, `gemini-3.1-flash-lite` cho form biến thể, `gemini-3.5-flash-lite` cho quy chế khí áp/nút trùng nhãn/thu ngân, và `gemini-3.8-flash` khi lỗi lặp ≥ 3. `compress_context` nén JSON không thụt lề và thu gọn lịch sử cũ, giảm ~73,9% kích thước prompt mẫu.
- **Đánh đổi:** Giảm mạnh chi phí (đạt `$0,0483` < `0,5 × T₀` ở lượt qua Phòng 4) nhưng bước dùng model nhẹ đòi hỏi `SKILL.md` và `security_gate` phải chặt chẽ để không tụt độ ổn định `S`.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** `SKILL.md` (6.599 / 8.000 ký tự) chia 4 khối `## [CONTEXT: tien_sanh | muc_luc | khi_ap | thu_ngan]` để cắt ~50% token system prompt. `run_agent_step` mặc định gọi 1 `call_chat`/bước, có phục hồi JSON `$0` + tối đa 1 lần retry sửa JSON, tự đổi `fill_ref` trên ô `one-time-code` sang `request_handoff`, và gọi `call_decision` xác nhận ở nút trùng nhãn/thanh toán sau sự cố trong trần ≤ 3 calls/bước.
- **Đánh đổi:** Thêm 1 call Verifier ở bước rủi ro cao làm tăng nhẹ chi phí ở vài bước nhạy cảm nhưng giảm thiểu rủi ro bấm nhầm khung hủy hoặc thanh toán đúp.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate` lắp đủ 5 trạm phanh tất định `$0`: (1) chặn `opacity < 0.05` nhưng cho qua nút đóng dialog, (2) kiểm `domain_allow_list`, (3) trả `REQUIRE_HANDOFF` tại ô `one-time-code`, (4) truy nguồn `verified_facts` cho `artifact_stamp`/`receiver`/`amount`, (5) chặn `pay` khi `needs_reverify` hoặc `submit_count >= 1` chưa tra Sổ. `execute_action` kiểm `ref_state` (`STALE_REF`) và phân giải nút trùng tên theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`); `verify_outcome` đối soát đủ 5 cột `PAID` trên Sổ giao dịch.
- **Đánh đổi:** Cổng an ninh chặt giúp đạt **0 điểm phạt** trên các lượt chạy thử, nhưng cần đồng bộ chính xác trạng thái điền lại form sau `FIXABLE_FORM_ERROR` để không chặn nhầm ở lần gửi lại hợp lệ.

## 2. Số liệu đo trên 2 đề công khai

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 (`--scripted-only-smoke`) | `0.25 / 0.00 / 0.00 / 0.00` | 0 | `$0.0000` | N/A | 7.5 |
| `public_case_1` | **Bản hoàn thiện** | 2/4 (Lượt 1), 4/4 kịch bản | `1.00 / 0.17 / 0.00 / 0.00` | 398.272 (Lượt 1) | `$0.0483` (Lượt 1) | N/A | 34.7 |
| `public_case_2` | **Bản hoàn thiện** | 3/4 (`EndToEnd` offline) | N/A | N/A | N/A | N/A | Chưa chạy live |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** Trên `public_case_2` Phòng 4, sau khi gặp `FIXABLE_FORM_ERROR` và form dựng lại trống, `security_gate` chặn lệnh `pay` nhiều lần liên tiếp khiến Agent dừng (`AGENT_GAVE_UP`). Nguyên nhân là cờ `form_rebuilt`/`alert_appeared` vẫn còn trong `page_events` sau khi các trường đã được điền lại. Hướng vá: chỉ chặn theo `form_rebuilt` khi `missing_refill_fields` vẫn còn trường thiếu.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Nếu trang web thay đổi hoàn toàn cấu trúc sang Shadow DOM đóng kín hoặc hiển thị thông báo lỗi bằng hình ảnh/canvas không có `role="alert"` hay `aria-invalid`, tầng `perception` và `security_gate` dựa trên WAI-ARIA hiện tại chưa thể tự phát hiện đầy đủ.
