# Thuật toán đo theo danh mục LSIO

Danh mục dưới đây ánh xạ **120 dòng trên 11 sheet** của [LSIO Spec.xlsx](../../LSIO%20Spec.xlsx) sang tín hiệu, sự kiện và công thức đo trên waveform oscilloscope. SPI và QSPI dùng chung sheet `SPI_QSPI`. NCSI dùng sheet `NCSI_RMII`. Các số trong cột **Dòng** là số dòng Excel. Tên và ký hiệu được giữ theo workbook, kể cả `Monototic`.

Các công thức là thiết kế cho analyzer. Để chấm từng bài, profile đã xác nhận phải chỉ rõ device và vai trò phát/thu, mode và tốc độ, điểm probe và tải, ngưỡng từng mốc, cửa sổ đo, đơn vị, toán tử, giới hạn và nguồn. Các dòng ghi **Tham khảo** hoặc **Đầu vào tính toán** lấy vai trò từ cột Note của workbook. Định nghĩa nào phụ thuộc vào device hoặc test plan được ghi ngay tại dòng. Xem [đặc tả FR-014–FR-021](spec.md) và [kế hoạch nghiệm thu](plan.md#chốt-và-nghiệm-thu-từng-bài-đo).

## Phép tính dùng chung

1. **Crossing.** Quy đổi waveform gốc sang giây và volt bằng preamble từng kênh, căn cùng trục thời gian và deskew theo cấu hình đo. Với hai mẫu liên tiếp kẹp ngưỡng `Vref`, tính `tX = t[i] + (t[i+1] − t[i]) × (Vref − v[i]) / (v[i+1] − v[i])`. Xét đúng chiều cạnh và phát một mốc cho một lần băng qua, kể cả khi có mẫu đúng ngưỡng. Hysteresis và debounce dùng để nhận biết trạng thái logic theo profile. Với phép đo spike, overshoot, undershoot hoặc slope reversal, giữ các mẫu gốc trong cửa sổ đo. Nếu ringing tạo nhiều crossing, dùng quy tắc chọn crossing của phép đo hoặc báo không xác định khi thiếu quy tắc. [Tektronix, các trường hợp crossing không xác định](https://www.tek.com/en/support/faqs/sometimes-rise-and-or-fall-time-measurement-reports-error-or-nan-not-number-when-it-see)
2. **Clock và cạnh.** `↑` là cạnh lên, `↓` là cạnh xuống. `P = tCLK↑(k+1) − tCLK↑(k)` tại cùng ngưỡng, `f = 1/P` (Hz). `W_H = tCLK↓ − tCLK↑`, `W_L = tCLK↑ kế − tCLK↓` trên đúng pha, với ngưỡng của bài. Duty cycle `D = 100 × W_H/P` (%) dùng cùng một chu kỳ và ngưỡng duty. Với `V_L < V_H` theo profile, `t_r = t↑(V_H) − t↑(V_L)`, `t_f = t↓(V_L) − t↓(V_H)`. Hai mốc phải nằm trên cùng transition. Slew rate trung bình là `(V_H − V_L)/t_r` hoặc `(V_H − V_L)/t_f` (V/ns nếu thời gian tính bằng ns). Nguồn định nghĩa slew theo đạo hàm hoặc khoảng khác thì dùng đúng định nghĩa đó.
3. **Level và đỉnh.** Khi cần tự xác định mức 0% và 100% của waveform hai mức, tool dùng [thuật toán Top/Base theo histogram](#top-và-base-theo-histogram). Bài đo điện áp chấm theo thống kê và cửa sổ do nguồn quy định, ví dụ giá trị cực trị, điện áp tại thời điểm chỉ định hoặc phép đo DC với tải. Giữ cả plateau dự kiến bị lệch dưới `VIH` hoặc trên `VIL` nếu vẫn xác định được trạng thái từ stimulus. So mức HIGH đo được với `VIH(min)` và mức LOW đo được với `VIL(max)` khi đánh giá tại đầu thu. Nếu tiêu chí là khả năng drive đầu phát, dùng `VOH/VOL` và tải/dòng thử tương ứng. Gọi `Vpk+` và `Vpk−` là max và min mẫu gốc trong cửa sổ quá độ do profile quy định. Nếu giới hạn quy định độ lệch so với plateau, tính `max(0, Vpk+ − HIGH)` hoặc `max(0, LOW − Vpk−)`. Nếu giới hạn là điện áp tuyệt đối, dùng trực tiếp `Vpk+` hoặc `Vpk−`. Ràng buộc thêm thời lượng vượt biên khi nguồn có quy định.
4. **Setup và hold.** Với mỗi cạnh lấy mẫu `t_C`, ghép đúng lane, chiều giao dịch, bit và khoảng hiệu lực của dữ liệu quanh cạnh đó. Với `t_in` là lúc dữ liệu đi vào vùng hợp lệ và `t_out` là lúc rời vùng hợp lệ, đo `setup = t_C − t_in` và `hold = t_out − t_C`. Ngưỡng data có thể phụ thuộc vào bit và chiều cạnh. Ghép theo vị trí bit/pha dự kiến để giữ được margin âm khi nhận diện được transition đến muộn hoặc rời sớm. Với các bit liên tiếp cùng giá trị, dùng khoảng ổn định quan sát được để chứng minh một giới hạn một phía nếu phép thử cho phép cận dưới. Nếu cần giá trị chính xác thì yêu cầu pattern tạo transition và biên capture đầy đủ. Loại trường hợp ghép nhầm qua turnaround, Hi-Z, START/STOP hoặc lần capture khác.
5. **Monotonicity.** Trong cửa sổ cạnh được định nghĩa, đặt `u = v` cho cạnh lên và `u = −v` cho cạnh xuống. Với mỗi mẫu, trừ `u` khỏi giá trị lớn nhất của `u` tính từ đầu cửa sổ đến mẫu đó. Độ đảo lớn nhất là max của các hiệu này (V). Lưu thời điểm hai mẫu tạo ra độ đảo. Nếu tiêu chí có ngưỡng biên độ hoặc thời lượng, dùng cửa sổ và điều kiện của nguồn để tách từng lần đảo. Cửa sổ và dung sai nhiễu/thiết bị cần được chốt trước khi kết luận. Giữ chỉ số liên tục trên mẫu gốc để đối chiếu dao động thật.
6. **Bằng chứng và verdict.** Mỗi ứng viên lưu capture, tín hiệu, event/bit/lane, cửa sổ, mốc và ngưỡng. Báo `INCONCLUSIVE` khi thiếu profile hoặc bằng chứng hợp lệ, ví dụ mất kênh, clipping ảnh hưởng kết quả, vùng đo bị cắt, hoặc độ phân giải/băng thông không đủ. Một sự kiện hợp lệ đủ cho bài có tiêu chí. Giới hạn dưới lấy giá trị nhỏ nhất, giới hạn trên lấy lớn nhất. Với hai biên, chọn vi phạm lớn nhất hoặc giá trị gần biên nhất nếu tất cả đạt. Nếu bằng nhau, chọn mốc sớm nhất. So sánh trước khi làm tròn và giữ nguyên toán tử của profile. [Quy tắc kết quả của dự án](data-model.md)

### Top và Base theo histogram

LSIO dùng phương pháp này khi cần tự xác định **Base (0%)** và **Top (100%)** cho tín hiệu hai mức. Đầu vào là mẫu gốc `(t, v)` trong cửa sổ đo của một kênh và các tham số đã chốt cho cấu hình đo gồm độ rộng bin, nửa độ rộng dải điện áp quanh đỉnh để nhận diện plateau, thời gian giữ mức tối thiểu và độ phân cách tối thiểu giữa hai mức. Chọn độ rộng bin và dải plateau theo độ phân giải và nhiễu của hệ đo. Chọn thời gian giữ mức theo độ phân giải thời gian, pha settling và xung hợp lệ ngắn nhất cần đo. Khi stimulus hoặc sự kiện giao thức đã xác định được pha HIGH/LOW trên capture, dùng các pha đó để kiểm tra các đoạn ứng viên. [Keysight FlexDCA, Identifying Waveforms](https://helpfiles.keysight.com/scopes/FlexDCA-UG/Content/Topics/Configure-Meas/z_identifying_waveforms.htm) · [LeCroy HDO6000B, Determining Top and Base Lines](https://cdn.teledynelecroy.com/files/manuals/hdo6000b-om-eng.pdf)

1. **Lập histogram điện áp.** Chia trục điện áp thành các bin bằng nhau, đếm mẫu hợp lệ trong cửa sổ đo. Giữ chỉ số mẫu để tra lại thời gian. Các bin dùng biên dưới bao gồm và biên trên loại trừ, trừ bin cuối bao gồm cả biên trên.
2. **Chọn vùng tìm đỉnh.** Dùng vùng điện áp LOW/HIGH trong profile nếu đã khai báo. Khi tự chọn, đặt `a` và `b` là điện áp nhỏ nhất và lớn nhất hợp lệ của cửa sổ, `R = b − a`. Tìm Base trong `[a, a + 0,4 × R]` và Top trong `[a + 0,6 × R, b]`. Xét vùng theo tâm bin, tính cả bin biên chứa mẫu nhỏ nhất hoặc lớn nhất. Hai vùng chiếm 40% mỗi đầu **trục điện áp**. Xét các đỉnh cục bộ có mẫu trong từng vùng theo thứ tự số đếm giảm dần. Gộp các bin liền nhau có cùng số đếm trên đỉnh phẳng thành một ứng viên, lấy tâm của dải đó. Với các đỉnh riêng biệt cùng số đếm, ưu tiên đỉnh có đoạn giữ mức hợp lệ dài hơn. Nếu vẫn bằng nhau, trạng thái ứng viên là chưa xác định.
3. **Xác nhận plateau trên trục thời gian.** Với mỗi đỉnh, tìm các mẫu gốc nằm trong dải `tâm đỉnh ± nửa độ rộng dải plateau`. Ghép các mẫu liên tiếp thành từng đoạn. Kết thúc đoạn tại mẫu ra khỏi dải, mẫu thiếu hoặc biên pha đo. Một đoạn được tính khi có ít nhất hai mẫu và `t_cuối − t_đầu` đạt thời gian giữ mức tối thiểu. Nếu biết pha HIGH/LOW, xét đoạn trong pha tương ứng sau khi áp dụng cửa sổ đo của profile. Đỉnh thiếu đoạn hợp lệ nhường chỗ cho ứng viên kế tiếp. Phép xác nhận dùng thời lượng của từng đoạn, nên một pha HIGH ngắn vẫn có thể đủ bằng chứng dù chiếm tỷ lệ rất nhỏ trong capture.
4. **Tính và lưu hai mức.** Lấy trung vị các mẫu gốc thuộc các đoạn đã xác nhận quanh từng đỉnh để tính `Base` và `Top`. Kiểm tra `Top > Base` và độ phân cách tối thiểu trong cấu hình. Lưu hai mức, biên bin, vùng tìm, số mẫu và khoảng thời gian các đoạn dùng để tính. Nếu một mức thiếu bằng chứng, dải hai mức chồng nhau hoặc độ phân cách chưa đạt, báo `INCONCLUSIVE` cho phép đo cần cặp Top/Base và ghi lý do. Với ngưỡng timing theo phần trăm swing `p`, dùng `Vref = Base + p × (Top − Base)`, trong đó `p = 0,7` ứng với 70%. Ngưỡng tuyệt đối và ngưỡng theo VDD dùng trực tiếp định nghĩa trong profile.

Ví dụ, cụm LOW có 100.000 mẫu, cụm HIGH quanh 3,25 V chỉ có 48 mẫu và đỉnh overshoot 3,80 V có 2 mẫu. Với khoảng lấy mẫu thử 0,1 ns và thời gian giữ mức tối thiểu 1 ns, 48 mẫu HIGH chia thành hai đoạn liên tiếp 24 mẫu sẽ có 2,3 ns mỗi đoạn và đủ bằng chứng cho Top. Cùng histogram đó, nếu cả 48 mẫu HIGH đều đứng riêng lẻ trên trục thời gian, Top chưa xác định. Mẫu overshoot vẫn có trong capture để đo quá độ.

### Đảo chiều giữa mốc 70% và mức HIGH

Với cạnh lên, bổ sung phép dò đỉnh–đáy trên mẫu gốc từ đầu cạnh, qua mốc 70%, qua vùng settling và suốt pha HIGH. Kết thúc ngay trước **đầu cạnh xuống hợp lệ kế tiếp**. Xác định biên pha bằng stimulus, vị trí bit hoặc sự kiện giao thức đã xác nhận. Một lần cắt ngược 70% do ringing vẫn thuộc cửa sổ đang xét. Giữ trạng thái bộ dò qua cả mốc 70% và điểm bắt đầu plateau. Mức HIGH danh định (100%) chỉ là mốc điện áp tham chiếu.

1. Theo dõi đỉnh cục bộ và thời điểm của nó. Khi điện áp giảm khỏi đỉnh ít nhất bằng ngưỡng phát hiện độ đảo của profile, giữ đỉnh đó và theo dõi đáy.
2. Khi điện áp tăng lại từ đáy đủ ngưỡng xác nhận, ghi cặp cực trị rồi theo dõi đỉnh mới. Với mỗi lần đảo, lưu độ tụt `Vđỉnh − Vđáy`, độ rộng `tđáy − tđỉnh` và điện áp đáy tuyệt đối. Mốc thời gian lấy tại cực trị. Nếu cửa sổ kết thúc giữa lần tụt, lưu phần quan sát được và đánh dấu thiếu mốc xác nhận đáy.
3. Dùng thời điểm hai cực trị để nhận biết sự kiện nằm trong, ngoài hoặc bắc qua cửa sổ 30–70%. Bài monotonicity theo spec dùng đúng cửa sổ và quy tắc của nó. Phép đo ringback ở pha HIGH dùng mốc và ngưỡng của profile. Khi một sự kiện phục vụ cả hai bài, dùng chung cặp mốc để truy xuất. Các lần đảo ngoài phạm vi chấm được hiển thị để debug.

Ví dụ kiểm tra ở VDD = 3,3 V, mốc 70% là 2,31 V. Chuỗi `2,35 → 2,85 → 2,60 → 3,25 V` có lần đảo 250 mV. Đáy 2,60 V vẫn nằm trên 70%, và mức HIGH ổn định chỉ xuất hiện sau đó. Với ngưỡng phát hiện thử 50 mV, bộ dò phải trả đúng cặp 2,85 → 2,60 V. Một cạnh lên đơn điệu theo sau bởi cạnh xuống hợp lệ phải cho 0 lần đảo trong cửa sổ cạnh lên.

### Ước tính độ không đảm bảo timing

Áp dụng quy tắc margin cho các bài timing của cả 12 interface. Mỗi bài dùng
phương pháp ước tính phù hợp với đại lượng đo. Các phép đo dẫn xuất phải quy
đổi thành phần độ không đảm bảo sang đơn vị của bài. Ví dụ với tần số tính từ
chu kỳ, quy đổi độ không đảm bảo của chu kỳ qua quan hệ `f = 1/T`.

Dùng DTA danh định của Tektronix cho phép đo khoảng thời gian dưới 1 ms giữa
hai điểm cắt ngưỡng, gồm setup, hold, high/low time và rise/fall. Lấy độ lớn
của độ dốc `SR₁`, `SR₂` từ hai mẫu waveform kẹp mỗi điểm cắt ngưỡng. Dùng cùng
mốc và ngưỡng đã tạo số đo. Độ dốc và nhiễu phải được quy về cùng phía của probe.

```text
Nᵢ = hypot(nhiễu đầu vào RMSᵢ, nhiễu động RMSᵢ) × hệ số suy hao probeᵢ
nhiễu động RMSᵢ = sqrt(băng thôngᵢ / 8 GHz) × 0,0199 × V/div tại đầu vào scopeᵢ
DTA RMS = sqrt((N₁ / SR₁)² + (N₂ / SR₂)² + tⱼ²) + 20 ppb × |Δt|
```

`Nᵢ` ở phía waveform khi waveform đã được quy về đầu probe. `tⱼ` bằng 80 fs
với `|Δt| < 1 µs` và 130 fs với `1 µs ≤ |Δt| < 1 ms`. Khoảng 100 ns chỉ có
2 fs đóng góp từ số hạng timebase ở mô hình này. Nhiễu tại cạnh thoải hơn có thể
là thành phần chi phối. DTA RMS là giá trị ước tính danh định. [Datasheet Tektronix, mục Delta-time measurement accuracy](https://download.tek.com/datasheet/MSO6B-Datasheet-EN-US-48W-61716-05.pdf#page=39)

Ví dụ tính DTA với khoảng 100 ns, input 1 MΩ, 25 GS/s, băng thông 250 MHz và
50 mV/div ở đầu vào scope. Dùng nhiễu đầu vào 0,994 mV RMS và nhiễu động
0,176 mV RMS, cho `N ≈ 1,009 mV` tại đầu vào. Với hai độ dốc giả định 5 và
2 mV/ns quy về cùng đầu vào, DTA khoảng 0,54 ns RMS. [Bảng nhiễu Tektronix 077169505](https://download.tek.com/manual/6SeriesB-MSO-Spec-PV-077169505.pdf)

**Auto** hiện tra bảng Sample cho MSO64B/MSO66B ở 12,5 hoặc 25 GS/s, ngõ vào
1 MΩ, băng thông 20, 200, 250, 350 hoặc 500 MHz và V/div tại đầu vào scope từ
1 mV/div đến 1 V/div. Với thang nằm giữa hai dòng, lấy mức nhiễu RMS lớn hơn
của hai dòng liền kề để ước tính và lưu nguồn tra. Mode này dùng probe điện
áp và yêu cầu tắt đơn vị tùy chỉnh. Nếu không có dữ liệu phù hợp, hiển thị
**DTA unavailable** kèm lý do. **Manual** lấy nhiễu, băng thông, thang và hệ số
probe do kỹ sư khai báo cho từng kênh. [Bảng nhiễu Tektronix 077169505, Random Noise](https://download.tek.com/manual/6SeriesB-MSO-Spec-PV-077169505.pdf)

Với mỗi sự kiện của bài PASS, margin gốc đến giới hạn dưới `L` là `số đo − L`.
Margin đến giới hạn trên `U` là `U − số đo`. Khi có hai biên, lấy giá trị nhỏ
hơn. Với DTA, khoảng cảnh báo bằng `hệ số cảnh báo × DTA RMS`, cộng độ lệch
thời gian còn lại giữa kênh và probe nếu phép đo dùng hai kênh. Mặc định hệ số
bằng 1 và độ lệch khai báo bằng 0. Chọn sự kiện có `margin sau điều chỉnh =
margin gốc − khoảng cảnh báo` nhỏ nhất trong các sự kiện tính được. Giá trị
bằng 0 hoặc âm tạo **PASS • Warning**. Kết luận và sự kiện đo đại diện theo
FR-017–FR-018.

Ví dụ I2C với giới hạn ≥ 100 ns, số đo 100,30 ns, DTA 0,54 ns, hệ số 1 và độ lệch
khai báo bằng 0, margin gốc là 0,30 ns và margin sau điều chỉnh là −0,24 ns.

Khi tool và cursor dùng cùng record, chênh lệch giữa hai số đo thể hiện mức độ
khớp của hai cách xác định mốc. Đặt cursor bằng tay có thể thêm sai số thao tác,
nhất là ở cạnh thoải. Có thể đối chiếu bằng phép đo tự động của scope nếu chọn
được cùng cặp cạnh và ngưỡng. Để kiểm chứng sai số tuyệt đối của toàn hệ đo,
dùng tín hiệu chuẩn có khoảng thời gian đã biết qua cùng scope và probe.

## I2C

Thu SCL và SDA cùng capture. Tách START, repeated START, STOP, bit địa chỉ/dữ liệu và ACK/NACK trước khi gán mốc. Với Standard/Fast/Fast-mode Plus theo UM10204, các ngưỡng trong sơ đồ timing là `V_L = 0,3 × VDD` và `V_H = 0,7 × VDD`. `VDD` lấy theo điều kiện của profile. Dùng sơ đồ tương ứng nếu device/mode định nghĩa khác. [NXP UM10204 §6.1, Bảng 11 và Hình 38](https://www.nxp.com/docs/en/user-guide/UM10204.pdf#page=44) · [Nexperia AN90044 §5, mốc START/STOP và data setup/hold](https://assets.nexperia.com/documents/application-note/AN90044.pdf#page=6) · [Renesas ISL1208, ví dụ mốc tBUF](https://www.renesas.com/en/document/dst/isl1208-datasheet?language=en)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | SCL Frequency | fSCL | **Tham khảo.** Tính `1/P` trên hai cạnh SCL cùng chiều của chu kỳ clock trong giao dịch. Gắn cờ chu kỳ có clock stretching khi profile yêu cầu tách. |
| 3 | SCL Positive Width | tHIGH | `tSCL↓(V_H) − tSCL↑(V_H)` trên cùng pha HIGH. |
| 4 | SCL Negative Width | tLOW | `tSCL↑ kế(V_L) − tSCL↓(V_L)` trên cùng pha LOW. Giữ pha clock stretching và đánh giá theo điều kiện của tiêu chí. |
| 5 | Rise Time | tr | Trên SCL/SDA áp dụng, đo từ `↑(V_L)` đến `↑(V_H)` trên cùng cạnh. |
| 6 | Fall Time | tf | Trên SCL/SDA áp dụng, đo từ `↓(V_H)` đến `↓(V_L)` trên cùng cạnh. |
| 7 | High-Level Voltage | VIH | Đo điện áp plateau HIGH trên SCL/SDA tại điểm thu và so với ngưỡng HIGH của device. |
| 8 | Low-Level Voltage | VIL | Đo điện áp plateau LOW trên SCL/SDA. Gắn driver theo pha để quy đúng trường hợp controller hoặc target kéo thấp. |
| 9 | Overshoot | Vmax | Tìm `Vpk+` trên SCL/SDA trong cửa sổ quá độ. Dùng đỉnh tuyệt đối hoặc phần vượt HIGH theo tiêu chí. |
| 10 | Undershoot | Vmin | Tìm `Vpk−` trên SCL/SDA trong cửa sổ quá độ. Dùng đáy tuyệt đối hoặc phần thấp hơn LOW theo tiêu chí. |
| 11 | Bus Free Time | tBUF | `tSDA↓(V_H, START) − tSDA↑(V_H, STOP)` cho cặp STOP → START kế tiếp. Xác nhận cả hai đường giữ HIGH trong khoảng bus free, theo cách qualifier của profile. |
| 12 | Data Hold Time | tHD;DAT | Từ SCL `↓(V_L)` sau bit đang đo đến lúc SDA bắt đầu rời mức hợp lệ của bit đó, `↑(V_L)` nếu bit LOW hoặc `↓(V_H)` nếu bit HIGH. Áp dụng cho cả dữ liệu và ACK theo profile. Dùng mốc SCL riêng nếu datasheet định nghĩa khác cho đầu thu. Phân biệt với thời điểm SDA của bit kế tiếp trở nên hợp lệ. |
| 13 | START Hold Time | tHD;STA | `tSCL↓(V_H) − tSDA↓(V_L)` từ START hoặc repeated START đến SCL ↓ đầu tiên của giao dịch mới. |
| 14 | Data Setup Time | tSU;DAT | Từ lúc SDA đạt mức hợp lệ cho bit, `↑(V_H)` nếu SDA lên HIGH hoặc `↓(V_L)` nếu xuống LOW, đến `SCL ↑(V_L)` của cùng bit. Đây là mốc timing của phép đo. Decoder vẫn lấy bit theo cấu hình logic của nó. Bài dành riêng cho ACK cần sự kiện ACK trên xung thứ chín của byte tương ứng. |
| 15 | START Setup Time | tSU;STA | `tSDA↓(V_H) − tSCL↑(V_H)` cho repeated START. Ghép cạnh SDA với pha SCL HIGH được dùng để tạo repeated START. |
| 16 | STOP Setup Time | tSU;STO | `tSDA↑(V_L) − tSCL↑(V_H)` cho STOP. Ghép cạnh SDA với pha SCL HIGH được dùng để tạo STOP. |
| 17 | Spike Time | tsp | Trên SCL/SDA trong cửa sổ quy định, ghép hai crossing ngược chiều của cùng xung bất thường tại các ngưỡng quy định, lấy hiệu thời gian. Để kiểm khả năng bộ lọc đầu vào triệt spike, dùng xung kích thích có độ rộng/biên độ kiểm soát và quan sát phản ứng đầu thu. Capture thụ động cho biết độ rộng spike quan sát được. |

**Ví dụ replay.** Fixture M0 dùng ngưỡng thử 1,5 V và giới hạn thử ≥ 100 ns. Crossing SDA tại CH2 là 410 ns, crossing SCL tại CH1 là 490 ns, nên `tSU;DAT = 80 ns` và kết quả là FAIL. Hai ngưỡng cạnh thực tế phải đến từ profile device. [Fixture I2C](contracts/i2c-handoff.json)

## I3C

Thu SCL/SDA đồng thời. Chọn nhánh timing theo giao dịch legacy I2C hay I3C, bus pure/mixed, vai trò Controller/Target, pha open-drain/push-pull và SDR/HDR. Dùng recipe hoặc decoder để gắn nhãn từng pha, đặc biệt khi có chuyển driver hoặc ACK/T-bit. Khi áp dụng cho giao dịch legacy, lấy đúng bảng timing legacy. [MIPI I3C Basic v1.2, §4.3 và các hình timing](https://www.unibog.com/pdfs/resources/MIPI-I3C-Basic-Specification-v1-2-public-edition.pdf) · [Trang phát hành của MIPI](https://www.mipi.org/specifications/i3c-sensor-specification)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | SCL Frequency | fSCL | **Tham khảo.** Tính `1/P` từ các chu kỳ SCL hoàn chỉnh trong cùng pha/mode. |
| 3 | SCL Positive Width | tHIGH | Hiệu hai crossing đầu và cuối của pha SCL HIGH. Chọn mốc `tHIGH` theo sơ đồ của mode và phân biệt thời gian HIGH logic nếu nguồn định nghĩa riêng. |
| 4 | SCL Negative Width | tLOW | Hiệu hai crossing đầu và cuối của pha SCL LOW. Gắn định nghĩa đúng profile, ví dụ `tLOW_OD` đối với open-drain. |
| 5 | Rise Time | tr | Đo `t_r` trên SCL/SDA, gắn driver và pha. Dùng ngưỡng của thông số nguồn tương ứng, ví dụ `tCR` cho SCL hoặc `tRDA_OD` cho SDA open-drain khi áp dụng. |
| 6 | Fall Time | tf | Đo `t_f` trên SCL/SDA, gắn driver và pha. Dùng ngưỡng của thông số nguồn tương ứng, ví dụ `tCF` cho SCL hoặc fall time SDA open-drain khi áp dụng. |
| 7 | High-Level Voltage | VIH | Đo level HIGH trên SCL/SDA, giữ riêng pha chủ động drive và pha pull-up/high-keeper theo điều kiện nguồn. |
| 8 | Low-Level Voltage | VIL | Đo level LOW trên SCL/SDA và gắn driver/pha đang kéo LOW. |
| 9 | Overshoot | Vmax | Tìm `Vpk+` theo tín hiệu, driver, pha và cửa sổ quá độ. Chọn cách biểu diễn đỉnh theo profile. |
| 10 | Undershoot | Vmin | Tìm `Vpk−` theo tín hiệu, driver, pha và cửa sổ quá độ. Chọn cách biểu diễn đáy theo profile. |
| 11 | Bus Free Time | tBUF | Từ mốc SDA STOP đến mốc SDA START kế tiếp, khi cả hai đường giữ HIGH. Dùng tiêu chí Bus Free của đúng cấu hình, theo `tCAS` cho pure bus và `tBUF` theo legacy device cho mixed bus. |
| 12 | Data Hold Time | tHD;DAT | Từ cạnh SCL tham chiếu trong hình của pha đến lúc SDA rời vùng hợp lệ của bit. Dùng `tHD_PP` khi là tiêu chí push-pull, với định nghĩa theo Controller/Target và SDR/DDR. Dùng `tHD;DAT` cho nhánh legacy áp dụng. Phải có hình hoặc định nghĩa nguồn cho tổ hợp đo. |
| 13 | START Hold Time | tHD;STA | Từ SDA ↓ tạo START đến SCL ↓ tiếp theo. Ánh xạ tới `tCAS` cho START hoặc `tCASr` cho repeated START khi bảng I3C của mode chọn thông số đó. Dùng ngưỡng hai mốc theo hình của trường hợp. |
| 14 | Data Setup Time | tSU;DAT | Từ khi SDA đạt mức ổn định của bit đến cạnh SCL lấy mẫu tương ứng, dùng `tSU_OD` hoặc `tSU_PP` theo driver/pha. Với legacy dùng `tSU;DAT` của I2C. |
| 15 | START Setup Time | tSU;STA | Từ lần SCL lên HIGH để chuẩn bị repeated START đến SDA ↓ của repeated START. Ánh xạ `tCBSr` và ngưỡng theo hình tương ứng với chiều trao đổi và mode. |
| 16 | STOP Setup Time | tSU;STO | Từ cạnh SCL ↑ chuẩn bị STOP đến SDA ↑ của STOP. Ánh xạ `tCBP` hoặc tiêu chí legacy theo profile, với hai mốc đúng hình timing. |
| 17 | Slope reversal pulse width | tSLPR | Khi nguồn áp dụng cho HSCL, trong vùng điện áp nguồn chỉ định tìm cặp cực trị kề nhau bao một đoạn dốc ngược chiều cạnh chính. Tính `t_extremum2 − t_extremum1` theo mốc đổi dấu `dV/dt` và lưu kèm biên độ của chính sự kiện đó. |
| 18 | Slope reversal peak to peak voltage | VSLPR_PK2PK | Trên cùng cặp cực trị của dòng 17, lấy độ chênh điện áp tuyệt đối. Kiểm tra từng sự kiện theo cách tiêu chí ghép biên độ và độ rộng. |

Hai bài slope reversal cần xác nhận phạm vi điện áp, cách phát hiện cực trị giữa nhiễu và tiêu chí kích thích theo datasheet. Với tiêu chí **khả năng chịu** nhiễu của receiver, tạo xung kiểm soát được và xác nhận phản ứng của đầu thu. Ví dụ nguồn về đúng hai ký hiệu LSIO là phép thử **HSCL của SPD5 Hub**. [NOVOSENSE NCA95118A §9.6.2, Hình 26–28](https://www.novosns.com/datasheet/NCA95118A-DDAKR/NCA95118A.pdf#page=94)

## SPI_QSPI

Thu SCLK, CS và các lane cần đo. Profile xác định CS polarity, CPOL/CPHA, SDR/DTR, lệnh, pha command/address/dummy/data và endpoint nhận. Với QSPI, xác định direction và đo riêng IO0–IO3 ở pha đang drive. Nếu mode dùng strobe để lấy mẫu thì mốc tham chiếu lấy theo sơ đồ của mode. Ví dụ datasheet flash dưới đây phân biệt active setup `tSLCH` và inactive setup `tSHCH`. [Renesas AT25QF128A §10, Hình 43–44](https://www.renesas.com/en/document/dst/at25qf128a-datasheet#page=53)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | Clock Frequency | fSCLK | **Tham khảo.** Tính `1/P` trong burst SCLK của lệnh/pha đã chọn. |
| 3 | Clock High Time | tCLH | Đo `W_H` của SCLK trong burst tại ngưỡng timing của thiết bị. |
| 4 | Clock Low Time | tCLL | Đo `W_L` của SCLK trong burst tại ngưỡng timing của thiết bị. |
| 5 | Clock Rise Slew Rate | tCLCH | Đo `(V_H − V_L)/t_r` trên SCLK khi nguồn dùng dốc trung bình. Dùng khoảng điện áp và đơn vị trong datasheet. |
| 6 | Clock Fall Slew Rate | tCHCL | Đo độ lớn `(V_H − V_L)/t_f` trên SCLK khi nguồn dùng dốc trung bình. Dùng dấu âm nếu tiêu chí quy định slew có dấu. |
| 7 | High-Level Voltage | VIH | Đo level HIGH trên pin SCLK, CS và lane đang được drive theo profile. |
| 8 | Low-Level Voltage | VIL | Đo level LOW trên các pin áp dụng ở pha có driver xác định. |
| 9 | Overshoot | Vmax | Tìm `Vpk+` theo pin, hướng và cửa sổ quanh cạnh. |
| 10 | Undershoot | Vmin | Tìm `Vpk−` theo pin, hướng và cửa sổ quanh cạnh. |
| 11 | Data Hold Time | tDH | Với mỗi lane được lấy mẫu, đo từ cạnh SCLK/strobe lấy mẫu đến lúc lane rời vùng hợp lệ của bit. Ghép cạnh theo CPOL/CPHA và SDR/DTR. |
| 12 | Data Setup Time | tDSU | Đo từ khi lane đạt vùng hợp lệ của bit đến cạnh SCLK/strobe lấy mẫu. Đo riêng theo lane và chiều giao dịch. |
| 13 | Chip Select Hold Time | tCHSH | Hiệu giữa mốc CS deassert và mốc SCLK cuối được datasheet chỉ định. Nếu sơ đồ của mode dùng cạnh khác với cạnh sample cuối, lưu rõ mốc đó trong profile. |
| 14 | Chip Select Setup Time | tSHCH | **Cần chốt tên với ký hiệu.** Nếu tiêu chí dùng `tSHCH` như ví dụ Renesas, đo từ CS trở về inactive đến cạnh SCLK chỉ định sau đó. Nếu EE muốn active setup, đo từ CS assert đến cạnh SCLK đầu chỉ định và gắn đúng ký hiệu nguồn, ví dụ `tSLCH`. Hai trường hợp cần mapping riêng. |
| 15 | Monototic |  | Tính độ đảo cạnh trong cửa sổ monotonicity trên từng pin/cạnh được chỉ định. |

## JTAG

Thu TCK và TMS/TDI khi đánh giá đầu vào TAP. Dùng chuỗi scan có transition. TDO có vai trò và mốc timing riêng theo endpoint. Ví dụ dưới đây dùng TCK ↑ cho TMS/TDI và định nghĩa TCK ↓ → TDO valid cho đầu ra. [TI DRA78x §5.9.7.1, Hình 5-63](https://www.ti.com/lit/ds/symlink/dra787.pdf)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | Clock Frequency | fTCK | **Tham khảo.** Tính `1/P` trên chu kỳ TCK hoàn chỉnh trong chuỗi scan. |
| 3 | Clock High Time | tP_TCK | Đo `W_H` của TCK theo ngưỡng timing. |
| 4 | Clock Low Time | tL_TCK | Đo `W_L` của TCK theo ngưỡng timing. |
| 5 | High-Level Voltage | VIH | Đo level HIGH từng pin JTAG áp dụng tại endpoint đã chọn. |
| 6 | Low-Level Voltage | VIL | Đo level LOW từng pin JTAG áp dụng tại endpoint đã chọn. |
| 7 | Overshoot | Vmax | Đo `Vpk+` của pin JTAG trong cửa sổ quá độ. |
| 8 | Undershoot | Vmin | Đo `Vpk−` của pin JTAG trong cửa sổ quá độ. |
| 9 | Data Hold Time | tHD | TCK ↑ → TDI/TMS rời vùng hợp lệ tại TAP. Với test TDO tại đầu thu, dùng cạnh sample của đầu thu đã xác nhận. |
| 10 | Data Setup Time | tSU | TDI/TMS đạt vùng hợp lệ → TCK ↑ tại TAP. Với test TDO, lấy đúng quy cách đầu thu nếu bài đo áp dụng cho TDO. |
| 11 | Monototic |  | Tính độ đảo trên cạnh TCK/TDI/TMS/TDO theo danh mục và cửa sổ profile. |

## UART

Thu TX hoặc RX tại điểm probe đã chọn. Với UART logic, gửi mẫu xen kẽ như `0x55` để thu cả plateau và hai chiều cạnh. Gắn cửa sổ theo baud, frame và cực tính. Nếu đo phía transceiver, áp dụng ngưỡng, cực tính và tải của chuẩn điện ở phía đó.

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | High-Level Voltage | VIH | Đo level HIGH trong phần ổn định của bit tương ứng trên TX/RX. |
| 3 | Low-Level Voltage | VIL | Đo level LOW trong phần ổn định của bit tương ứng trên TX/RX. |
| 4 | Overshoot | Vmax | Tìm `Vpk+` trong cửa sổ quá độ của từng cạnh TX/RX áp dụng. |
| 5 | Undershoot | Vmin | Tìm `Vpk−` trong cửa sổ quá độ của từng cạnh TX/RX áp dụng. |
| 6 | Monototic |  | Tính độ đảo cạnh lên/xuống theo cửa sổ monotonicity trên TX/RX. |

## MDIO

Thu MDC và MDIO. Decode Clause 22 hoặc Clause 45 theo frame, op và chiều truyền để nhận biết ai drive MDIO, vùng turnaround và pha Hi-Z. Với đường nhận MDIO của DP83867, datasheet dùng MDC ↑ cho input setup/hold và quy định riêng clock-to-output. [TI DP83867 §6.8 và §7.5](https://www.ti.com/lit/ds/symlink/dp83867e.pdf)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | Clock Frequency | fMDC | **Tham khảo.** Tính `1/P` từ hai cạnh MDC cùng chiều trong vùng đo. |
| 3 | Clock High Time | tP_MDC | Đo `W_H` của MDC tại ngưỡng timing. |
| 4 | Clock Low Time | tL_MDC | Đo `W_L` của MDC tại ngưỡng timing. |
| 5 | Rise Time | tr | Đo `t_r` trên MDC/MDIO theo profile. Gắn driver hoặc pha pull-up của MDIO khi áp dụng. |
| 6 | Fall Time | tf | Đo `t_f` trên MDC/MDIO theo profile và gắn driver. |
| 7 | High-Level Voltage | VIH | Đo level HIGH theo pin và pha có trạng thái HIGH xác định. |
| 8 | Low-Level Voltage | VIL | Đo level LOW theo pin và driver. |
| 9 | Overshoot | Vmax | Tìm `Vpk+` theo pin và cửa sổ quá độ. |
| 10 | Undershoot | Vmin | Tìm `Vpk−` theo pin và cửa sổ quá độ. |
| 11 | Data Hold Time | tHD | Cạnh sample MDC tại endpoint → MDIO rời vùng hợp lệ của bit. Chọn đúng chiều read/write và bỏ turnaround khỏi vùng áp dụng. |
| 12 | Data Setup Time | tSU | MDIO đạt vùng hợp lệ của bit → cạnh sample MDC tại endpoint. Với high-Z hoặc chưa xác định bên drive, ghi lý do thiếu bằng chứng. |
| 13 | Monototic |  | Tính độ đảo cạnh MDC và MDIO theo từng driver và phạm vi nguồn. |

## RGMII

Đo tại điểm thu của mỗi chiều, ghép TXC với TXD/TX_CTL và RXC với RXD/RX_CTL. Chốt tốc độ, lane, cạnh hợp lệ cho từng loại tín hiệu và cấu hình delay clock theo PHY/MAC. Ở 1 Gb/s, chạy riêng cả hai cạnh lấy mẫu DDR. Ở tốc độ thấp hơn, chọn cạnh theo hành vi của data/control và tài liệu endpoint. Đối chiếu input setup/hold với giới hạn tại đầu thu và ghi cấu hình delay, đặc biệt khi clock delay được thêm bên trong receiver. [TI RGMII Interface Timing Budgets](https://www.ti.com/lit/an/snla243/snla243.pdf) · [Altera RGMII design guidelines](https://docs.altera.com/r/docs/683192/18.1/an-763-intel-arria-10-soc-device-design-guidelines/rgmii)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | Clock Frequency | fCLK | **Tham khảo.** Tính `1/P` cho TXC và RXC theo từng tốc độ. |
| 3 | Clock Duty Cycle | D | Tính `100 × W_H/P` trên từng chu kỳ TXC/RXC. |
| 4 | Rise Time | tr | Đo `t_r` trên clock, data hoặc control được chọn. |
| 5 | Fall Time | tf | Đo `t_f` trên clock, data hoặc control được chọn. |
| 6 | High-Level Voltage | VIH | Đo level HIGH theo pin ở mức điện áp I/O tương ứng. |
| 7 | Low-Level Voltage | VIL | Đo level LOW theo pin ở mức điện áp I/O tương ứng. |
| 8 | Overshoot | Vmax | Tìm `Vpk+` theo pin của từng chiều và cửa sổ quá độ. |
| 9 | Undershoot | Vmin | Tìm `Vpk−` theo pin của từng chiều và cửa sổ quá độ. |
| 10 | Data Hold Time | tHD | Từ cạnh lấy mẫu TXC/RXC đến lúc lane tương ứng rời vùng hợp lệ. Lưu lane và cạnh của mỗi kết quả. |
| 11 | Data Setup Time | tSU | Từ lúc lane tương ứng đạt vùng hợp lệ đến cạnh lấy mẫu TXC/RXC. Lưu riêng data/control và các cạnh mất margin. |
| 12 | Monototic |  | Tính độ đảo trên từng cạnh của các pin được chỉ định, theo cửa sổ của nguồn. |

## NCSI_RMII

Thu REF_CLK và data/control tương ứng tại endpoint nhận. DSP0222 dùng REF_CLK ↑ cho các bài setup/hold của tín hiệu áp dụng và định nghĩa ngưỡng AC riêng cho clock và data. Lấy danh sách lane/control và ngưỡng theo đúng revision của board. [DMTF DSP0222 §10.2.5–10.2.6, Hình 18](https://www.dmtf.org/sites/default/files/standards/documents/DSP0222_1.1.pdf)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | Clock Frequency | fCLK | **Tham khảo.** Tính `1/P` cho REF_CLK tại điểm đo. |
| 3 | Clock Duty Cycle | D | Tính `100 × W_H/P` của REF_CLK theo mốc clock AC. |
| 4 | Rise Time | tr | Đo `t_r` trên REF_CLK hoặc data/control, dùng ngưỡng cạnh và tiêu chí riêng cho nhóm pin. |
| 5 | Fall Time | tf | Đo `t_f` trên REF_CLK hoặc data/control, dùng ngưỡng cạnh và tiêu chí riêng cho nhóm pin. |
| 6 | High-Level Voltage | VIH | Đo level HIGH so với GND tại device theo điều kiện DC và pin áp dụng. |
| 7 | Low-Level Voltage | VIL | Đo level LOW so với GND tại device theo điều kiện DC và pin áp dụng. |
| 8 | Overshoot | Vmax | Tìm `Vpk+` theo pin trong cửa sổ quá độ. |
| 9 | Undershoot | Vmin | Tìm `Vpk−` theo pin trong cửa sổ quá độ. |
| 10 | Data Hold Time | tHD | REF_CLK ↑ → data/control rời vùng hợp lệ, theo pin và vai trò input trong bảng timing. |
| 11 | Data Setup Time | tSU | Data/control đạt vùng hợp lệ → REF_CLK ↑, theo pin và vai trò input trong bảng timing. |
| 12 | Monototic |  | Tính độ đảo cạnh trên REF_CLK và từng pin áp dụng. Profile cần định nghĩa dải điện áp và mức đảo chấp nhận được. |

## LTPI

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | Input Differential Voltage Swing | VID | Đo cặp LVDS tại receiver, đúng bias/termination và lane áp dụng. Dùng probe vi sai, hoặc lấy `Vdiff(t) = V_P(t) − V_N(t)` từ hai kênh đồng thời đã deskew, cùng gain và timebase. Chọn vùng ổn định/theo mask của UI theo profile, phân biệt hai cực tính. Nếu nguồn quy định độ lớn vi sai một trạng thái thì lấy giá trị từ `abs(Vdiff)` trong vùng đã chọn. Nếu nguồn quy định vi sai peak-to-peak, lấy chênh giữa mức vi sai dương và âm theo cửa sổ của nguồn. Chốt rõ convention trước khi đối chiếu giới hạn và lưu từng lane/cực tính làm bằng chứng. |

OCP liệt kê `VID` ở phía input. Datasheet receiver cần xác định rõ quy ước biên độ và cửa sổ lấy mẫu. Ví dụ họ LVDS buffer LMK1D210xL phân biệt `VID` và biên độ vi sai peak-to-peak `VSS`. [OCP DC-SCM Rev. 2.1, Bảng 4](https://www.opencompute.org/documents/ocp-dc-scm-rev2-1-ver1-1-pdf-1) · [TI LMK1D210xL, định nghĩa VID/VSS](https://www.ti.com/lit/ds/symlink/lmk1d2104l.pdf)

## VGA

Nhóm **Analog Signals** gồm dòng 2–10. Đo R/G/B analog bằng pattern đã biết có mức đen và mức trắng hoặc cạnh pixel đồng thời. Giữ đúng tải tại điểm đo theo thiết kế, ví dụ đường video 75 Ω với termination quy định. Nhóm **Synchronization** gồm dòng 11–17. Đo HSYNC và VSYNC theo cực tính/mode và điều kiện tải của nhóm tín hiệu sync. [Analog Devices ADV7125, mức RGB và mạch termination](https://www.analog.com/media/en/technical-documentation/data-sheets/adv7125.pdf)

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | Pixel Clock Period |  | **Đầu vào tính toán.** Lấy `Tpixel = 1/fpixel` từ video timing đã cấu hình. Nếu pixel clock nội bộ có điểm probe, có thể đo chu kỳ hai cạnh cùng chiều để xác minh giá trị đầu vào. |
| 3 | Max Luminance Voltage | Vmaxl | Trong vùng video hoạt động, đo plateau RGB của pattern full-scale/white trên từng kênh so với mốc điện áp hoặc mức blanking do EE Test Plan quy định. |
| 4 | Min Luminance Voltage | Vminl | Trong vùng video hoạt động, đo plateau RGB của pattern black trên từng kênh, với cùng mốc tham chiếu đã chốt. |
| 5 | Rise Time | tr | Đo `t_r` trên cạnh lên RGB của mẫu pixel đã biết, theo ngưỡng của phép đo analog và điều kiện tải. |
| 6 | Fall Time | tf | Đo `t_f` trên cạnh xuống RGB của mẫu pixel đã biết, theo ngưỡng của phép đo analog và điều kiện tải. |
| 7 | Overshoot | Vmax | Tìm `Vpk+` của từng kênh RGB trong cửa sổ quá độ pixel. So đỉnh tuyệt đối hoặc độ lệch so với plateau theo tiêu chí. |
| 8 | Undershoot | Vmin | Tìm `Vpk−` của từng kênh RGB trong cửa sổ quá độ pixel. So đáy tuyệt đối hoặc độ lệch so với plateau theo tiêu chí. |
| 9 | Skew | tskew | Với giả thiết EE xác nhận đây là skew R/G/B, deskew kênh, ghép ba cạnh cùng pixel/cùng chiều rồi tính `max(tR, tG, tB) − min(tR, tG, tB)`. Nếu nguồn chỉ định cặp, tham chiếu hoặc ngưỡng riêng thì đo theo nguồn. |
| 10 | Monotonic |  | Tính độ đảo cạnh của từng kênh RGB trong cửa sổ pixel theo ngưỡng/dung sai được chốt. |
| 11 | High-Level Voltage | VIH | Đo plateau điện áp HIGH của HSYNC/VSYNC. Xác định HIGH theo điện áp kể cả khi xung sync active LOW. |
| 12 | Low-Level Voltage | VIL | Đo plateau điện áp LOW của HSYNC/VSYNC theo từng kênh. |
| 13 | Overshoot | Vmax | Tìm `Vpk+` trên HSYNC/VSYNC trong cửa sổ quá độ. |
| 14 | Undershoot | Vmin | Tìm `Vpk−` trên HSYNC/VSYNC trong cửa sổ quá độ. |
| 15 | Rise Time | tr | Đo `t_r` trên cạnh lên HSYNC/VSYNC tại ngưỡng sync. |
| 16 | Fall Time | tf | Đo `t_f` trên cạnh xuống HSYNC/VSYNC tại ngưỡng sync. |
| 17 | Monotonic |  | Tính độ đảo cạnh trên từng xung HSYNC/VSYNC theo phạm vi được chỉ định. |

## GPIO

Tạo pattern drive HIGH/LOW theo chế độ GPIO, giữ đủ lâu cho phần plateau và tạo cạnh lặp lại khi đo quá độ. Cố định pull-up/pull-down, drive strength, slew setting, tải và điểm probe theo board.

| Dòng | Tham số | Ký hiệu | Thuật toán |
| ---: | --- | --- | --- |
| 2 | High-Level Voltage | VIH | Đo plateau HIGH tại chân nhận hoặc mức HIGH đầu ra dưới tải nếu EE Test Plan chọn tiêu chí driver. |
| 3 | Low-Level Voltage | VIL | Đo plateau LOW tại chân nhận hoặc mức LOW đầu ra dưới tải nếu EE Test Plan chọn tiêu chí driver. |
| 4 | Overshoot | Vmax | Tìm `Vpk+` của GPIO trong cửa sổ quá độ và so với định nghĩa đỉnh của profile. |
| 5 | Undershoot | Vmin | Tìm `Vpk−` của GPIO trong cửa sổ quá độ và so với định nghĩa đáy của profile. |
| 6 | Rise Time | tr | Đo `t_r` trên cạnh lên GPIO theo ngưỡng của thiết bị dưới tải đã chốt. |
| 7 | Fall Time | tf | Đo `t_f` trên cạnh xuống GPIO theo ngưỡng của thiết bị dưới tải đã chốt. |
| 8 | Monotonic |  | Tính độ đảo cạnh lên/xuống GPIO trong cửa sổ và dung sai của profile. |
