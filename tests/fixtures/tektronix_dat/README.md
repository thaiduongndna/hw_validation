# Waveform Tektronix `.dat` đa kênh

11 capture tổng hợp để kiểm thử import, decode I²C, phép đo cạnh và hiển thị waveform. Mỗi thư mục là một capture. Import các kênh trong cùng thư mục rồi gán kênh theo bảng bên dưới.

## Định dạng

Các mẫu dùng cấu trúc export Mathcad/MATLAB của dòng Tektronix MSO/DPO5000. Mỗi kênh có một cặp file ASCII với kết thúc dòng CRLF. `CHn.dat` chứa một mẫu điện áp (V) trên mỗi dòng. `CHn_hdr.dat` chứa năm giá trị theo thứ tự `record_length`, `time_per_point_s`, `trigger_position`, `fractional_trigger_position`, `horizontal_offset_s`. Vị trí trigger trong bộ mẫu đếm từ 0. Thời gian mẫu `i` tính bằng `horizontal_offset_s + i * time_per_point_s` cho từng kênh. [Programmer Manual](https://download.tek.com/manual/MSO-DPO5000-DPO7000-DPO70000-DX-SX-DSA70000-and-MSO70000-DX-Programmer-077001025.pdf) · [Tektronix FAQ về header](https://www.tek.com/vn/support/faqs/what-description-data-placed-oscilloscope-mathcad-formatted-file)

Tài liệu của dòng 4/5/6 Series MSO trong đặc tả dự án mô tả export waveform dạng CSV và WFM. Bộ `.dat` này dùng cho đường import offline của Mathcad/MATLAB. [Tektronix 4/5/6 Series MSO Help](https://download.tek.com/manual/4-5-6-MSO_Help_077130319.pdf)

## Ca kiểm thử và kết quả mong đợi

| Capture | Kênh | Đối chiếu |
|---|---|---|
| [01_i2c_ack](01_i2c_ack) | CH1 SCL, CH2 SDA | Clock 400 kHz. START tại 0 ns, địa chỉ 7 bit `0x50` ghi, ACK, data `0xA5`, ACK, STOP tại 47.400 ns. |
| [02_i2c_restart_nack](02_i2c_restart_nack) | CH1 SCL, CH2 SDA | START, `0x50` ghi, ACK, `0x10`, ACK, repeated START tại 47.400 ns, `0x50` đọc, ACK, `0x3C`, NACK từ master, STOP tại 94.800 ns. |
| [03_i2c_partial_80ns](03_i2c_partial_80ns) | CH1 SCL, CH2 SDA | START tại 30 ns. Record kết thúc ở 560 ns khi trường địa chỉ còn dở. Setup 120 và 80 ns, lấy 80 ns **FAIL** với giới hạn `>= 100 ns`. Hai marker ở 410 ns (SDA) và 490 ns (SCL). Khớp [fixture bàn giao](../../../specs/001-hardware-validation/contracts/i2c-handoff.json). |
| [04_i2c_setup_at_limit](04_i2c_setup_at_limit) | CH1 SCL, CH2 SDA | Setup 120 và 100 ns. Giá trị 100 ns ở hai marker 390 và 490 ns cho **PASS** với `>= 100 ns`, **FAIL** với `> 100 ns`. Trường địa chỉ vẫn còn dở. |
| [05_i2c_missing_sda](05_i2c_missing_sda) | CH1 SCL, CH3 AUX | Dùng mapping SDA → CH2. Báo thiếu CH2 và kết luận **INCONCLUSIVE** cho data setup. CH3 là tín hiệu DC 1,8 V để kiểm tra mapping theo tên kênh. |
| [06_electrical_edges](06_electrical_edges) | CH1–CH6 | Kiểm tra cạnh qua ngưỡng, ringing, glitch, clipping, tín hiệu DC và mức HIGH thấp. Giá trị từng kênh ở bảng dưới. |
| [07_mixed_timebase](07_mixed_timebase) | CH1, CH4 | CH1 có 20 mẫu, `dt` 10 ns, `t0` −42,5 ns. CH4 có 40 mẫu, `dt` 5 ns, `t0` −37,5 ns. Cạnh lên tại 1,5 V lần lượt ở 12,5 và 25 ns. Độ trễ CH4 − CH1 là 12,5 ns. |
| [08_eight_channels](08_eight_channels) | CH1–CH8 | 32.768 mẫu mỗi kênh, `dt` 2 ns, `t0` −4.096 ns. CH1–CH7 có chu kỳ khác nhau. CH8 có đúng một mẫu 3 V ở index 16.387, tương ứng 28.678 ns. Tại ngưỡng 1,5 V, xung rộng 2 ns. Sau khi pan/zoom, phép đo vẫn dùng mẫu gốc. |
| [09_truncated_data](09_truncated_data) | CH1, CH2 | Header CH2 ghi 29 mẫu nhưng file chỉ có 25. Báo số mẫu không khớp trên CH2. |
| [10_nonfinite_sample](10_nonfinite_sample) | CH1, CH2 | CH2 đủ 29 mẫu nhưng có `nan` ở index 20. Báo mẫu không hữu hạn trên CH2. |
| [11_missing_header](11_missing_header) | CH1, CH2 | `CH2.dat` có 29 mẫu nhưng thiếu `CH2_hdr.dat`. Báo thiếu header CH2 nên không xác định được trục thời gian cho phép đo liên kênh. |

Ngưỡng timing cho các ca I²C là 1,5 V trên cả SCL và SDA. Hai ca setup dùng giới hạn thử từ fixture, tính bằng nội suy tuyến tính.

### Các kênh trong `06_electrical_edges`

| Kênh | Kết quả mong đợi |
|---|---|
| CH1 | Với ngưỡng 1,5 V, một cạnh lên trong [12, 13] ns và một cạnh xuống trong [32, 33] ns, theo quy tắc chọn mốc của tool. Waveform chỉ chạm ngưỡng rồi quay xuống ở 42 ns. |
| CH2 | Ringing quanh 1,5 V tạo ba crossing trong cạnh lên ở 7,500 ns, 9,000 ns và 10,357 ns. Đỉnh 3,8 V và đáy −0,4 V. Với plateau tham chiếu 3 V và 0 V, overshoot 0,8 V và undershoot 0,4 V. |
| CH3 | Plateau 3,25 V, một mẫu tụt còn 2,10 V ở 20 ns. Tại `VIH = 2,31 V`, excursion sâu 0,21 V và dài xấp xỉ 0,3652 ns. |
| CH4 | Clipping mô phỏng tại 3,6 V. Với ngưỡng bão hòa đã biết, 3,6 V là cận dưới của đỉnh thật. |
| CH5 | Cố định ở 0,2 V. Các phép đo cần cạnh hoặc chu kỳ có kết quả **INCONCLUSIVE**. |
| CH6 | Cửa sổ HIGH theo stimulus [12, 28] ns giữ ở 1,8 V. **FAIL** với `VIH(min) = 2,0 V`. |

## Tái tạo

Chạy từ thư mục gốc repo bằng Python 3.12. Script chỉ dùng thư viện chuẩn.

```powershell
python tests/fixtures/tektronix_dat/generate.py
```
