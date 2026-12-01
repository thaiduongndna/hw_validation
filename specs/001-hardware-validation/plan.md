# Kế hoạch triển khai Hardware Validation Tool

**Feature** `001-hardware-validation` · **Ngày lập** 2026-11-13 · **Trạng thái** Chờ nhóm review thiết kế

## Tóm tắt

Mốc demo là **I2C từ scope đến Excel**. Kỹ sư gắn CH1 vào SCL và CH2 vào SDA, nhập địa chỉ MSO64B hoặc MSO66B, chọn profile của device và xác nhận mapping. Tool tự cấu hình, chờ trigger và thu cả hai kênh. Kỹ sư gõ command trên console board để tạo giao dịch. Bảng kết quả hiển thị một giá trị tệ nhất cho mỗi tham số; chọn hàng để thấy hai mốc đo trên waveform và trường I2C tương ứng. Excel và ảnh phải đủ để reviewer đối chiếu lại sau khi ngắt scope.

Theo [đặc tả](spec.md), đích phát hành gồm Auto, Manual và cả 12 interface. Mỗi interface có danh mục khả năng và trường hợp nghiệm thu riêng. Nhóm chốt bài đo dần theo device, mode và tốc độ áp dụng trên board; mỗi lượt chạy dùng một phiên bản danh mục cố định. Thứ tự dưới đây ưu tiên kiểm chứng cách đo trước khi nhân rộng.

## Bối cảnh kỹ thuật

| Thành phần | Lựa chọn và cách kiểm chứng |
|---|---|
| Nền tảng | Một ứng dụng Python 3.12 x64 trên Windows, GUI tiếng Anh với PySide6, pyqtgraph và NumPy. GUI, CLI và API Python cục bộ gọi chung dịch vụ điều phối. |
| Thiết bị | Một scope qua Ethernet/PyVISA và một board qua UART (pySerial) hoặc TCP console riêng. Mỗi thiết bị có một worker sở hữu kết nối. GUI tiếp tục nhận Stop và hiển thị tiến độ trong lúc chờ I/O. |
| Acquire | Từ profile chọn timebase, sample rate, record length, vertical scale, probe và trigger. Kiểm tra readback của scope, đủ độ phân giải cho phép đo. Arm single → xác nhận sẵn sàng → kích hoạt board → chờ acquisition mới hoàn tất → đóng băng và đọc block nhị phân, preamble từng kênh. Giữ cấu hình, ID và đơn vị nếu đọc native measurement. |
| Phân tích | Tách nhận biết logic, giải mã trường protocol, xác định mốc timing/điện áp và so với giới hạn của device. Phân tích mảng gốc, chỉ giảm số điểm khi vẽ. Đo record nhiều kênh trên Windows lab để chọn kích thước block và kiểm tra GUI với record dài nhất dự kiến. |
| Specification | JSON, form theo bài (gồm VIH/VIL khi áp dụng), EE Test Plan và đề xuất AI chuẩn hóa về một profile. Lưu nguồn, revision, đơn vị, ngưỡng, toán tử và điều kiện đã xác nhận. |
| Lưu và báo cáo | Kỹ sư chọn thư mục output của board. Mỗi run có thư mục con chứa waveform, ảnh và Excel có snapshot cùng liên kết bằng chứng. Manifest JSON là tùy chọn, mặc định tắt. Dùng openpyxl cho report mới. Với EE Test Plan XLSX, tạo bản kết quả và chỉ ghi vùng đã mapping, kiểm tra các thành phần khác của workbook. |
| Kiểm thử | pytest cho fixture số, replay capture thật và adapter giả lập. Trên thiết bị, chạy Manual và Auto với cả MSO64B lẫn MSO66B; xác nhận trên đúng firmware, board, probe và điều kiện ghi trong biên bản. |

## Cấu trúc dự án dự kiến

```text
src/hw_validation/
  contracts/      # kiểu dữ liệu chung cho netlist, mapping, capture và kết quả
  workflow/       # điều phối lượt chạy, API dùng chung cho GUI và CLI
  instruments/    # scope VISA, board UART/TCP, nhận diện và hủy I/O
  profiles/       # tiêu chí, danh mục bài, recipe, adapter Cadence và OpenAI
  analysis/       # chuyển đổi waveform, decoder, phép đo theo interface, verdict
  reports/        # bộ bằng chứng, report Excel mới và bản kết quả EE Test Plan
  gui/            # cấu hình, terminal board, diagram, bảng kết quả và waveform
  __main__.py     # khởi động GUI hoặc chạy subcommand
tests/
  fixtures/       # capture/profile mẫu, workbook, netlist, transcript
  integration/    # replay, thiết bị mô phỏng và luồng xuất
  lab/            # trường hợp cần thiết bị thật và hướng dẫn đo tay
```

Đây là thiết kế cho bước triển khai. [Quyết định kỹ thuật](research.md) ghi lựa chọn và phương án đã cân nhắc. [Mô hình dữ liệu](data-model.md) định nghĩa vòng đời run và quy tắc chọn sự kiện. [Hợp đồng tích hợp](contracts/interfaces.md) thống nhất đầu vào/đầu ra để Người 1 và Người 2 tích hợp module, Người 3 kiểm tra bằng fixture. [Hướng dẫn nghiệm thu](quickstart.md) ghi cách tái hiện các mốc.

## Phân công và thứ tự bàn giao

**Người 1** phụ trách scope/board, phân tích waveform, điều phối tích hợp, GUI, diagram, tiêu chí đầu vào, bằng chứng, Excel và AI. **Người 2** phụ trách extract netlist và ánh xạ device/pin/net. Nhóm có tổng cộng **3 người**; **Người 3** phụ trách review, chốt đầu ra cùng EE và đối chiếu phép đo tay. Nếu Người 3 trực tiếp sửa code, một thành viên khác review phần đó. Người 1 xếp lần lượt công việc backend và GUI/Excel theo phụ thuộc trong [tasks](tasks.md). Điểm bàn giao được mô tả trong [kiến trúc tích hợp](architecture.md).

| Mốc và phụ thuộc | Người 1 · Scope, analysis và ứng dụng | Người 2 · Netlist/mapping | Người 3 · Review và nghiệm thu |
|---|---|---|---|
| M0 · Chốt dữ liệu bàn giao | Xuất capture I2C dạng `.dat` và ảnh waveform từng phép đo để đối chiếu thủ công. Cùng EE xác nhận mốc đo, giới hạn và dung sai. Chốt mapping, hợp đồng kết quả và fixture report với hai dev. | Bàn giao graph mong đợi từ một export Cadence. | Từ một dòng kết quả, truy được device, pin/net, probe và sự kiện dự kiến. Đối chiếu số đo replay với ảnh phép đo trên cùng capture. |
| M1 · Ghép demo I2C hiện có, sau M0 | Bọc phần scope và analyzer của demo. Nối console board UART/TCP cho Manual, cho gửi command sau Armed. Ghép waveform/Decode, bảng zoom, report và ảnh với dịch vụ điều phối; dùng mapping nhập tay. | Đối chiếu pin/net của device mẫu; cung cấp graph cho diagram ở M2. | Chạy từ kích hoạt board tới Excel; so đo tay cùng sự kiện và replay fixture đúng/sai/thiếu dữ liệu. **Hoàn thành M1** theo [xác nhận phép đo thực tế ngày 2026-11-28](../../tests/lab/i2c-acceptance.md). |
| M2 · Auto và tài liệu dự án | Nối Auto vào console, trình tự Armed và analyzer dùng chung với Manual. Nối diagram, preview/import recipe, điều phối timeout/Stop; nhập tiêu chí và ghi bản EE Test Plan đã mapping. | Hoàn thiện adapter Cadence, cảnh báo mapping chưa rõ và đề xuất recipe theo interface/device. | Đối chiếu netlist và workbook mẫu; replay cùng capture qua hai mode, thử mất kết nối và retry export. |
| M3 · Mở rộng interface, sau khi ghép ổn định | Cùng EE chốt danh mục I2C, rồi GPIO/UART/SPI/QSPI, I3C/JTAG/MDIO, RGMII/NCSI, LTPI/VGA. Xác minh scope setup, analyzer và decode từng tổ hợp. Tích hợp timing uncertainty, hiển thị margin và cảnh báo vào từng interface. Kiểm tra form, zoom, ảnh và Excel. | Xác minh pin/net, nhóm bus, các tín hiệu bắt buộc và mapping ứng viên theo từng interface. | Mỗi interface có ít nhất một lượt xuyên suốt. Mỗi bài/mode công bố có bằng chứng đúng điều kiện, gồm các ca timing theo SC-011. |
| M4 · AI, sau hợp đồng profile/recipe ở M0 | Kiểm tra cấu hình và phương pháp đo được đề xuất trên adapter. Nhập đề xuất về spec, mapping, setup và command qua OpenAI API; chỉ chạy cấu hình đã xác nhận. | Đối chiếu mapping AI với pin/net nguồn. | Đề xuất chưa duyệt không đi vào run; tắt AI vẫn chạy được profile đã duyệt. |
| M5 · Nghiệm thu phát hành, sau M2–M4 | Kiểm tra Auto/Manual × MSO64B/MSO66B và đối chiếu các phép đo với số đo tay cùng EE. Kiểm tra UI tiếng Anh, Excel và mở lại bộ bằng chứng trên máy reviewer. | Kiểm tra tính đầy đủ của mapping trên các mẫu netlist đã chốt. | Reviewer ghi kết quả SC-001 đến SC-011, phân biệt fixture và thiết bị thật, xác nhận tổ hợp phát hành. |

Mẫu lab cần thu theo từng mốc gồm một giao dịch I2C biết trước, datasheet của device, EE Test Plan thật nếu dự án dùng, netlist export, transcript console và một script import đại diện. Thông số kết thúc dòng/prompt/timeout của TCP console được chốt theo transcript board. Người 2 có thể phát triển netlist bằng fixture trong lúc Người 1 thu capture và tích hợp ứng dụng. Người 3 chuẩn bị tiêu chí nghiệm thu và review đầu ra đã bàn giao.

## Danh mục LSIO và phạm vi từng lượt chạy

`LSIO Spec.xlsx` trong thư mục gốc hiện có 11 sheet và 120 dòng tham số. SPI và QSPI chung sheet; NCSI dùng sheet NCSI_RMII. Với VGA, giữ cả cột Function để phân biệt bài. Khi triển khai một interface, Người 1 cùng EE đánh dấu từng dòng áp dụng cho board, chỉ tham khảo, dùng trong tính toán, hoặc cần phương pháp đo bổ sung. Lưu phiên bản nguồn và vị trí dòng. Ví dụ, I2C dòng 14 là Data Setup Time; ngưỡng xác định cạnh, đơn vị và giới hạn cụ thể lấy từ profile device đã xác nhận. Danh mục không tự sinh thêm bài khi đọc datasheet mới.

## Kiểm tra constitution trước và sau thiết kế

Đã đối chiếu với [constitution 2.0.0](../../.specify/memory/constitution.md). Sáu nguyên tắc đều có biện pháp trong thiết kế; cột cuối là bằng chứng cần thu khi triển khai.

| Nguyên tắc | Kiểm tra đầu vào | Sau thiết kế và bằng chứng cần thu |
|---|---|---|
| I. Tính đúng đắn | Xác định device, điều kiện, bài và nguồn giới hạn. | Analyzer so giá trị gốc, cả hai biên nếu có; kiểm thử đúng biên, vượt biên và dữ liệu thiếu. |
| II. Truy xuất | Mỗi kết quả cần liên kết được với acquisition và tiêu chí. | Mở thư mục run trên máy reviewer, tái lập bằng snapshot và waveform kể cả khi file spec nguồn đã đổi. |
| III. Nhất quán | Hai mode có cùng dữ liệu phân tích. | Replay cùng input qua hai mode, so kết quả, event, mốc và đơn vị. |
| IV. AI | Kỹ sư duyệt trước khi dùng. | Proposal và profile có trạng thái riêng; thử đề xuất chưa duyệt và mất API. |
| V. Review | Một thành viên khác tác giả kiểm tra trước tích hợp. | Mỗi thay đổi logic có fixture đúng/sai/thiếu dữ liệu và ghi phạm vi đã đối chiếu bằng scope. |
| VI. Sản phẩm | Windows, Python, GUI tiếng Anh. | Chạy trên Windows lab; reviewer kiểm tra nhãn, tiến độ, lỗi và hướng dẫn thao tác bằng tiếng Anh. |

## Đối chiếu phạm vi với đặc tả

| Nhóm yêu cầu | Mốc | Tiêu chí kiểm chứng |
|---|---|---|
| FR-001–FR-003, FR-013–FR-019 · Danh mục, tiêu chí, verdict | M0, M1, M3, M4 | SC-002, SC-003, SC-004, SC-006 |
| FR-004–FR-008, FR-028 · Thiết bị, Manual, khôi phục | M1, M2, M5 | SC-001, SC-009 |
| FR-009–FR-012 · Netlist, script và Auto | M2 | SC-001, SC-003, SC-007, SC-009 |
| FR-020–FR-025 · Bằng chứng, GUI và Excel | M1, M2, M5 | SC-005, SC-006, SC-007 |
| FR-026–FR-027 · AI | M4 | SC-008 |
| FR-029–FR-030 · Hàng Decode | M1, M3 | SC-005, SC-010 |
| FR-031–FR-033 · Timing uncertainty và cảnh báo gần ngưỡng cho cả 12 interface | M3, M5 | SC-004, SC-006, SC-011 |

## Nhận diện kênh scope

Khi mở kết nối, đọc khả năng đầu vào của thiết bị qua PyVISA. Nếu thiết bị chỉ
cung cấp thông tin model, tra số đầu vào theo mã model đã xác minh. Dùng danh sách
kênh vật lý này cho GUI và mapping ở cả hai mode, giới hạn đến CH8. Khi đổi scope,
kiểm tra lại mapping theo danh sách vừa đọc.

Kiểm thử các trường hợp 4, 6, 8 và trên 8 đầu vào (giới hạn hiển thị là 8), kênh
đang tắt, đổi từ 6 sang 4 kênh và lỗi đọc thông tin thiết bị. Đối chiếu danh sách
trên GUI với các đầu vào vật lý trên scope mục tiêu khi nghiệm thu thiết bị thật.

## Giải mã giao thức trên waveform

1. Khi triển khai mỗi interface, nhóm chốt mode, trường cần hiển thị, tín hiệu bắt buộc
   và tham số giải mã. Dùng I2C làm ví dụ nghiệm thu đầu tiên với SCL và SDA cùng capture.
2. Decoder đọc waveform đã thu và trả về sự kiện hoặc trường dữ liệu cùng giá trị,
   trạng thái và khoảng thời gian trong capture. GUI vẽ các trường này trên hàng Decode
   dùng chung trục thời gian với các kênh analog. Khi chọn một nhãn, định vị vùng tương ứng.
3. Nghiệm thu với giao dịch biết trước. Trên capture I2C, đối chiếu địa chỉ, chiều
   đọc/ghi, byte và ACK/NACK với các cạnh SCL/SDA. Kiểm tra thêm repeated START,
   byte bị cắt, thiếu kênh, pan/zoom và chọn kết quả timing khi hàng Decode đang bật.

## Chốt và nghiệm thu từng bài đo

| Bước | Công việc của nhóm | Đầu ra |
|---|---|---|
| 1. Chọn tham số | Trong quá trình phát triển từng interface, xác định các tham số timing và điện áp áp dụng cho board, device và chế độ đang dùng. | Danh mục bài đo cho tổ hợp đó. |
| 2. Thống nhất với EE Test Plan | Đối chiếu từng dòng EE Test Plan với bài trong tool. Hai bên dùng cùng thông số, định nghĩa phép đo, đơn vị, giới hạn và điều kiện áp dụng. | Mapping cho từng bài, được chốt trước khi chạy trên board. |
| 3. Đo tay trên scope | Đóng băng capture và chạy phân tích bằng tool. Kỹ sư đo tay trên chính scope ở cùng capture, kênh, sự kiện và ngưỡng đo. Nếu kiểm tra giá trị tệ nhất, đối chiếu cả sự kiện mà tool chọn. | Giá trị tool, giá trị đo tay và bằng chứng xác định vị trí đo. |
| 4. Review sai lệch | So sánh hai số đo sau khi quy đổi đơn vị. Dùng dung sai nghiệm thu nhóm thống nhất cho bài đó. Đối chiếu cả kết luận theo giới hạn của device. Nếu sai lệch vượt dung sai, kiểm tra nguyên nhân và đo lại. | Kết quả nghiệm thu phép đo của tool, liên kết đến bài và capture đã kiểm tra. |

Danh mục được bổ sung theo tiến độ của từng interface. Mỗi lượt chạy dùng danh mục
đã chốt cho lượt đó. Hồ sơ ghi giới hạn từ specification để đánh giá **board**
và dung sai so với phép đo tay để nghiệm thu **tool**.

Với mỗi interface, hồ sơ timing ghi phương pháp và giá trị ước tính độ không
đảm bảo, margin và cảnh báo gần ngưỡng. I2C là interface đầu tiên có phần này
trong bản review. Đã chạy 32 kiểm thử offline của bản đó, gồm đọc cấu hình
scope mô phỏng, Manual, replay và xuất Excel. Bộ chọn chế độ và hộp thoại nhập
tay đã được kiểm tra trên Windows ở tab I2C. M3 đưa tính năng vào các interface
còn lại. M5 nghiệm thu Auto trên MSO64B/MSO66B thật và đối chiếu kết quả theo
SC-011. [T031, T032 và T050](tasks.md) · [SC-011](spec.md#measurable-outcomes)
