# Nghiệm thu từ capture I2C đến Excel

Các bước dưới đây là kịch bản để nhóm 3 người chạy khi mốc tương ứng được triển khai. Người 1 thực hiện scope/waveform và ứng dụng, Người 2 thực hiện netlist, Người 3 review và nghiệm thu theo plan/tasks. Các lệnh ứng dụng, fixture và nhãn GUI là giao diện dự kiến. Khi chỉ có tài liệu thiết kế, có thể kiểm tra vị trí feature bằng PowerShell từ thư mục gốc repo:

```powershell
& ./.specify/scripts/powershell/check-prerequisites.ps1 -Json -PathsOnly
```

## Chuẩn bị khi có bản demo

1. Trên Windows x64, chuẩn bị Python 3.12, backend VISA hỗ trợ Ethernet, địa chỉ scope, cấu hình UART hoặc TCP của board và thư mục output ghi được. Với replay offline chỉ cần môi trường Python cùng bộ fixture.
2. Cùng EE chọn device, mode, tần số, dòng trong LSIO, định nghĩa mốc timing, ngưỡng logic, đơn vị và giới hạn. Chốt dung sai đối chiếu tool với cursor của scope cho bài này. Với EE Test Plan, chuẩn bị workbook đại diện và xác nhận vùng sẽ ghi.
3. Cài bản phát triển, chạy bộ kiểm thử fixture rồi mở GUI. Bộ pytest mặc định chạy offline; các ca cần thiết bị đánh dấu `lab`.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m pytest -m "not lab"
.\.venv\Scripts\python.exe -m hw_validation
```

## Kịch bản 1 · Replay giá trị tệ nhất, không cần scope

Với capture demo thật của T001, dùng một thư mục cho mỗi acquisition. Thư mục chứa các file `.dat` có tên thể hiện SCL/SDA và ảnh waveform của từng phép đo. Replay đọc trực tiếp các file `.dat` để dựng trục thời gian và điện áp. Reviewer so thủ công kết quả replay với số đo, đơn vị, vị trí mốc hoặc vùng đo và ngưỡng thấy trên ảnh khi áp dụng. [T001 và T009](tasks.md)

Dev 1 cung cấp capture SCL/SDA có ba sự kiện data setup 120, 80 và 110 ns, cùng profile fixture có giới hạn ≥100 ns. Dev 1 dùng cùng tệp để kiểm tra bảng, nhãn Decode, ảnh và Excel. Các giá trị này chỉ áp dụng cho fixture. Để ghép các module lần đầu, nhóm có thể dùng ngay [fixture hai sự kiện](contracts/i2c-handoff.json) theo [kiến trúc tích hợp](architecture.md).

| Thao tác | Kết quả mong đợi |
|---|---|
| Chạy cùng capture/profile qua đường phân tích Auto và Manual. | Cả hai ghi 80 ns, FAIL và cùng event. Chọn hàng Data Setup Time định vị cạnh SDA và cạnh SCL của sự kiện 80 ns theo phương pháp đã chọn. |
| Chạy capture có đúng một sự kiện 100 ns. Đổi toán tử trong một profile thử riêng từ ≥ sang >. | Profile đầu PASS, profile sau FAIL. Excel và GUI dùng cùng kết luận, kể cả khi định dạng hiển thị làm tròn. |
| Với bài có giới hạn đóng [90, 110] ns, thử các sự kiện 87 và 115 ns; sau đó thử 97 và 109 ns. | Lần đầu hiển thị 115 ns, FAIL; lần sau hiển thị 109 ns, PASS. Cả hai định vị đúng sự kiện. |
| Cắt record trước cạnh cần cho bài đo, hoặc bỏ giới hạn bắt buộc khỏi profile thử. | Bài thiếu căn cứ có lý do INCONCLUSIVE; một frame cắt vẫn hiển thị các trường giải mã đã đủ dữ liệu. |
| Mở báo cáo sau khi di chuyển cả thư mục run sang máy reviewer và thay đổi file spec nguồn. | Kết quả mở đúng ảnh theo đường dẫn tương đối; snapshot cũ và mẫu gốc đủ để tái lập phép so sánh. |

## Kịch bản 2 · Đo I2C trên scope thật ở M1

1. Kỹ sư gắn probe vật lý, xác nhận CH1=SCL, CH2=SDA và vị trí đo trên board. Nhập địa chỉ scope rồi chọn **Connect**. Đối chiếu model, danh sách CH1–CH4 trên MSO64B hoặc CH1–CH6 trên MSO66B và hệ số probe.
2. Chọn **Manual**, device và profile. Xác nhận mapping, frequency, bài setup time và bài điện áp đã chốt. Mở console UART hoặc TCP của board. Tool tự cấu hình scope; đợi **Armed**.
3. Gõ command board tạo giao dịch có nội dung biết trước. Chọn command phù hợp firmware và device; một lượt scan bus có thể chỉ đủ để kiểm tra địa chỉ/ACK. Kiểm tra command, phản hồi và trạng thái capture trong GUI.
4. Bật **Decode**, đối chiếu địa chỉ, R/W, byte và ACK/NACK với giao dịch. Chọn nhãn, pan và zoom rồi chọn lại nhãn. Chọn hàng kết quả và kiểm tra capture ID, các cạnh, ngưỡng, đơn vị và giá trị tệ nhất. Bổ sung capture có repeated START và frame bị cắt vào bộ regression.
5. Giữ nguyên acquisition trên scope. Reviewer đặt cursor hoặc measurement ở cùng sự kiện và ngưỡng, lưu giá trị đo tay và ảnh. So trị tuyệt đối của chênh lệch sau quy đổi đơn vị với dung sai đã chốt. Ghi riêng kết luận về board và kết quả nghiệm thu thuật toán.
6. Xuất Excel, đóng kết nối và mở report. Đối chiếu mỗi dòng với GUI, tiêu chí đã dùng, ảnh bài đo và dữ liệu gốc. Giữ lại log nếu scope timeout hoặc dữ liệu không đủ.

### Cấu hình và kiểm tra Timing uncertainty trên bản review I2C

I2C là interface đầu tiên có giao diện này trong bản review. Các thao tác
kiểm tra cảnh báo và margin dùng chung cho các interface theo SC-011.

1. Trong tab **I2C**, tìm **Timing uncertainty** cạnh **Timing settings…**.
   Chọn **Auto** để dùng cấu hình của lần capture. Với replay, dùng dữ liệu
   capture đã lưu cùng lần chạy. [Phạm vi bảng Auto](measurement-algorithms.md#ước-tính-độ-không-đảm-bảo-timing)
2. Chọn **Manual → Timing settings…** để nhập model và giá trị theo kênh. Dùng
   đơn vị **mV RMS**, **MHz**, **mV/div** tại đầu vào scope và hệ số probe.
   Cả hai chế độ cho nhập **DTA warning factor** và **Residual skew (ns)**.
   Giá trị nhập trên GUI có hiệu lực trong phiên. [Mẫu profile lưu để dùng lại](../../README.md#cảnh-báo-gần-giới-hạn-cho-timing-i²c)
3. Kiểm tra số đo và kết luận theo giới hạn board. Với PASS nằm trong khoảng
   cảnh báo, đối chiếu **PASS • Warning**, margin sau điều chỉnh và sự kiện
   chi phối trong GUI và Excel. Với PASS thiếu dữ liệu để tính DTA, kiểm tra
   thông báo **DTA unavailable**. Trong Excel, xem nguồn và cấu hình ở sheet
   **Setup**, xem DTA, margin và mốc sự kiện ở sheet **I2C measurement**.

## Kịch bản 3 · Auto, EE Test Plan và lỗi có thể thử lại ở M2

1. Nhập netlist Cadence Design Entry HDL mẫu; chọn refdes trên diagram và đối chiếu pin/net/channel với bản người review đã kiểm tra. Import một script bên thứ ba, kiểm tra tham số và chọn recipe I2C. Với board hỗ trợ, `i2cdetect -y 1` là ví dụ command kích hoạt.
2. Map test_id vào ô tiêu chí và ô kết quả của bản EE Test Plan. Chạy Auto và đối chiếu trình tự trong log: scope ready trước board command, acquisition complete trước khi đọc các kênh. Replay cùng input của Manual để so số đo, verdict và vị trí sự kiện.
3. Mở bản kết quả EE trong Excel, kiểm tra ô đích, kiểu dữ liệu, công thức, hình và định dạng ngoài vùng mapping. So hash file gốc trước/sau và so các phần OOXML ngoài phạm vi ghi. Khóa file đích khi xuất, sau đó đóng file và thử xuất lại từ cùng run.
4. Thử sai địa chỉ, trigger timeout, ngắt Ethernet, TCP response bị tách đoạn và Stop sau một bài đã xong. Kiểm tra log chỉ đúng bước lỗi, giữ kết quả đã có và capture mới chỉ thuộc run mới. Đổi scope từ sáu xuống bốn kênh với mapping cũ dùng CH5; GUI yêu cầu gán lại trước khi arm. Fixture thiết bị kiểm tra thêm trường hợp 8 kênh, trên 8 kênh và kênh đang tắt.

## Nghiệm thu phạm vi phát hành

Khi đo nhiều lượt trên cùng một board, chọn cùng thư mục output dành cho
board đó. Giữ nguyên mỗi thư mục run khi chia sẻ kết quả để Excel mở được
waveform và ảnh qua liên kết tương đối. Nếu cần bản metadata dạng JSON,
bật tùy chọn xuất manifest cho lượt đo.

Reviewer chạy ít nhất một lượt Manual và một lượt Auto trên **mỗi** model MSO64B/MSO66B. Với mỗi interface và tổ hợp công bố, ghi device, mode/tốc độ, phương pháp, giới hạn, run/capture, số đo tay, số đo tool, dung sai và ảnh. Với mỗi mode decode, so nhãn, giá trị và hai đầu khoảng với capture đã biết nội dung. Thử đề xuất OpenAI chưa xác nhận, ngắt API rồi chạy lại profile đã xác nhận. Ghi rõ ca chỉ chạy bằng fixture và ca đã chạy trên phần cứng. Dùng ma trận SC trong [kế hoạch](plan.md) để review.
