# Quyết định thiết kế — Hardware Validation Tool

## Scope và dữ liệu đo

Dùng PyVISA trên Windows với backend VISA có TCPIP INSTR, mặc định địa chỉ nhập từ GUI thành `TCPIP0::<host>::inst0::INSTR`; cho phép nhập resource đầy đủ. Xác minh resource, model, firmware và driver tại lab. So với socket SCPI tự viết, VISA xử lý framing khi đọc block nhị phân. Dùng định danh thiết bị, khả năng đã xác minh hoặc bảng model để xác định số đầu vào vật lý. CH đang tắt vẫn là một kênh có thể mapping. MSO64B có 4, MSO66B có 6; GUI hỗ trợ tối đa 8. Tần số giao tiếp là đầu vào để chọn timebase; tốc độ lấy mẫu còn phải đủ phân giải cạnh nhanh nhất và khoảng thời gian nhỏ nhất cần đo. Kiểm tra giá trị scope thực sự áp dụng theo số kênh và độ dài record. [Tektronix 6 Series B](https://www.tek.com/en/products/oscilloscopes/6-series-mso)

Worker thiết bị sở hữu session suốt lượt đo. Arm single, xác minh sẵn sàng trước command board, chờ hoàn tất với timeout và bằng chứng acquisition mới. Khi đã dừng, lấy preamble và block mẫu theo từng DATA:SOURCE trong cùng capture. Kiểm tra số điểm, kiểu số, byte order, tỉ lệ và gốc của hai trục. Đọc các measurement native đã cấu hình khi cần đối chiếu, lưu source/gate/unit; tính từ waveform khi cần sự kiện và vị trí zoom. Đo tay trên scope là chuẩn nghiệm thu. Các lệnh và trạng thái ready/complete phải được thử trên firmware mục tiêu. [Tektronix programmer manual](https://download.tek.com/manual/4-5-6-Series-MSO_Programmer_077189803.pdf) · [PyVISA binary transfers](https://pyvisa.readthedocs.io/en/latest/introduction/rvalues.html)

## Waveform và decoder

Chọn PySide6 + pyqtgraph + NumPy. GUI nhận thông báo từ worker qua Qt signals; chỉ vẽ phần nhìn thấy, có thể giảm số điểm hiển thị. Phân tích dùng mẫu gốc. Qt widgets đáp ứng yêu cầu ứng dụng Windows và điều phối console, đồ thị, bảng trên cùng màn hình. Phương án Tkinter cần tự làm thêm liên kết pan/zoom và chọn trường decode. Chọn decoder phía PC để chạy lại cùng waveform khi mất kết nối và ghép nhãn với bằng chứng theo chỉ số mẫu. Decoder native của scope có thể hữu ích để đối chiếu khi thiết bị có option tương ứng. [Qt threads](https://doc.qt.io/qtforpython-6/PySide6/QtCore/QThread.html) · [pyqtgraph PlotDataItem](https://pyqtgraph.readthedocs.io/en/latest/api_reference/graphicsItems/plotdataitem.html)

## Nguồn tiêu chí và Excel

Workbook LSIO trong thư mục gốc có 11 sheet, 120 dòng tham số. SPI và QSPI dùng chung sheet; NCSI dùng NCSI_RMII; VGA có thêm cột Function. Khóa mapping gồm interface, chức năng nếu có và dòng nguồn trong đúng phiên bản workbook. Bảo toàn tên gốc, kể cả các cách viết khác nhau. Ghi chú “For Reference only” và “For timing spec calculation only” xác định cách sử dụng ban đầu. Kỹ sư chọn bài áp dụng cho board, đối chiếu EE Test Plan và xác nhận giới hạn từ nguồn device. Tên thông số hoặc ký hiệu đứng riêng chưa xác định được đơn vị, giới hạn hay phương pháp.

Dùng openpyxl để đọc và tạo **report mới**. Với **EE Test Plan hiện hữu**, tạo một bản sao OOXML, sửa có chọn lọc các ô kết quả đã mapping trong sheet tương ứng; giữ nguyên các part khác. Phương án lưu lại toàn bộ workbook bằng openpyxl có thể mất các shape Excel chưa hỗ trợ. Bắt đầu với mẫu XLSX đã kiểm chứng; kiểm tra thay đổi file nguồn, công thức, thành phần đồ họa, merged cells và vùng ghi trước khi xuất. Ảnh PNG kèm đường dẫn tương đối tới bộ bằng chứng. [openpyxl tutorial](https://openpyxl.readthedocs.io/en/latest/tutorial.html#loading-from-a-file)

## Console, netlist và AI

Dùng pySerial cho UART và TCP stream cho console riêng. Định nghĩa kết thúc dòng, cách nhận biết command hoàn tất và timeout trong profile board. Một phản hồi TCP có thể bị chia giữa các lần đọc. Script import là chuỗi bước khai báo; xem trước command đã thay tham số và chỉ chạy sau khi xác nhận. Với netlist Cadence Design Entry HDL, chuẩn hóa dữ liệu export thành device/pin/net; xác minh adapter bằng cặp file thật và kết nối do kỹ sư xác nhận. Giả định một format Cadence cụ thể khi chưa thấy mẫu sẽ làm sai mapping. [pySerial API](https://pyserial.readthedocs.io/en/latest/pyserial_api.html)

OpenAI Responses API với Structured Outputs trả proposal có loại, nguồn, vị trí trích dẫn và payload. Dùng cùng bộ kiểm tra đầu vào với GUI; mỗi đề xuất cần xác nhận. So với text tự do, cấu trúc này cho phép kiểm tra đơn vị, trường thiếu và nguồn. Chỉ gửi phần tài liệu kỹ sư chọn; đọc API key từ cấu hình môi trường cục bộ, loại khỏi log và gói bằng chứng. Model là cấu hình triển khai. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

## Các đầu vào cần lấy khi triển khai

Người phụ trách interface và reviewer chọn từng case từ LSIO, lấy datasheet của device,
mẫu EE Test Plan, capture thật và dung sai đo tay khi triển khai case đó. Dev phụ trách
import thu một bộ export Cadence, một script bên thứ ba và transcript UART/TCP để chốt
adapter theo mẫu. Có thể xây dựng và kiểm thử contract bằng fixture trước khi nhận mẫu.
Các quyết định kiến trúc ở trên là đề xuất thiết kế, khả năng chạy trên lab được xác nhận ở từng mốc.
