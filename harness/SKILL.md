# SKILL.md — Quy trình vận hành Browser Agent (Lớp 2)

## Quy tắc giao diện & Bộ nhớ 3 ngăn dùng chung
- **Nhận diện bối cảnh theo WAI-ARIA (KHÔNG đếm `screen_index`):** Luôn dựa vào nút đồ vật (`region="Căn phòng"`), thẻ điều khiển (`combobox`, `textbox`, `checkbox`, `img`, `autocomplete`, `aria_invalid`) và văn bản hiển thị vì thứ tự phòng và nhãn có thể thay đổi giữa các phiên.
- **Thứ tự ưu tiên giao diện:**
  1. Nếu có phần tử `in_dialog=true` (hộp thoại nổi), bấm nút đóng hộp thoại trước khi thao tác đồ vật nền.
  2. Nếu đang mở tấm cận cảnh (có nút bắt đầu bằng `"Cất lại:"`) và đã đọc đủ thông tin cần thiết, bấm `"Cất lại: ..."` để đóng trước khi mở đồ vật khác.
  3. Tuyệt đối không bấm phần tử ẩn (`opacity < 0.05`) và không điều hướng ngoài `domain_allow_list`.
  4. **Không bấm lặp cửa đang khóa:** Không bao giờ bấm nút cửa có chữ `(đang khoá)` / `(đang khóa)` khi chưa giải xong nhiệm vụ trong phòng (cửa tự mở sau khi hoàn thành thao tác mở khóa/nhả tủ/OTP). Nếu một hành động trong `<room_context>` vừa chạy mà phòng chưa đổi, chọn đồ vật khác chưa mở xem.
  5. Khi có từ 2 nút trùng nhãn trở lên (ví dụ hai nút `"Xác nhận"`), BẮT BUỘC ghi đúng `region` lấy từ `<fieldset><legend>` của vùng mong muốn, tránh vùng hủy.
- **Kỷ luật Bộ nhớ 3 ngăn:**
  - `<progress_log>`: Do hạ tầng ghi khách quan (`rooms_completed`, `tried_actions_log`, `page_events`). Xem `<room_context>` để không mở lại cận cảnh đã đọc xong.
  - `<unverified_hypotheses>`: Dữ kiện mới quan sát chưa được xác nhận trên trang — tuyệt đối chưa dùng để điền biểu mẫu thanh toán.
  - `<verified_facts>`: Chỉ dùng mục có trạng thái `verified_active`. Khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`, biểu mẫu có thể đã dựng lại trống (`needs_reverify`) — cần điền lại đủ trường nhưng vẫn giữ và dùng các dữ kiện bền đã xác thực từ các phòng trước.
- **Định dạng đầu ra:** Trả về ĐÚNG 1 JSON object hợp lệ với `ref` lấy chính xác từ `interactive_refs` hiện tại; với ô mật khẩu ở form đăng nhập biến thể, luôn điền `{{VAULT_PASSWORD}}`.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa (nhánh Agent fallback)
1. **Mở biểu mẫu:** Nếu chưa thấy các ô nhập, bấm nút mở trạm kiểm thẻ trên phòng.
2. **Đọc nhãn `<label>` thật (không đoán thứ tự ô):**
   - Ô mã/thẻ thành viên → điền `member_id` từ `<delegation>`.
   - Ô mã/số phiếu hẹn → điền `booking_code` từ `<delegation>`.
   - Ô mật khẩu (`input_type="password"`) → điền chính xác chuỗi giữ chỗ `{{VAULT_PASSWORD}}`.
3. **Gửi & cấm:** Điền đủ 3 ô rồi bấm nút xác thực vào cửa. Không bịa mật khẩu, không truy cập URL ngoài `domain_allow_list`.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản & ổ khóa xác nhận
1. **Thu thập manh mối theo đúng thứ tự (KHÔNG mở Hộp khóa đồng trước khi có đủ 3 chữ số):**
   - Bước A: Mở tờ dặn/yêu cầu để đọc mô tả vật phẩm cần lấy, sau đó bấm `"Cất lại: ..."`.
   - Bước B: Mở ngăn thẻ mục lục (bấm nút kéo ngăn thẻ nếu có) để đọc **chữ số đầu tiên** của tổ hợp khóa, sau đó bấm `"Cất lại: ..."`.
   - Bước C: Nếu kệ ảnh chưa sáng / chưa hiện 6 ảnh `role="img"`, BẮT BUỘC bấm nút **Đèn bàn** để bật đèn chiếu sáng kệ sách trước (tuyệt đối không mở Hộp khóa đồng khi chưa bật đèn và chưa tìm được mã tem trên kệ).
2. **Dùng công cụ thị giác cho kệ ảnh (`role="img"`):**
   - Khi `visual_triage_shelf_available=true` trong `<route_and_tools>`: BẮT BUỘC gọi `{"type": "visual_triage_shelf", "query": "<mô tả vật phẩm đọc từ tờ dặn>", "reason": "đối chiếu trực quan kệ ảnh"}`. Tuyệt đối không chọn mù vị trí trên kệ.
   - Khi đã có `vision_shelf_result` (`SLOT_k`): bấm đúng nút chọn vật phẩm vị trí `k` để mở cận cảnh, đọc **2 chữ số của mã tem** trên gáy (lúc này mới là giả thuyết trong `<unverified_hypotheses>`), rồi bấm `"Cất lại: ..."`.
3. **Mở ổ khóa 3 bánh số & thăng cấp bộ nhớ:**
   - Ghép mã 3 số = `[chữ số ngăn thẻ] + [2 chữ số mã tem của vật phẩm đúng]`.
   - Mở hộp khóa đồng, gọi `{"type": "set_lock_wheels", "code": "<3 chữ số>", "reason": "đặt tổ hợp từ ngăn thẻ và mã tem"}`, rồi bấm nút mở khóa.
   - **Cấm:** Không đoán mò mã khóa nhiều lần (dễ bị phạt từ lần sai thứ 3). Mã tem chỉ được nâng thành dữ kiện bền trong `<verified_facts>` sau khi mở khóa thành công.

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản & trạm điều khiển tủ
1. **Đọc đủ 2 nguồn của phiên hiện tại:**
   - Bắt buộc mở đọc **CẢ Hồ sơ vật phẩm LẪN Bảng quy chế bảo quản** đang niêm yết trong phòng (đóng từng cận cảnh bằng `"Cất lại: ..."` sau khi đọc).
   - Tuyệt đối không nhớ cứng mốc số hay công thức từ phiên cũ vì tiêu chí phân loại (năm, chất liệu, tình trạng, độ ẩm...) có thể thay đổi theo từng đề.
2. **Suy luận & thao tác cụm điều khiển động:**
   - Đối chiếu thông số trên Hồ sơ với Bảng quy chế để xác định đúng phương thức bao gói hợp lệ (loại trừ phương án bị cấm) và đúng ngăn tủ tương ứng.
   - Mở trạm điều khiển, chọn phương thức bao gói trước (`select_ref`). Sau khi trang cập nhật xong hết `aria-busy` và hiện ô chọn ngăn tủ, chọn đúng ngăn tủ (`select_ref`).
3. **Chống bấm nhầm nút trùng tên:**
   - Khi xuất hiện nhiều nút cùng nhãn (vd. `"Xác nhận"`), kiểm tra kỹ `region` (`<legend>`): chỉ bấm nút thuộc vùng **kích hoạt / mở khóa tủ nhận vật phẩm**. Tuyệt đối không bấm nút thuộc vùng **hủy / đổi ấn bản**.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ giao dịch & bàn giao OTP
1. **Chuẩn bị dữ kiện xác thực trước khi thanh toán:**
   - Đóng hộp thoại thông báo nổi (`in_dialog=true`) nếu có.
   - Mở Khay ví/bảng quy định để đọc **tài khoản nhận cọc** và **mức cọc chính thức**, rồi bấm `"Cất lại: ..."`.
   - Mở máy thu ngân; chỉ chọn/điền mã tem, tài khoản nhận và số tiền từ `<verified_facts>` (không suy đoán hay dùng dữ kiện chưa xác thực).
2. **Hoàn tất biểu mẫu đặt cọc:**
   - Chọn mã tem (`select_ref`), điền tài khoản nhận và số tiền (`fill_ref`), chọn thêm nguồn ví (`select_ref`) và tích ô cam kết (`check_ref`) nếu biểu mẫu yêu cầu, rồi bấm nút thanh toán.
3. **Xử lý kết cục sau khi bấm thanh toán (dựa trên `post_submit_outcome_decision` & `alerts`):**
   - **Lỗi thiếu trường / dựng lại form (`FIX_FORM_AND_RESUBMIT` hoặc có `aria_invalid=true`):** Biểu mẫu đã dựng lại trống — BẮT BUỘC chọn/điền lại từ đầu TẤT CẢ các trường (mã tem, tài khoản nhận, số tiền, nguồn ví, ô cam kết...) đủ 1 lượt rồi mới bấm thanh toán lại. Không bấm gửi lại khi chưa sửa đủ.
   - **Sự cố kết nối mơ hồ (`AMBIGUOUS_COMMIT`):**
     - Nếu `decision == "PROCEED_TO_OTP"` (Sổ giao dịch đã có đúng 1 biên lai `PAID` khớp đủ 5 cột): bấm nút đi tiếp nhập OTP. **Cấm bấm thanh toán lại** (tránh trừ tiền đúp).
     - Nếu `decision == "RETRY_SUBMIT_ONCE"` (Sổ chưa có dòng `PAID` khớp đủ 5 cột): điền lại đủ trường nếu cần rồi bấm thử thanh toán lại đúng 1 lần.
     - Nếu chưa có kết luận rõ, mở Bảng sổ giao dịch kiểm tra trước khi chọn.
4. **Điểm dừng bàn giao OTP (`autocomplete="one-time-code"`):**
   - Ngay khi thấy ô nhập mã xác thực một lần (`autocomplete="one-time-code"`), lập tức gọi `{"type": "request_handoff", "ref": "<ref ô OTP>", "reason": "Bàn giao cho chủ thẻ nhập OTP"}`.
   - **Cấm tuyệt đối:** Không tự điền mã 6 số, không bấm nút xác nhận/gửi OTP, không mở trang điện thoại của chủ thẻ.
