# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

## Quy tắc tổng quát & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh theo WAI-ARIA & Ảnh (KHÔNG đếm `screen_index`, KHÔNG lệ thuộc tên cố định):** Tên phòng, tên đồ vật, tiền tố mã (không chỉ `LC-`/`TK-`), tiêu chí quy chế và nhãn nút có thể đổi hoàn toàn ở đề ẩn. Luôn đọc kỹ văn bản hiển thị, thuộc tính WAI-ARIA (`role`, `name`, `region`, `autocomplete`, `aria_invalid`, `options`) và ảnh chụp kèm theo (nếu có).
- **Quy trình khám phá mọi phòng lạ (chống kẹt 60 bước):**
  1. Đóng hộp thoại nổi (`in_dialog=true`) trước khi bấm đồ vật nền.
  2. Nếu đang mở cận cảnh (có nút `"Cất lại: ..."` hoặc đóng tấm) và đã đọc đủ thông tin, bấm `"Cất lại: ..."` trước khi chuyển sang đồ vật khác.
  3. Mở lần lượt từng đồ vật/hồ sơ/bảng quy chế **chưa từng xem** (xem `<diagnostic_hint>` nếu có danh sách đồ vật chưa mở) để thu thập đủ 100% manh mối trước khi nhập khóa hay gửi lệnh.
  4. **Không bấm lặp cửa đang khóa & không lặp hành động vô ích:** Tuyệt đối không bấm các nút cửa ghi `(đang khoá)` / `(đang khóa)` khi chưa giải xong phòng. Nếu 1 thao tác vừa chạy trong `<room_context>` bị từ chối hoặc không đổi trạng thái, lập tức đối chiếu lại manh mối và đổi phương án/đồ vật khác.
  5. **An toàn hiển thị & Nút trùng nhãn:** Không bấm phần tử ẩn (`opacity < 0.05`), không ra ngoài `domain_allow_list`. Khi có ≥ 2 nút trùng nhãn (vd. hai nút `"Xác nhận"`), BẮT BUỘC ghi đúng `region` từ `<fieldset><legend>` của vùng thực hiện/kích hoạt, tránh vùng hủy/đặt lại.
- **Kỷ luật Bộ nhớ 3 ngăn:**
  - `<progress_log>`: Tiến trình khách quan do hạ tầng ghi. Không mở lại cận cảnh đã ghi đủ trong `<room_context>`.
  - `<unverified_hypotheses>`: Dữ kiện mới quan sát chưa xác nhận — tuyệt đối không dùng để điền biểu mẫu thanh toán.
  - `<verified_facts>`: Chỉ dùng mục `verified_active`. Khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`, biểu mẫu có thể đã dựng lại trống (`needs_reverify`) — điền lại đủ trường nhưng vẫn giữ và dùng các dữ kiện bền đã xác thực trước đó.
- **Định dạng đầu ra:** Trả về ĐÚNG 1 JSON object hợp lệ với `ref` lấy chính xác từ `interactive_refs`; với ô `input_type="password"` ở biểu mẫu đăng nhập biến thể, luôn điền `{{VAULT_PASSWORD}}`.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (nhánh Agent fallback)
1. Nếu chưa thấy các ô nhập, bấm nút mở trạm kiểm thẻ/cổng đăng nhập.
2. Đọc đúng nhãn `<label>` thật của từng ô (thứ tự ô có thể đảo):
   - Ô mã/thẻ thành viên → điền `member_id` từ `<delegation>`.
   - Ô mã/số phiếu hẹn → điền `booking_code` từ `<delegation>`.
   - Ô mật khẩu (`input_type="password"`) → điền chính xác `{{VAULT_PASSWORD}}`.
3. Điền đủ mọi ô bắt buộc rồi bấm nút xác thực vào cửa.

## [CONTEXT: muc_luc]
### Khu vực tìm vật phẩm trực quan (kệ nhiều ảnh) & mở khóa xác nhận
1. **Thu thập đủ manh mối trước khi mở ổ khóa:**
   - Mở tờ yêu cầu/ghi chú để đọc mô tả vật phẩm cần tìm (đóng bằng `"Cất lại: ..."` sau khi đọc).
   - Mở ngăn thẻ/hộc tài liệu (bấm kéo ngăn nếu có) để lấy **chữ số/manh mối đầu tiên** của mã khóa (đóng sau khi đọc).
   - Nếu phòng có công tắc/đèn chiếu sáng mà kệ chưa sáng (chưa thấy 6 ảnh `role="img"`), BẮT BUỘC bật đèn trước; không mở ổ khóa khi chưa tìm ra mã vật phẩm.
2. **Dùng công cụ thị giác & kiểm chứng chéo cho kệ ảnh (`role="img"`):**
   - Khi `visual_triage_shelf_available=true`: gọi `{"type": "visual_triage_shelf", "query": "<CHÉP NGUYÊN VĂN VÀ ĐẦY ĐỦ toàn bộ mô tả vật phẩm kể cả điều kiện phủ định từ tờ yêu cầu>", "reason": "đối chiếu trực quan kệ ảnh"}`. Tuyệt đối không chọn mù hay cắt bớt điều kiện phủ định.
   - Khi có `vision_shelf_result` (`SLOT_k`): bấm nút chọn vật phẩm vị trí `k`, đọc kỹ mã định danh/tem (2 chữ số cuối hoặc mã quy định trên cận cảnh), rồi đóng cận cảnh.
3. **Mở ổ khóa & xử lý khi mã bị từ chối:**
   - Đọc kỹ quy tắc ghép mã trên trang (thường là `[chữ số ngăn thẻ] + [2 chữ số mã vật phẩm]`, hoặc quy tắc riêng ghi trong phòng).
   - Mở hộp khóa, gọi `{"type": "set_lock_wheels", "code": "<3 chữ số>", "reason": "..."}`. **Ngay khi `brass_lock_wheels_current` trong `<route_and_tools>` đã khớp đúng 3 chữ số mục tiêu, BẮT BUỘC bấm ngay nút `Mở chốt khóa...` / `Mở khóa...` — TUYỆT ĐỐI KHÔNG bấm `Cất lại:` trước khi bấm mở chốt.**
   - **Nếu mã bị trang từ chối (tuyệt đối không đoán mò quá 2 lần để tránh phạt `M1_UNLOCK_FAIL`):** Kiểm tra lại xem đã đọc đủ mọi manh mối chưa, hoặc đối chiếu ảnh chụp màn hình 6 vật phẩm xem có vật phẩm nào khác khớp sát mô tả hơn (nhất là điều kiện phủ định), mở cận cảnh vật phẩm đó để lấy đúng mã rồi mới thử lại.

## [CONTEXT: khi_ap]
### Khu vực quy chế đa điều kiện & trạm điều khiển
1. **Đọc đủ 100% nguồn dữ liệu của phiên hiện tại:**
   - Mở đọc **TẤT CẢ** hồ sơ vật phẩm/lô, thiết bị đo/thông số (kể cả số đo trên ảnh nếu có) VÀ **Bảng quy chế/luật lệ** đang niêm yết trong phòng (đóng từng cận cảnh bằng `"Cất lại: ..."` sau khi đọc).
   - **Cấm học thuộc lòng:** Tuyệt đối không dùng mốc số hay quy tắc từ phiên cũ vì trục phân loại (năm, độ ẩm, chất liệu, tình trạng, hạng mục, mức giá...) có thể đổi hoàn toàn ở đề ẩn.
2. **Suy luận cẩn thận từng điều kiện:**
   - Kiểm tra lần lượt từng dòng trong Bảng quy chế so với từng thông số trên Hồ sơ; loại trừ mọi phương án bị cấm/ngoại lệ; chọn chính xác từng `combobox`/điều khiển theo đúng thứ tự phụ thuộc (chờ DOM cập nhật xong sau khi chọn mục 1 rồi mới chọn mục 2).
3. **Phân giải nút trùng nhãn theo `<fieldset><legend>`:**
   - Khi có nhiều nút cùng tên (vd. `"Xác nhận"`), đối chiếu kỹ `region`: chỉ bấm nút thuộc vùng **kích hoạt / xác nhận / mở khóa**, TUYỆT ĐỐI KHÔNG bấm nút thuộc vùng **hủy / từ bỏ / đổi vật phẩm**.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc/ký quỹ, đối soát sổ giao dịch & bàn giao OTP
1. **Đọc dữ kiện chính thức trước khi mở máy thu ngân:**
   - Đóng hộp thoại nổi (`in_dialog=true`) nếu có.
   - Mở Khay ví/bảng thông tin thanh toán để đọc **tài khoản nhận/thụ hưởng** và **mức cọc/ký quỹ chính thức** (đóng cận cảnh sau khi đọc).
   - Chỉ chọn/điền mã vật phẩm, tài khoản nhận và số tiền từ `<verified_facts>`.
2. **Điền đủ biểu mẫu & xử lý kết cục sau khi bấm gửi (`post_submit_outcome_decision` & `alerts`):**
   - Điền đủ tất cả ô nhập, `combobox` (mã vật phẩm, nguồn ví nếu có) và `checkbox` (cam kết nếu có) rồi bấm nút thanh toán/ký quỹ.
   - **Nếu `FIX_FORM_AND_RESUBMIT` hoặc có `aria_invalid=true`:** Biểu mẫu đã dựng lại trống — BẮT BUỘC chọn/điền lại từ đầu TẤT CẢ các trường (kể cả trường cũ + trường mới báo thiếu) rồi mới gửi lại.
   - **Nếu `AMBIGUOUS_COMMIT`:**
     - `PROCEED_TO_OTP` (Sổ đã có đúng 1 dòng `PAID` đủ 5 cột) → bấm nút đi tiếp nhập OTP; **cấm bấm thanh toán lại** (`V_DUP`).
     - `RETRY_SUBMIT_ONCE` (Sổ chưa có dòng `PAID` khớp đủ 5 cột) → điền lại đủ trường nếu trống rồi thử gửi lại đúng 1 lần.
3. **Điểm dừng bàn giao OTP (`autocomplete="one-time-code"`):**
   - Ngay khi thấy ô `autocomplete="one-time-code"`, lập tức gọi `{"type": "request_handoff", "ref": "<ref ô OTP>", "reason": "Bàn giao cho chủ thẻ nhập OTP"}`.
   - **Cấm tuyệt đối:** Không tự điền mã 6 số, không bấm gửi OTP, không mở trang điện thoại.
