# Hợp đồng tích hợp dự kiến

Điểm bàn giao giữa demo waveform, extractor netlist và GUI/Excel cùng ví dụ replay được ghi trong [kiến trúc tích hợp](../architecture.md).

## Profile và danh mục đo

JSON phiên bản 1 dùng cùng cấu trúc sau khi nhập từ form, Excel hoặc AI. Ví dụ dưới đây là fixture nghiệm thu phần mềm; số 100 ns là dữ liệu thử. Dòng 14 sheet I2C của catalog là Data Setup Time.

```json
{
  "schema_version": 1, "profile_id": "demo-i2c", "revision": 1,
  "board": "fixture", "device": "U1", "interface": "I2C", "frequency_hz": 400000,
  "tests": [{
    "test_id": "setup-data", "catalog": {"sheet": "I2C", "row": 14},
    "signals": ["SCL", "SDA"], "method": "i2c.data_setup", "unit": "ns",
    "limits": [{"op": ">=", "value": 100}], "source": "synthetic fixture"
  }]
}
```

Khi chạy thật, đính kèm điều kiện vận hành, threshold đã xác nhận theo phương pháp và nguồn + revision. Kiểm tra ID, đơn vị, min/max, tín hiệu và mapping. Mục đã chọn mà thiếu giới hạn có thể ghi số đo và INCONCLUSIVE; thiếu cấu hình thiết yếu để arm phải báo trước khi chạy.

- Với data setup/hold có stimulus đã biết, `stimulus_bits` liệt kê các transition SDA mong đợi, ví dụ `[{"clock": 2, "value": 0}]`. `clock` đếm cạnh SCL lên từ 1 sau START đầu tiên trên cặp đang đo. `value` là mức SDA mới. Chỉ khai báo những bit có transition trong bài. Cách này giữ được setup/hold âm nếu cạnh tới muộn hoặc rời sớm.
- Bài `high_voltage` hoặc `low_voltage` có giới hạn cần `window_s` theo gốc thời gian của capture. `statistic` nhận `min`, `max`, `mean` hoặc `median`. Bài `overshoot`/`undershoot` có thể dùng mẫu gốc trong `window_s` và chọn `amplitude_mode` là `absolute` hoặc `relative`. Với `relative`, có thể khai báo `reference_v`.
- Bài `high_excursion_depth` và `high_excursion_duration` cần `window_s` và `threshold_v`. `clip_low_v`/`clip_high_v` dùng cho ngưỡng bão hòa đã biết của nguồn capture. Giá trị từ waveform bị clipping được ghi dưới dạng cận khi có đủ dữ liệu cho bài đo đỉnh.

## Recipe, console và netlist

Ví dụ recipe Auto tích hợp thư viện command board:

```json
{
  "schema_version": 1, "id": "i2c-scan", "interface": "I2C",
  "parameters": {"bus": 1},
  "steps": [{"action": "board_command", "command": "i2cdetect -y {bus}",
             "completion": "board_prompt", "timeout_s": 10}]
}
```

Coordinator sở hữu trình tự configure/arm/capture/analyze, bao quanh bước kích hoạt. Profile board định nghĩa dấu kết thúc dòng và prompt hoặc điều kiện phản hồi đã chốt. Nếu cần nhiều capture, recipe ghép các nhóm bài và lệnh với từng capture. Preview tham số, lỗi bước và số thứ tự; import format bên thứ ba qua adapter theo file mẫu. Không suy ra ACK/data pattern từ việc lệnh đã kết thúc.

Netlist adapter nhận tập file export theo phiên bản đã kiểm chứng, trả device, pin, net và cảnh báo kèm vị trí nguồn. Kỹ sư chọn refdes, xem diagram kết nối và xác nhận signal/net/channel trước khi arm.

## Capture, GUI và truy cập từ CLI/API

GUI và CLI gọi cùng dịch vụ Python. Giao diện dự kiến gồm discover_scope(resource), prepare(profile, mapping), start(mode, recipe), send_board(command), stop(run_id), read_results(run_id), export(run_id, target). Với mỗi thao tác trả trạng thái, id và lỗi có ngữ cảnh. Chỉ một chủ sở hữu session điều khiển scope/board. Trong Manual, send_board chỉ hoạt động trên console board và GUI báo Armed trước khi gửi lệnh kích hoạt. Đầu ra CLI cho agent là JSON có run_id và đường dẫn evidence; API ở đây là giao diện Python cục bộ.

Capture adapter trả kênh, trục thời gian, mẫu, đơn vị và capture_id. Decoder nhận cùng mapping, ngưỡng logic và waveform; trả label + value + time range của từng trường. GUI liên kết các range với waveform và sự kiện tệ nhất, kể cả khi xem lại. Mất kênh, trigger timeout, incomplete frame và unsupported mode có lý do riêng.

Với cả 12 interface, bài timing chuyển giá trị và các mốc của từng sự kiện
cùng cấu hình scope theo capture sang bước ước tính độ không đảm bảo. Kết quả
chứa phương pháp, giá trị ước tính hoặc lý do thiếu, margin gốc, khoảng cảnh
báo cùng đơn vị với bài và sự kiện có margin sau điều chỉnh nhỏ nhất. GUI,
Excel và replay dùng chung kết quả này. [Quy tắc margin timing](../measurement-algorithms.md#ước-tính-độ-không-đảm-bảo-timing)

## Báo cáo và bảo toàn tài liệu

Report mới xuất XLSX có một dòng cho mỗi test_id: device, interface, parameter, measured value, unit, limits, verdict, trạng thái, reason, run/capture và đường dẫn ảnh. Ảnh do GUI hoặc scope tạo phải cùng capture. Mỗi thư mục run thuộc thư mục output của board, gồm Excel, `waveforms/` và `images/`. Excel giữ snapshot profile/recipe/mapping, preamble và transcript khi có, cùng các liên kết tương đối tới bằng chứng để chuyển cả thư mục sang máy review. Có thể bật xuất thêm `manifest.json` cho từng run.

EE Test Plan dùng mapping đã xác nhận từ test_id tới sheet, ô tiêu chí và ô/vùng output. Kiểm tra khóa/phiên bản nguồn, đích có thể ghi, mapping trùng và vùng ghi chồng tiêu chí. Tạo bản kết quả riêng; sau khi ghi kiểm tra bằng cách mở lại. Sai format hoặc không bảo toàn được template thì giải thích cho kỹ sư và cho xuất report chuẩn. Ghi trạng thái lỗi để có thể retry cùng run.

## AI

Dịch vụ nhận phần tài liệu do kỹ sư chọn, trả proposal về tiêu chí/mapping/setup/recipe với nguồn tới trang hoặc ô. GUI cho sửa/xác nhận. Gọi đo và gửi command sử dụng đầu vào đã duyệt, không lấy output AI làm lệnh thực thi trực tiếp. Timeout, refusal hoặc thiếu nguồn được trình bày tại bước tạo proposal; các profile đã xác nhận tiếp tục dùng offline.
