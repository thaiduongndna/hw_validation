# Kiến trúc tích hợp Hardware Validation Tool

**Quyết định thiết kế.** Ba nhóm chức năng chạy trong cùng ứng dụng Python trên Windows. Dev 1 bọc demo I2C đang chạy bằng adapter thu và phân tích waveform. Dev 2 xuất kết quả extract netlist dưới dạng đồ thị device–pin–net. Dev 1 nối hai phần qua dịch vụ điều phối lượt đo (`RunService`), hiển thị trên GUI và xuất Excel. GUI, CLI và API Python đều gọi cùng dịch vụ. Các tên hàm dưới đây là hợp đồng đề xuất để ghép code hiện có.

```mermaid
flowchart LR
  Cad[Cadence export] --> Extract[Dev 2 · Netlist extractor]
  Extract -->|BoardGraph| Run[Dev 1 · RunService]
  UI[GUI / CLI / Python API] -->|Device, profile, mapping đã xác nhận| Run
  Run -->|Configure, arm, activate, acquire| HW[Dev 1 · Scope và console board]
  HW -->|Capture| Run
  Run -->|Capture, mapping, profile| Ana[Dev 1 · Decoder và analyzer]
  Ana -->|AnalysisResult| Run
  Run -->|Snapshot từng lượt đo| Store[Thư mục run]
  Store --> View[Dev 1 · Waveform, Decode, bảng và ảnh]
  Store --> Excel[Dev 1 · Excel report / EE Test Plan]
  Run -->|Trạng thái, run_id| UI
```

Nhóm có tổng cộng 3 người theo [plan](plan.md). Người 1 phụ trách scope, analysis và ứng dụng; Người 2 phụ trách netlist; Người 3 phụ trách review và nghiệm thu. Người thực hiện và người kiểm tra được ghi trong bằng chứng nghiệm thu.

## Ai cung cấp gì cho ai?

| Điểm bàn giao | Bên cung cấp → bên dùng | Dữ liệu và điều kiện chấp nhận |
|---|---|---|
| `extract(files) → BoardGraph` | Dev 2 → Dev 1 | Board, revision nguồn, danh sách device theo refdes, net theo ID và các đầu pin `(refdes, pin)`. Giữ một net có nhiều đầu, cảnh báo kèm vị trí nguồn khi thiếu dữ liệu. Diagram lấy cạnh từ đầu pin, nên hai device cùng part number vẫn phân biệt được. |
| `discover_scope(resource) → ScopeInfo` và `prepare(profile, mapping)` | Dev 1 nối ScopeInfo với GUI và gửi mapping kỹ sư đã xác nhận vào RunService | Trong Auto, chọn refdes/pin/net từ đồ thị rồi gán vai trò tín hiệu và kênh probe. Trong Manual, nhập trực tiếp device và vai trò → kênh, net/pin có thể bỏ trống. Soát tín hiệu bắt buộc, kênh thực có và đúng scope. Mapping gắn với phiên kết nối đã xác nhận. |
| `acquire(armed_acquisition) → Capture` | Capture adapter → RunService và analyzer (Dev 1) | Một run ID và capture ID, cấu hình scope thực tế, trục thời gian và waveform cho từng kênh. Đầu vào analyzer là mẫu đã đổi sang volt, với `t_s = t0_s + i * dt_s` cho mẫu i của từng kênh. Giữ mẫu gốc và preamble để truy xuất. Chỉ so theo thời gian chung trên cùng acquisition. |
| `analyze(capture, mapping, profile) → AnalysisResult` | Analyzer → GUI/Excel (Dev 1) | Kết quả gắn run, capture, profile/revision và test ID. Mỗi hàng có trạng thái, một giá trị đại diện, đơn vị, toán tử/giới hạn đã dùng, verdict và lý do khi chưa đủ căn cứ. Khi có phép đo, trả sự kiện quyết định và mốc thời gian/kênh/ngưỡng. Decoder trả các trường cùng khoảng thời gian, giá trị và cờ complete. |
| `read_results(run_id)` và `export(run_id, target)` | Dev 1 → GUI, CLI, Excel và reviewer | Các đầu ra đọc cùng kết quả đã lưu. GUI vẽ mốc từ analyzer và chỉ làm tròn khi hiển thị. Writer lấy trị số cùng đơn vị và verdict đó để ghi Excel. Ảnh mang đúng capture ID/test ID. Export lại đọc thư mục run cũ. |

**Chiều phụ thuộc trong code.** Đặt các kiểu dữ liệu trao đổi vào `hw_validation/contracts/` (Python dataclass và kiểu chuẩn). Mỗi module có thể import các kiểu này. Chỉ điểm khởi động ứng dụng gắn adapter cụ thể vào `RunService`; workflow gọi các hàm theo hợp đồng. Module analysis nhận dữ liệu thuần nên chạy được cả với demo live và với capture đã lưu. GUI và Excel không cần PyVISA hoặc kiến thức về định dạng Cadence. Mảng capture được dùng ở chế độ chỉ đọc trong tiến trình. Với capture demo T001, adapter đọc trực tiếp dữ liệu trong các file `.dat`. Thư mục run chứa waveform, ảnh và báo cáo có liên kết bằng chứng cùng cấu hình đã dùng. Manifest JSON là tệp xuất tùy chọn của từng run. JSON có mẫu nội tuyến bên dưới chỉ để dễ kiểm tra fixture nhỏ.

## Thứ tự vận hành và lỗi tại ranh giới

1. Dev 1 lấy device/profile, nhận mapping đã xác nhận rồi tạo snapshot riêng cho lượt đo. Thiếu kênh, trùng kênh giữa SCL/SDA, nhiều net ứng viên hoặc mapping hết hiệu lực được báo trước khi arm. Nếu scope đổi từ sáu xuống bốn kênh, giao diện chỉ rõ tín hiệu từng gán CH5 cần chọn lại.
2. RunService giữ quyền sử dụng thiết bị cho một lượt chạy và điều phối I/O ở worker ngoài luồng GUI. Dev 1 phát trạng thái Armed sau khi scope xác nhận sẵn sàng. Ở Manual, kỹ sư gửi command board qua console; ở Auto, RunService yêu cầu console gửi bước recipe. Cả hai dùng cùng bước chờ acquisition mới, đóng băng và lấy dữ liệu.
3. Khi capture đủ, lưu waveform và profile/mapping rồi gọi analyzer. Mốc cạnh dùng giây tương đối với cùng gốc capture, kể cả khi nội suy giữa hai sample. `event_id` trong hàng kết quả định danh lần đo quyết định; `decode_event_id` tùy chọn trỏ đến trường protocol chứa nó. Một trường protocol bị cắt có thể chứa hai cạnh đủ cho phép đo timing. Kết luận tuân theo [mô hình dữ liệu](data-model.md).
4. Mỗi thông báo worker mang run ID và capture ID khi đã arm. Khi Stop/timeout/mất kết nối, ngừng các bước tiếp theo, ghi bước lỗi và giữ kết quả đã xong. Bỏ thông báo trễ của lượt cũ. Nếu Excel bị khóa, cho xuất lại cùng run mà không arm lần nữa.

## Ghép ba phần bằng một giao dịch I2C

[Fixture bàn giao v1](contracts/i2c-handoff.json) chứa một netlist đã chuẩn hóa, mapping đã xác nhận, profile, hai waveform và kết quả mong đợi. Đây là dữ liệu tổng hợp cho kiểm thử hợp đồng. Capture dài 560 ns, chứa START và hai bit đầu của byte địa chỉ. Với nội suy tuyến tính tại 1,5 V, hai khoảng setup lần lượt là 120 ns và 80 ns. Theo giới hạn thử ≥100 ns, GUI và Excel cùng phải hiển thị **80 ns, FAIL**. Khi chọn hàng, GUI đặt hai mốc tại 410 ns trên CH2 và 490 ns trên CH1. Trường địa chỉ hiển thị chưa hoàn chỉnh.

| Người tự kiểm | Thao tác | Tín hiệu hai khối ghép đúng |
|---|---|---|
| Dev 2 | So đồ thị từ một export Cadence với graph được EE đối chiếu. Khi làm song song, Dev 1 có thể đọc thẳng phần `board_graph` của fixture. | Chọn U2 thấy pin 3 trên BUS_CLK và pin 4 trên BUS_DATA. Signal và probe do người dùng xác nhận. |
| Dev 1 | Cho adapter demo đọc phần `capture`, chạy analyzer với `mapping` và `profile`. | Trùng giá trị, verdict, kênh và thời điểm trong `expected_analysis` trong độ chính xác số của fixture. |
| Dev 1 | Dùng `expected_analysis` dựng GUI và report, sau đó thay bằng kết quả do Dev 1 trả. | Chọn hàng zoom đúng hai cạnh. Replay không cần scope. Mở Excel thấy cùng số, đơn vị, giới hạn và verdict. |
| Người 3 | Chạy lại theo chuỗi extractor → chọn device/probe → capture thật từ demo → analyzer → GUI/Excel. Đổi kênh probe rồi lặp lại, thử tắt/mất một kênh. | Lần đổi mapping vẫn tìm đúng cạnh vật lý; thiếu kênh được phát hiện đúng bước. Đo tay cùng capture, dùng dung sai EE chốt cho bài thật. |

**Bước ghép đầu tiên.** Người 1 bàn giao các file `.dat` có tên thể hiện SCL/SDA và ảnh từng phép đo trong một thư mục cho cùng acquisition. Người 1 nối dữ liệu demo vào `Capture`/`AnalysisResult`. Reviewer dùng ảnh để đối chiếu thủ công với kết quả replay. Người 2 bàn giao một export đại diện cùng graph mong đợi. Người 1 có thể chạy ngay với fixture, lần lượt thay đầu vào bằng graph thực và kết quả demo; Manual có thể tích hợp trước khi extractor hoàn tất. Reviewer dùng [quickstart](quickstart.md) để phân biệt kiểm tra hợp đồng với nghiệm thu thiết bị.

**Khi đổi hợp đồng.** Duy trì `schema_version` cho các dữ liệu trao đổi lưu trên đĩa. Trong v1 chỉ thêm trường tùy chọn có mặc định; thay ý nghĩa, đơn vị hoặc trường bắt buộc thì tăng phiên bản và có bộ đọc/chuyển đổi cho run cũ được hỗ trợ. Khi phiên bản chưa hỗ trợ, báo rõ ở bước import/replay. Người cung cấp và người dùng cùng đối chiếu fixture trước khi tích hợp thay đổi. Các hợp đồng về recipe, profile, EE Test Plan và AI được ghi trong [interfaces.md](contracts/interfaces.md).
