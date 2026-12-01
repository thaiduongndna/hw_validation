# Hardware Validation Tool

Ứng dụng validation phần cứng trên Windows. Nhóm đang review đặc tả và kế hoạch
triển khai với Spec Kit. Nhóm có tổng cộng 3 người. Người 1 phụ trách scope/waveform,
GUI, tích hợp, Excel và AI; Người 2 phụ trách netlist; Người 3 review và nghiệm thu.

## Tài liệu cần review

- [Constitution 2.0.0](.specify/memory/constitution.md)
- [Đặc tả tổng thể — Draft](specs/001-hardware-validation/spec.md)
- [Checklist chất lượng](specs/001-hardware-validation/checklists/requirements.md)
- [Kế hoạch triển khai và nghiệm thu, bắt đầu với demo I2C](specs/001-hardware-validation/plan.md)

Nhóm chốt từng bài đo theo tiến độ triển khai interface, thống nhất tham số giữa
EE Test Plan và tool, rồi đối chiếu với kết quả đo tay trên scope.
Cần mẫu netlist Cadence Design Entry HDL, EE Test Plan, specification device
và script import để hoàn thiện các đầu vào và điều kiện nghiệm thu.

## Chạy bản code review

Trên Windows, dùng Python 3.12 x64 có Tcl/Tk. Chạy từ thư mục gốc bằng các lệnh sau.

```powershell
python -m pip install -e review
python -m hw_validation
python -m unittest discover -s tests -p test_review_i2c.py
```

Trong tab **I²C**, chọn **Open I2C replay…**, mở
`specs/001-hardware-validation/contracts/i2c-handoff.json` rồi chọn
**Measure I2C capture**. Kết quả mẫu là 80 ns, FAIL, với hai mốc 410 và
490 ns. Trong **Board output folder**, chọn thư mục của board đang đo. App
tạo một thư mục `run-<id>/` cho mỗi lượt, chứa XLSX, `waveforms/` và
`images/`. Báo cáo Excel giữ cấu hình đo và liên kết bằng chứng. Bật
**Save JSON manifest** nếu muốn thêm `manifest.json` cho lượt đó.
**Local files** đọc cặp `chN_time.npy`/`chN_volts.npy`, cặp Tektronix
ASCII `CHn.dat`/`CHn_hdr.dat`, hoặc `.dat` hai cột thời gian (s) và
điện áp (V). Tên như `CH5_SCL.dat` và `CH6_SDA.dat` cung cấp mapping
I2C khi mở thư mục. Với capture riêng, dùng
**Load I2C profile…** để xác nhận tiêu chí áp dụng.

### Cảnh báo gần giới hạn cho timing I²C

Trong tab **I²C**, chọn **Timing uncertainty → Auto** để đọc cấu hình của lần
capture từ scope và tra bảng nhiễu Tektronix. Auto áp dụng cho **MSO64B/MSO66B**
ở chế độ Sample, **12,5 hoặc 25 GS/s**, input **1 MΩ**, bandwidth **20, 200,
250, 350 hoặc 500 MHz**, và thang từ **1 mV/div đến 1 V/div** tại đầu vào scope.
Với thang nằm giữa hai dòng, tool dùng mức nhiễu lớn hơn của hai dòng liền kề
để ước tính và ghi nguồn trong sheet **Setup**. Replay dùng cấu hình đã lưu từ
capture gốc. Nếu thiếu thông số hoặc cấu hình ngoài bảng, kết quả hiển thị
**DTA unavailable**. [Bảng Tektronix 077169505](https://download.tek.com/manual/6SeriesB-MSO-Spec-PV-077169505.pdf)

Chọn **Manual → Timing settings…** để nhập nhiễu RMS, bandwidth, V/div ở đầu
vào scope và hệ số probe theo từng kênh. Các giá trị nhập qua GUI áp dụng cho
phiên hiện tại. Để dùng lại, thêm `timing_uncertainty` vào profile JSON rồi nạp
bằng **Load I2C profile…**. Profile khai báo `"mode": "auto"` chỉ cần kèm hệ số
cảnh báo và residual skew nếu muốn đổi mặc định. Ví dụ Manual dưới đây dùng
MSO64B, 1 MΩ, Sample 25 GS/s, bandwidth 250 MHz và 50 mV/div tại đầu vào
scope trên cả hai kênh. Nếu waveform đã được quy về đầu probe 10× như ví dụ,
khai báo `probe_attenuation` là `10`. Giá trị nhiễu và V/div trong JSON luôn
tính tại đầu vào scope. Tra `input_noise_rms_v` trong bảng nhiễu Tektronix theo
cấu hình thu tương ứng.

```json
"timing_uncertainty": {
  "mode": "manual",
  "model": "MSO64B",
  "channels": {
    "CH1": {"input_noise_rms_v": 0.000994, "bandwidth_hz": 250000000, "volts_per_div": 0.05, "probe_attenuation": 10},
    "CH2": {"input_noise_rms_v": 0.000994, "bandwidth_hz": 250000000, "volts_per_div": 0.05, "probe_attenuation": 10}
  },
  "warning_factor": 1,
  "residual_skew_s": 0
}
```

Tool tính DTA RMS từ độ dốc tại hai điểm cắt ngưỡng. Khoảng cảnh báo bằng
`warning_factor × DTA RMS`, cộng `residual_skew_s` nếu phép đo dùng hai kênh.
`residual_skew_s` là mức lệch còn lại của cặp kênh và probe sau deskew, tính bằng
giây. Cả hai trường có thể bỏ qua và mặc định lần lượt là `1` và `0`.
**PASS • Warning** xuất hiện nếu một kết quả PASS có margin đến giới hạn nhỏ
hơn hoặc bằng khoảng cảnh báo. Excel ghi DTA, margin gốc, margin sau khi trừ
khoảng cảnh báo và tọa độ hai điểm đo của sự kiện chi phối cảnh báo. DTA là giá
trị RMS ước tính với các khoảng timing dưới 1 ms như setup, hold, rise và fall.

## Review bằng Spec Kit

1. Clone repo hoặc cập nhật từ `main`, rồi mở dự án trong Codex.
2. Tạo nhánh riêng cho mỗi người, ví dụ `codex/clarify-duong`.
3. Chạy đoạn PowerShell sau từ thư mục gốc repo để chọn đặc tả hiện tại.

```powershell
$featureState = '{"feature_directory":"specs/001-hardware-validation"}'
[IO.File]::WriteAllText(
    (Join-Path (Get-Location).Path '.specify/feature.json'),
    $featureState,
    [Text.UTF8Encoding]::new($false)
)
& ./.specify/scripts/powershell/check-prerequisites.ps1 -Json -PathsOnly
```

Tệp chọn feature là trạng thái riêng của từng máy và được Git bỏ qua.
Các skill dùng cho Codex đã nằm trong `.agents/skills`.

4. Gửi `$speckit-clarify` trong chat Codex và trả lời các câu hỏi.
5. Review thay đổi trong spec và checklist, commit rồi mở pull request.
   Người review đối chiếu câu trả lời giữa các nhánh và thống nhất nội dung
   trước khi tích hợp, đặc biệt với các quyết định mâu thuẫn.
6. Khi cả nhóm đã chốt đặc tả và cập nhật checklist, tiếp tục `$speckit-plan`.

Các ưu tiên trong user story xác định thứ tự phát triển. Phạm vi và tiêu chí
nghiệm thu cuối cùng được chốt qua quá trình review đặc tả.
