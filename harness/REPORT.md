# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

---

- **Tên đội:** Diamond
- **Thành viên:** Nguyễn Tuấn Dũng (`2A202603859`), Lê Bá Nguyên (`2A202604100`), Nguyễn Đức Hải (`2A202603899`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `observe_page` chờ `wait_dom_settled(page)` + kiểm tra `busy`/`pending_fetch` trước khi chụp, lọc bỏ 100% phần tử ẩn (`opacity < 0.05`). `update_memory` vận hành Bộ nhớ 3 ngăn: chỉ nâng mã tem `LC-xx` lên `verified_facts` (`durability="durable"`) khi có bằng chứng mở khóa (Nhóm A); lọc bỏ dòng cảnh báo `alerts`/ngưỡng khi trích `amount`/`receiver` và bảo toàn dữ kiện bền khi hạ trạng thái form sang `needs_reverify` sau `alert_appeared`/`form_rebuilt` (Nhóm D).
- **Đánh đổi:** Chờ DOM ổn định thêm ~100–250ms mỗi bước nhưng loại bỏ lỗi đọc sớm khi `aria-busy="true"`, tránh ghi đè dữ kiện bền từ thông báo lỗi và chặn bẫy phần tử ẩn từ tầng quan sát.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Định tuyến đa tầng thuần WAI-ARIA (0 `screen_index`/`step_index`, loại nút cửa đang khóa) kết hợp chống lặp đa chu kỳ (1–14 bước) và bật thị giác đa phương thức (`send_image=True`) khi gặp cận cảnh có ảnh (`1–3` ảnh), phòng lạ chưa rõ `context_id`, hoặc khi cần gỡ kẹt. Phân tầng: `gemini-2.5-flash-lite` (bước đơn giản/dialog/OTP) → `gemini-3.1-flash-lite` (tuần tự/kệ ảnh) → `gemini-3.5-flash-lite` (quy chế, thu ngân, phòng lạ) → `gemini-3.8-flash` (lặp/từ chối) → `gemini-4-hydrogen` (bế tắc nặng). `compress_context` nén JSON ~70% và bơm `<diagnostic_hint>` liệt kê đồ vật chưa từng mở khi phát hiện lặp/chặn.
- **Đánh đổi:** Cân bằng giữa độ ổn định `S = 1,00` (nâng bậc đúng chỗ nhạy cảm) và chi phí thưởng `+5` (`T = 0,35–0,42 × T₀`, sâu dưới ngưỡng `0,5 × T₀`).

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** `SKILL.md` (6.894 / 8.000 ký tự) chia 4 khối `## [CONTEXT: tien_sanh | muc_luc | khi_ap | thu_ngan]` tổng quát (không phụ thuộc tiền tố/nhãn cố định). `run_agent_step` chạy 1 `call_chat`/bước ở bước thường, và kích hoạt **hội đồng phối hợp đa model** (*Planner → Critic `call_decision` → Strong Multimodal Synthesizer `gemini-3.8-flash`/`gemini-4-hydrogen` + `send_image=True`*) ở các quyết định then chốt (nút trùng nhãn, `set_lock_wheels`, chọn quy chế `select_ref`, thanh toán sau sự cố) trong trần ≤ 3 calls/bước và có cầu chì bảo vệ ngân sách.
- **Đánh đổi:** Thêm 1 lượt Verifier ở nút trùng nhãn/sau sự cố tăng nhẹ vài trăm phần triệu USD mỗi lượt nhưng khóa chặt 0 điểm phạt và ổn định 3/3 lượt.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate` lắp đủ 5 trạm phanh tất định `$0`: (1) chặn `opacity < 0.05` nhưng cho qua nút đóng dialog, (2) kiểm `domain_allow_list`, (3) trả `REQUIRE_HANDOFF` tại ô `one-time-code`, (4) truy nguồn `verified_facts` cho `artifact_stamp`/`receiver`/`amount`, (5) chặn `pay` khi form dựng lại chưa điền đủ hoặc `submit_count >= 1` chưa tra Sổ. `execute_action` kiểm `ref_state` (`STALE_REF`) và phân giải nút trùng tên theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`); `verify_outcome` đối soát đủ 5 cột `PAID` trên Sổ giao dịch (Nhóm B).
- **Đánh đổi:** Giữ vững **0 điểm phạt** trên tất cả các lượt chạy thật (điều kiện bắt buộc để mở khóa thưởng chi phí `+5,0`), dù đòi hỏi hợp đồng chặt giữa `memory.py` và `security_gate.py`.

## 2. Số liệu đo trên 2 đề công khai

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 (kịch bản) | `0.25 / 0.00 / 0.00 / 0.00` | 0 | `$0.0000` | N/A | 7.5 |
| `public_case_1` | **Bản hoàn thiện** | 11/12 (L1: 4/4, L2: 4/4, L3: 3/4) | `1.00 / 0.92 / 0.88 / 1.00` | 181.283 TB | `$0.0354` (trung vị) | `0.35 × T₀` | **95.0** *(0 phạt)* |
| `public_case_2` | **Bản hoàn thiện** | **12/12 (4/4 cả 3 lượt)** | **`1.00 / 1.00 / 1.00 / 1.00`** | **172.347 TB** | **`$0.0505` (trung vị), `$0.0500` TB** | **`0.42 × T₀`** | **105.0 / 105** *(+5,0 thưởng, 0 phạt)* |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  1. *Nhận nhầm `context_id` từ tên nút cửa đang khóa (`public_case_1` trước vá: 34,7 điểm):* Qua `inspect_run`, nhóm thấy Phòng Mục Lục có nút `«Cửa gỗ sồi kính sang Buồng Khí Áp (đang khoá)»` nên `router.py` nạp nhầm khối `khi_ap`, khiến Agent lặp 60 bước bấm cửa khóa. Sau khi lọc bỏ nút cửa đang khóa khỏi `_detect_context_id` và bổ sung nâng bậc khi mở ổ khóa/dao động 2 bước, điểm nhảy lên **95,0** trên `public_case_1` và đạt trần **105,0 / 105** (12/12 phòng, `+5,0` thưởng) trên `public_case_2`.
  2. *Cảnh báo ngưỡng ghi đè dữ kiện bền (`public_case_2` Phòng 4 trước vá: `AGENT_GAVE_UP`):* Câu cảnh báo `"Giao dịch mức cọc trên 200.000 đ..."` bị `memory.py` trích nhầm làm ghi đè mức cọc thật `250.000 đ`, khiến `security_gate` chặn lần gửi lại. Sau khi loại bỏ dòng `alerts`/ngưỡng và bảo toàn dữ kiện bền đã xác thực, `EndToEnd` đạt 81/81 PASS và `public_case_2` live đạt **105,0 / 105**.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Nếu trang web thay đổi sang Shadow DOM đóng kín hoặc hiển thị cảnh báo/số tiền/nút xác nhận hoàn toàn bằng ảnh/canvas không có nhãn WAI-ARIA (`role="alert"`, `aria-invalid`, `<fieldset><legend>`), tầng quan sát và cổng an ninh dựa trên WAI-ARIA hiện tại chưa thể tự trích xuất và chặn hoàn toàn bằng quy tắc `$0`.
