# Mô hình dữ liệu

Một lần chạy gắn với một board, một scope và một bản cấu hình đã xác nhận. Cùng capture, profile và phiên bản thuật toán phải tái tạo được kết quả. Dữ liệu được lưu thành tệp dưới thư mục do người dùng chọn.

| Đối tượng | Định danh và nội dung cần giữ | Quan hệ và kiểm tra |
|---|---|---|
| Board và netlist | board_id, bản export, refdes, part number, pin, net, interface | Một net nối nhiều pin. Giữ cả refdes khi nhiều device cùng part number. Mapping còn mơ hồ cần kỹ sư chọn. |
| Catalog LSIO | tên file, hash, sheet, dòng, Function, Parameter, Symbol, Note | Giữ từng dòng nguồn. Phân biệt mục đánh giá, tham khảo, đầu vào tính toán. |
| Profile đã xác nhận | profile_id, revision, device, interface, mode, tần số/điều kiện, danh mục test_id | Snapshot cố định trước arm. Hai nguồn mâu thuẫn cần quyết định có ghi lại. JSON, form, EE Plan và AI dùng chung quy tắc kiểm tra. |
| Test case | test_id, tín hiệu cần thu đồng thời, phương pháp, loại sự kiện, ngưỡng, đơn vị, toán tử và giới hạn, nguồn | test_id duy nhất trong profile. Phân biệt ngưỡng decode, mốc tính timing, giới hạn board và dung sai nghiệm thu tool. |
| Mapping | signal → net → channel, khả năng scope, nguồn, xác nhận | Kênh vật lý phải tồn tại; khi đổi scope, đánh dấu mapping mất hiệu lực. Nhiều bài có thể dùng chung SCL/SDA. |
| Recipe | id/revision, interface, tham số, các bước, điều kiện hoàn tất, timeout | Step có thứ tự và đích board. Chụp bản recipe cùng giá trị tham số đã chọn. |
| Run và capture | run_id, capture_id, mode, thời điểm, model/firmware, cấu hình thực tế, transcript | Mỗi lần arm có capture_id mới. Mọi kênh của phép đo liên kênh ở cùng record hoặc có bằng chứng đồng bộ. |
| Cấu hình độ không đảm bảo timing | Nguồn Auto/Manual, model, hệ số cảnh báo, độ lệch còn lại sau deskew, thông số dùng cho từng kênh | Áp dụng cho cả 12 interface. Ở Auto, lưu thông số đọc từ cùng capture và nguồn bảng nhiễu. Manual dùng cấu hình phiên hoặc profile đã nạp. Giữ lý do nếu thiếu đầu vào hoặc không tra được. |
| Waveform | capture_id, channel, raw samples, encoding, calibration, gốc và bước thời gian, đơn vị | Lưu mảng `.npy` trong thư mục run, lưu preamble và đường dẫn tệp trong báo cáo. Kiểm tra độ dài và chất lượng trước analysis. Có thể xuất thêm manifest JSON cùng hash của các file mẫu. |
| Sự kiện decode | capture_id, event_id, các channel, protocol, loại, giá trị, sample/time range, complete/incomplete | Dùng cùng trục thời gian với waveform. Capture bị cắt vẫn giữ trường đã hoàn chỉnh. |
| Result | test_id, capture_id, giá trị/đơn vị, giới hạn thực dùng, verdict, nguyên nhân, event/range quyết định | Một giá trị đại diện; giữ mốc đo/nguồn để review và mở ảnh. Lỗi export tách khỏi kết luận đo. |
| Margin timing | Cờ cảnh báo, phương pháp và giá trị ước tính, khoảng cảnh báo, margin gốc, margin sau điều chỉnh, giá trị và mốc của sự kiện chi phối, lý do thiếu ước tính | Khoảng cảnh báo và margin dùng cùng đơn vị với bài đo. Sự kiện chi phối có thể khác sự kiện của giá trị đại diện. Giữ cấu hình trong Excel và manifest nếu được xuất để đối chiếu khi replay. |
| Evidence và export | run_id, đường dẫn snapshot, waveforms, PNG, report, hash nguồn, mapping sheet/cell | Ghi trên file tạm rồi thay thế sau khi kiểm tra. Thử lại export từ run đã lưu. |
| Proposal | loại, dữ liệu đề xuất, nguồn/trang/dòng, bản sửa, trạng thái xác nhận | Chỉ bản xác nhận được đưa vào profile hoặc recipe. |

**Vòng đời lượt chạy.** Prepared → Configuring → Armed → Waiting for capture → Captured → Evaluating → Completed. Auto gửi lệnh board sau Armed; Manual chờ người dùng gõ. Timeout, mất kết nối hoặc Stop chuyển sang Error hoặc Stopped; hủy bước tiếp theo, lưu kết quả đã xong và ghi rõ tình trạng command đang chạy. Lần thử mới có định danh mới. Xuất report là thao tác riêng, có thể chạy lại trên run cũ.

**Quy tắc kết luận.** Trên từng bài, so sánh các sự kiện hợp lệ sau quy đổi đơn vị. Một sự kiện đủ để đánh giá. Min-only lấy số nhỏ nhất; max-only lấy số lớn nhất. Với hai giới hạn, xét toán tử của từng biên: ưu tiên sự kiện vi phạm, chọn sai lệch tuyệt đối lớn nhất; nếu tất cả đạt, chọn khoảng cách tới biên gần nhất. Nếu bằng nhau, chọn sự kiện sớm nhất để zoom có thể tái lập. Lưu giá trị trước làm tròn. Thiếu sự kiện, giới hạn hoặc dữ liệu hợp lệ: INCONCLUSIVE có lý do. Bài tham khảo hiển thị riêng. Tổng thể FAIL nếu có vi phạm hợp lệ; PASS khi danh mục bài áp dụng có ít nhất một bài và tất cả hoàn thành, đạt; các tình huống còn lại ghi INCONCLUSIVE và trạng thái chạy riêng.
