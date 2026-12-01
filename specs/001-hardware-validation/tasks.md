# Tasks · Hardware Validation Tool

Mục tiêu M0–M1 là ghép demo I2C đã chạy với GUI và Excel trên Windows. Người 1 phụ trách kết nối scope/board, phân tích waveform, tích hợp, GUI, Excel và AI. Người 2 phụ trách extract netlist và mapping. Nhóm có tổng cộng **3 người**; Người 3 phụ trách review và nghiệm thu trước khi tích hợp vào nhánh chính. Các ô dưới đây theo dõi **công việc bàn giao và nghiệm thu**; demo I2C của nhóm là đầu vào để tái sử dụng.

Đọc [đặc tả](spec.md), [kế hoạch](plan.md), [kiến trúc](architecture.md), [mô hình dữ liệu](data-model.md), [hợp đồng](contracts/interfaces.md), [quyết định kỹ thuật](research.md) và [kịch bản nghiệm thu](quickstart.md). Đường dẫn trong từng task tính từ gốc repo. Tên file ứng dụng dự kiến theo plan; khi đưa demo/extractor vào repo, giữ logic hiện có và nối qua adapter.

**Cách nhận việc.** Mã US cho biết user story; M0–M5 cho biết thứ tự bàn giao thực tế. Dấu `[P]` chỉ các việc có thể làm ở file riêng sau khi đầu vào được nêu đã sẵn sàng. [Fixture I2C v1](contracts/i2c-handoff.json) đã có graph, mapping, profile, capture và expected_analysis. Các giới hạn trong đó là dữ liệu thử.

**Phân công review.** Người 3 kiểm tra đầu ra của Người 1 và Người 2, chốt tiêu chí với EE, đối chiếu phép đo tay và tổng hợp bằng chứng. Nếu Người 3 trực tiếp sửa một phần, một trong hai thành viên còn lại review thay đổi đó. Người 1 thực hiện lần lượt các phần scope, analysis, GUI và report theo phụ thuộc. Dấu [P] chỉ công việc có thể làm song song với người khác khi đầu vào sẵn sàng.

**Trạng thái M1.** Hoàn thành theo [xác nhận phép đo I2C thực tế ngày 2026-11-28](../../tests/lab/i2c-acceptance.md). Các ô task theo dõi bằng chứng và đầu ra riêng của từng việc.

[Sổ theo dõi lỗi đo phần cứng](measurement-issues.md) ghi các lỗi đã phát hiện, ca tái hiện và bằng chứng kiểm thử sau khi sửa.

## Phase 1 · Setup và bàn giao đầu vào (M0)

- [ ] T001 [P] Người 1 — Bàn giao một capture từ demo đang chạy tại `tests/fixtures/i2c_demo/`. Gom các file `.dat` và ảnh waveform của cùng acquisition vào một thư mục. Tên file `.dat` thể hiện vai trò SCL/SDA; replay đọc thời gian và điện áp từ dữ liệu trong file. Xuất một ảnh cho từng phép đo, hiển thị tên bài, kênh, mốc hoặc vùng đo, ngưỡng khi áp dụng, số đo gốc và đơn vị để reviewer đối chiếu thủ công. Ghi model, firmware, điểm vào và revision của demo trong ghi chú bàn giao chung.
- [ ] T002 [P] Người 2 — Chọn một export Cadence Design Entry HDL đại diện; tại `tests/fixtures/cadence/expected_graph.json` ghi file nguồn, phiên bản export, refdes/pin/net do EE đối chiếu. Dùng cấu trúc board_graph của fixture I2C để thống nhất kiểu trả về sớm.
- [ ] T003 Người 1 — Chuẩn bị package Python 3.12 x64 trên Windows, phụ thuộc GUI/VISA/Excel, nhóm test và marker lab tại `pyproject.toml`. Tạo `tests/integration/test_handoff_fixture.py` đọc trực tiếp fixture v1, kiểm tra liên kết capture, channel, test ID và hai mốc dự kiến.
- [ ] T004 [P] Người 3 — Với EE chốt device, tốc độ, bài setup và một bài điện áp áp dụng, dòng LSIO/EE Plan, mốc cạnh, đơn vị, giới hạn device và dung sai đối chiếu tool cho M1 tại `tests/lab/i2c-acceptance.md`. Ghi nguồn riêng cho từng giới hạn.

## Phase 2 · Hợp đồng dùng chung (M0)

- [ ] T005 [P] Người 1 — Định nghĩa ScopeInfo, Capture, DecodeEvent và AnalysisResult tại `src/hw_validation/contracts/measurement.py` theo fixture. “Mỗi lần arm có capture_id mới.” “Dùng cùng trục thời gian với waveform.” Giữ thời gian bằng giây, volt đã scale, mẫu gốc, event/range và ngưỡng cho từng marker.
- [ ] T006 [P] Người 2 — Định nghĩa BoardGraph, pin, net và nguồn/cảnh báo tại `src/hw_validation/contracts/netlist.py`. “Một net nối nhiều pin. Giữ cả refdes khi nhiều device cùng part number.” Dùng ID net ổn định trong revision nguồn.
- [ ] T007 Người 1 — Định nghĩa profile, mapping và recipe v1 tại `src/hw_validation/contracts/configuration.py`. “test_id duy nhất trong profile.” “Kênh vật lý phải tồn tại; khi đổi scope, đánh dấu mapping mất hiệu lực.” “Step có thứ tự và đích board.” Giữ schema_version, nguồn, revision và xác nhận.
- [ ] T008 Người 1 — Ghép T005–T007 tại `src/hw_validation/workflow/replay.py`. Nạp fixture JSON v1 và đọc capture T001 trực tiếp từ các file `.dat`. Báo lý do khi phiên bản fixture hoặc định dạng capture chưa được hỗ trợ. Dùng chung hợp đồng cho adapter live và replay. Tại `src/hw_validation/reports/run_store.py`, lưu mảng `.npy` và ảnh theo từng run trong thư mục output của board. Lưu snapshot, preamble, transcript và liên kết bằng chứng trong báo cáo của run. Cho chọn xuất thêm `manifest.json` cùng hash mẫu; mặc định tắt. Kiểm tra độ dài và chất lượng trước analysis. “Ghi trên file tạm rồi thay thế sau khi kiểm tra.”
- [ ] T009 Người 3 — Chạy fixture offline và đối chiếu từng đầu ra T005–T008 trong `tests/integration/test_i2c_handoff.py`. U2 pin 3/4 nối BUS_CLK/BUS_DATA; 120 và 80 ns cho 80 ns FAIL; mốc CH2 410 ns, CH1 490 ns; byte địa chỉ Incomplete. Với capture demo T001, kiểm tra replay đọc đúng kênh, trục thời gian và điện áp từ `.dat`, rồi đối chiếu thủ công mốc hoặc vùng đo, ngưỡng, số đo và đơn vị với ảnh của từng bài. Đối chiếu cả phần BoardGraph do Người 2 phát triển.

## Phase 3 · US1 — Manual và tự cấu hình scope (P1, M1)

**Nghiệm thu độc lập.** Với profile đã duyệt, gắn hai probe và nhập lệnh trên board khi Armed. Scope tự hoàn tất capture, hai kênh cùng acquisition, có số đo và source ID. Timeout phải giữ đúng trạng thái cùng nguyên nhân. Manual dùng được khi chưa có netlist. FR-004–008, FR-028.

- [ ] T010 [P] [US1] Người 1 — Bọc driver demo bằng PyVISA Ethernet tại `src/hw_validation/instruments/tek_mso.py`; nhận IP/resource người dùng nhập, đọc model và kênh vật lý kể cả kênh tắt, tối đa CH8, xử lý reconnect và capability chưa biết.
- [ ] T011 [US1] Người 1 — Làm giao diện tiếng Anh cho connect/retry, chọn device/profile, xác nhận probe, console board và Armed/Stop tại `src/hw_validation/gui/manual.py`, dùng scope giả lập và mapping fixture để kiểm tra trước khi nối driver.
- [ ] T012 [US1] Người 1 — Từ profile cấu hình scale, probe, timebase, độ phân giải và trigger, đọc lại cấu hình; arm single, xác nhận ready, chờ acquisition mới và lấy mọi kênh khi record đã dừng tại `src/hw_validation/instruments/acquisition.py`. Kiểm tra encoding, byte order, thiếu mẫu, clipping; đọc native measurement đã chọn cùng source, gate và unit.
- [ ] T013 [US1] Người 1 — Nối console board UART và TCP tùy profile trong `src/hw_validation/instruments/board_console.py`, hỗ trợ line ending, prompt/điều kiện kết thúc, response bị chia gói, timeout và transcript.
- [ ] T014 [US1] Người 1 — Nối driver, console, replay và analyzer qua `src/hw_validation/workflow/run_service.py`. Một owner cho thiết bị, I/O ngoài UI thread; configure → Armed → gửi command → capture → evaluate. Stop bỏ bước sau, giữ bài đã xong, bỏ event muộn của run cũ và báo trạng thái lệnh chưa xác minh. Dùng analyzer fixture cho smoke test, thay bằng T020/T025 trong M1.
- [ ] T015 [US1] Người 3 — Kiểm tra scope 4/6/8/>8 kênh bằng adapter giả, đổi CH6 sang máy 4 kênh, Unknown/Retry, timeout, mất Ethernet và capture cũ tại `tests/integration/test_manual_acquisition.py`. Trên scope lab ghi thứ tự ready/command/capture và giá trị cùng capture vào `tests/lab/i2c-acceptance.md`.

## Phase 4 · US2 — Tiêu chí theo device và đánh giá (P1, M1 và M3)

**Nghiệm thu độc lập.** Đổi nguồn JSON/form và điều kiện device, xem nguồn và ngưỡng hiệu lực, chạy dãy số biết trước. Bài ngoài danh mục không được tự thêm, bài thiếu giới hạn giữ nguyên và ghi INCONCLUSIVE. FR-002–003, FR-013–019.

- [ ] T016 [US2] Người 1 — Viết các ca đúng biên, vi phạm, thiếu dữ liệu và hai giới hạn tại `tests/unit/test_verdict.py`. Gồm 120/80/110 ns với min 100 ns, biên nghiêm ngặt, đổi đơn vị, hai sự kiện cùng độ lệch và trường hợp làm tròn có thể đảo verdict.
- [ ] T017 [US2] Người 1 — Nhập JSON và kiểm tra device, mode/tần số, nguồn, độ tương thích đơn vị, toán tử, ngưỡng logic/cạnh, giới hạn bài và version tại `src/hw_validation/profiles/device_profile.py`. “Snapshot cố định trước arm. Hai nguồn mâu thuẫn cần quyết định có ghi lại.”
- [ ] T018 [US2] Người 1 — Cùng EE phân loại dòng áp dụng/tham khảo/tính toán/cần phương pháp khác tại `src/hw_validation/profiles/lsio_catalog.py`. “Giữ từng dòng nguồn.” Giữ hash/sheet/dòng/Function của LSIO; chốt trước bài I2C ở M1 và bổ sung các tổ hợp M3 theo device/mode/tốc độ, đối chiếu EE Test Plan nếu có.
- [ ] T019 [US2] Người 1 — Dùng chung validator cho form nhập tay, hiển thị VIH/VIL và ngưỡng timing khi áp dụng, xử lý xung đột và cho xác nhận danh mục theo board tại `src/hw_validation/gui/profile_editor.py`. Khóa danh mục cho lượt đo hiện tại.
- [ ] T020 [US2] Người 1 — Triển khai quy đổi đơn vị, lọc sự kiện hợp lệ và verdict tại `src/hw_validation/analysis/verdict.py`. “Một sự kiện đủ để đánh giá.” “Nếu bằng nhau, chọn sự kiện sớm nhất để zoom có thể tái lập.” Min lấy nhỏ nhất, max lấy lớn nhất, hai biên chọn vi phạm lớn nhất hoặc khoảng cách nhỏ nhất khi đạt. “Lưu giá trị trước làm tròn.” Tách trạng thái/overall verdict, giữ FAIL đã có bằng chứng khi dừng; overall PASS chỉ khi mọi bài áp dụng hoàn tất và đạt.
- [ ] T021 [US2] Người 3 — Chạy JSON và form với hai nguồn mâu thuẫn, thiếu ngưỡng/giới hạn, bài chỉ tham khảo và datasheet thêm bài ngoài phạm vi tại `tests/integration/test_device_profile.py`; kiểm cả giá trị đại diện và lý do theo T016.

## Phase 5 · US3 — Waveform, Decode và bằng chứng (P1, I2C ở M1, mở rộng ở M3)

**Nghiệm thu độc lập.** Replay fixture, bật/tắt Decode, pan/zoom, chọn kết quả để thấy đúng cạnh, ngưỡng và trường bị cắt. Dữ liệu chỉ có NACK phải giải thích được vì sao bài timing cần ACK chưa có kết luận. FR-016, FR-020–023, FR-029–030.

- [ ] T022 [US3] Người 1 — Lập bộ capture biết trước cho START, địa chỉ 0x50 Write, byte, ACK/NACK, repeated START, STOP và byte bị cắt tại `tests/fixtures/i2c_decode/cases.json`; gồm ca cần ACK chỉ có NACK.
- [ ] T023 [US3] Người 1 — Từ expected_analysis dựng bảng, đồ thị và hàng Decode chung trục tại `src/hw_validation/gui/waveform.py`. Bật/tắt, pan/zoom, chọn byte và chọn hàng tệ nhất; chỉ giảm mẫu khi vẽ, chỉ rõ lý do nếu thiếu bằng chứng.
- [ ] T024 [US3] Người 1 — Bọc decoder I2C của demo tại `src/hw_validation/analysis/i2c_decode.py`, ghép trường với kênh/thời gian, xử lý thiếu config/mapping và partial frame. “Capture bị cắt vẫn giữ trường đã hoàn chỉnh.”
- [ ] T025 [US3] Người 1 — Bọc phép đo setup và bài điện áp T004 đã chốt tại `src/hw_validation/analysis/i2c.py`. Dùng thresholds/phương pháp của device, giữ marker cho mỗi ứng viên, dùng T020 chọn một giá trị tệ nhất; timing và voltage có verdict riêng. Nội dung protocol dùng để chọn sự kiện. Khi phép đo cần tự xác định Top/Base, gọi [thuật toán histogram dùng chung](measurement-algorithms.md#top-và-base-theo-histogram).
- [ ] T026 [US3] Người 1 — Ghép kết quả live/replay với cửa sổ chính và ảnh PNG từng bài tại `src/hw_validation/gui/evidence.py`; chọn GUI hoặc screenshot scope của đúng acquisition. Ghi lý do thiếu ảnh, giữ nguyên số đo.
- [ ] T027 [US3] Người 3 — Tại `tests/integration/test_waveform_evidence.py` kiểm tra mốc 410/490 ns, ACK thiếu, byte partial, hai biên và chọn nhãn sau khi zoom. Cùng Người 1 đo tay trên capture demo thật và ghi hai giá trị, event, ngưỡng và dung sai vào `tests/lab/i2c-acceptance.md`.
- [ ] T028 [US3] Người 1 — Hoàn thiện các bài I2C đã chốt tại `src/hw_validation/analysis/i2c.py`. Ở M3, thêm bộ đo/decoder cho GPIO, UART, SPI và QSPI tại `src/hw_validation/analysis/gpio.py`, `src/hw_validation/analysis/uart.py` và `src/hw_validation/analysis/spi.py`. Khai báo tín hiệu, mode, clock/baud/parity/độ rộng và phương pháp theo T018; trả cùng contract. GPIO hiển thị các sự kiện cạnh/mức áp dụng.
- [ ] T029 [US3] Người 1 — Triển khai bài đã chốt theo mode/tốc độ và điều kiện capture cho I3C, JTAG, MDIO tại `src/hw_validation/analysis/i3c.py`, `src/hw_validation/analysis/jtag.py`, `src/hw_validation/analysis/mdio.py`; xác định clock/data/chiều truyền và trường quan sát được theo profile.
- [ ] T030 [US3] Người 1 — Triển khai các tổ hợp đã chốt cho RGMII, NCSI, LTPI, VGA tại `src/hw_validation/analysis/rgmii.py`, `src/hw_validation/analysis/ncsi.py`, `src/hw_validation/analysis/ltpi.py`, `src/hw_validation/analysis/vga.py`. Xác định kênh đồng thời, cạnh/sync và trường có thể hiển thị cho từng mode. Báo khi cần phương pháp bổ sung.
- [ ] T031 [US3] Người 1 — Cho chọn interface/mode trong cả Auto và Manual, nối analyzer từ T028–T030 và hiển thị khả năng đo/decode, các kênh/cấu hình còn thiếu tại `src/hw_validation/gui/interface_capabilities.py`. Người 1 bổ sung preset scope tương ứng từng mode tại `src/hw_validation/instruments/interface_setup.py`.
  Nối cấu hình Timing uncertainty Auto/Manual, phương pháp ước tính, margin và
  cảnh báo của các bài timing vào GUI và báo cáo cho từng interface theo FR-031–FR-033.
- [ ] T032 [US3] Người 3 — Với mỗi tổ hợp được công bố, kiểm tra mọi bài và từng mode Decode bằng capture có nội dung biết trước; đối chiếu nhãn, giá trị và hai đầu khoảng, đo tay cùng sự kiện. Ghi kết quả theo từng đợt M3 tại `tests/lab/interface-matrix.md`; bao phủ đủ 12 interface và liên kết run ID.
  Đối chiếu các ca timing theo SC-011 trên từng interface, gồm PASS đủ margin,
  PASS có cảnh báo, FAIL và PASS thiếu dữ liệu ước tính.

## Phase 6 · US4 — Auto từ netlist và chuỗi lệnh (P1, M2)

**Nghiệm thu độc lập.** Import export mẫu, chọn refdes trên diagram, xác nhận probe/recipe, chạy Auto với adapter replay hoặc board thật. Đối chiếu các pin và trình tự trigger; khi replay cùng đầu vào với Manual, kết quả và mốc đo trùng nhau. FR-009–012, FR-028.

- [ ] T033 [P] [US4] Người 2 — Nối extractor đang làm với BoardGraph tại `src/hw_validation/profiles/cadence_netlist.py`. Đối chiếu T002, nhiều pin cùng net và hai refdes cùng part; trả lỗi kèm vị trí nguồn khi export chưa hỗ trợ hoặc kết nối chưa xác định.
- [ ] T034 [P] [US4] Người 1 — Dùng board_graph fixture để dựng diagram chọn device, pin/net và xác nhận signal → kênh/recipe tại `src/hw_validation/gui/device_diagram.py`. Kiểm tra U2 pin 3/4 ngay cả khi extractor thật đang phát triển.
- [ ] T035 [US4] Người 2 — Đề xuất mapping theo pin/net và nhóm bus của các interface được thêm ở M3 tại `src/hw_validation/profiles/net_mapping.py`. Giữ các ứng viên chưa xác định cho người dùng sửa; đánh dấu kênh đã mất sau reconnect.
- [ ] T036 [US4] Người 1 — Tạo thư viện recipe theo interface và adapter import script khai báo tại `src/hw_validation/profiles/recipes.py`; preview từng command sau thay bus/device, bước đo, prompt/timeout, xác nhận hoặc báo trường thiếu. Thử recipe board `i2cdetect -y 1` trên board hỗ trợ.
- [ ] T037 [US4] Người 1 — Ghép graph thật, mapping, recipe và cùng RunService/console tại `src/hw_validation/workflow/auto.py`; chỉ gửi sau Armed, hiển thị tiến độ, khóa command Manual cạnh tranh, lưu kết quả trước Stop, báo trạng thái bước bị ngắt.
- [ ] T038 [US4] Người 3 — Dùng export, script import và transcript mẫu kiểm tra diagram, mapping mơ hồ, timeout, Stop và parity cùng capture/profile qua hai mode tại `tests/integration/test_auto_run.py`. Ghi rõ bước đang chờ board và bước chưa chạy. Kiểm tra cả phần điều khiển scope/console do Người 1 thực hiện.

## Phase 7 · US5 — Excel report và EE Test Plan (P1, report M1, workbook dự án M2)

**Nghiệm thu độc lập.** Từ một run đã lưu, mở report, đối chiếu số đo, ảnh và nguồn ở từng dòng. Với EE Test Plan, xác nhận các ô đích rồi mở lại bản kết quả trong Excel; tiêu chí gốc, công thức và hình ngoài vùng ghi còn nguyên. FR-022–025, FR-028.

- [ ] T039 [P] [US5] Người 1 — Xuất Excel mới bằng openpyxl từ snapshot tại `src/hw_validation/reports/excel_report.py`; dùng expected_analysis fixture trước. Ghi bài đã chạy/chưa xong, value, unit, limits, verdict, state, reason, IDs và liên kết tương đối đến ảnh/data.
- [ ] T040 [P] [US5] Người 3 — Chọn một mẫu EE Plan có công thức/ảnh và ghi vùng tiêu chí, vùng ghi, vùng phải bảo toàn tại `tests/fixtures/ee_plan/expected_cells.json` để so độc lập với writer.
- [ ] T041 [US5] Người 1 — Nối nút xuất report với run/ảnh T026 tại `src/hw_validation/gui/report_export.py`; cho chọn thư mục, báo thành công sau khi mở lại được XLSX, retry từ cùng run. Đây là điểm cuối luồng demo M1.
- [ ] T042 [US5] Người 1 — Import tiêu chí EE Plan và hiển thị mapping test_id ↔ sheet/ô tiêu chí/ô kết quả cần xác nhận tại `src/hw_validation/profiles/ee_plan.py`. Dùng validator US2, bắt mapping trùng, merged cells và vùng đích chồng tiêu chí.
- [ ] T043 [US5] Người 1 — Tạo bản kết quả của EE Plan, cập nhật đúng ô OOXML tại `src/hw_validation/reports/ee_plan_writer.py`; kiểm tra fingerprint trước ghi, bảo toàn các part khác, xử lý file khóa/nguồn thay đổi và cho chọn đích mới.
- [ ] T044 [US5] Người 3 — Trong `tests/integration/test_excel_evidence.py`, đối chiếu GUI/Excel với 80 ns FAIL và PNG đúng ID ở M1. Ở M2 mở bản EE Plan trong Excel, so file gốc, part ngoài vùng ghi, công thức/ảnh và khóa file; chuyển thư mục run, sửa spec nguồn và tái lập verdict từ snapshot.

## Phase 8 · US6 — AI hỗ trợ kỹ sư (P2, M4)

**Nghiệm thu độc lập.** Trích spec từ tài liệu chứa giá trị đã biết, kiểm tra nguồn và sửa đề xuất. Đề xuất chưa duyệt không đi vào run; khi OpenAI không khả dụng, profile đã duyệt vẫn chạy. FR-026–027.

- [ ] T045 [P] [US6] Người 2 — Tạo mẫu device/netlist/tài liệu có đáp án về trang/ô, pin/net và trường còn thiếu tại `tests/fixtures/ai/expected_proposals.json` để reviewer kiểm độc lập với model.
- [ ] T046 [P] [US6] Người 1 — Triển khai adapter OpenAI cho phần tài liệu được chọn tại `src/hw_validation/profiles/openai_proposals.py`. Trả đề xuất spec, mapping, scope setup và recipe có nguồn; bắt timeout/refusal, giữ API key ngoài log và gói bằng chứng.
- [ ] T047 [US6] Người 1 — Thêm xem/sửa/duyệt ở `src/hw_validation/gui/proposal_review.py`, đưa bản đã duyệt qua cùng validator vào snapshot. “Chỉ bản xác nhận được đưa vào profile hoặc recipe.” Người 1 đối chiếu ngưỡng, đơn vị và tính khả thi của setup với phương pháp đo đã chốt.
- [ ] T048 [US6] Người 3 — Dùng đáp án tài liệu và phản hồi API giả lập tại `tests/integration/test_ai_confirmation.py`; thử trước/sau xác nhận, mất nguồn, API offline, sửa đề xuất sau khi run bắt đầu. So verdict với replay xác định và xác nhận không gửi command từ đề xuất chưa duyệt.

## Phase 9 · Tích hợp và nghiệm thu phát hành (M5)

- [ ] T049 Người 1 — Mở GUI hoặc CLI từ `src/hw_validation/__main__.py` và công khai API Python cục bộ tại `src/hw_validation/workflow/api.py`. GUI/CLI/API gọi chung prepare/start/stop/results/export, CLI trả JSON có run ID và đường dẫn bằng chứng; thử Stop khi thiết bị bận.
- [ ] T050 Người 1 — Cùng Người 3 kiểm tra và chạy Manual và Auto trên **mỗi** MSO64B/MSO66B, lưu model/firmware, capture, config, timeout/reconnect và kết quả cho cả bốn tổ hợp trong `tests/lab/model-mode-matrix.md`. Với đúng record, kênh, sự kiện, ngưỡng và đơn vị, ghi cặp số tool/cursor và dung sai đã chốt.
  Với Timing uncertainty, kiểm tra Auto đọc đúng cấu hình thực và đối chiếu
  với Manual và replay dùng cùng thông số. Lưu giá trị ước tính, margin, cảnh
  báo hoặc lý do thiếu kết quả theo SC-011 cho các interface công bố.
- [ ] T051 Người 1 — Chạy toàn bộ luồng Windows từ entry point, record dài/nhiều kênh, Stop, replay và Excel trên máy review theo `specs/001-hardware-validation/quickstart.md`. Kiểm tra nhãn, lỗi và trạng thái GUI bằng tiếng Anh, GUI phản hồi và analysis giữ độ phân giải gốc.
- [ ] T052 Người 3 — Đối chiếu SC-001–011 ở `tests/lab/release-evidence.md`: ma trận hai model/hai mode, đủ 12 interface và từng tổ hợp công bố, parity, verdict biên/thiếu, zoom, truy xuất, netlist/Excel, AI, lỗi/dừng, Decode và cảnh báo timing trên từng interface. Ghi ca mô phỏng và ca lab riêng, bằng chứng còn thiếu cùng kết quả review trước tích hợp. Người 3 tổng hợp kết quả review; Người 1 và Người 2 cung cấp log và giải thích phần mình phụ trách.

## Phụ thuộc và chiến lược bàn giao

| Mốc | Đầu vào → việc ghép và điều kiện bàn giao |
|---|---|
| M0 | Người 1 làm T001 rồi T003, Người 2 làm T002, Người 3 làm T004 và trao đổi mốc đo với Người 1. Sau setup, Người 1 làm T005 rồi T007 song song với Người 2 làm T006; khi đủ hợp đồng thì T008 → Người 3 kiểm T009. Fixture v1 dùng ngay để chuẩn bị ba phần. |
| M1 · MVP | Sau M0, ghép **US1 + phần I2C của US2/US3 + Excel chuẩn của US5**. T010/T012/T013 và T011 → T014; T017–T020 + T024 → T025; T023/T025 → T026; T026/T039 → T041. Dùng T015/T021/T027 và phần report chuẩn của T044 để review một lượt Manual thật từ command đến Excel. |
| M2 | US4 dùng hợp đồng M0, có thể làm extractor sớm. T033–T036 + T014 → T037 → T038. T040 + T017/T019 → T042 → T043 → phần EE Plan của T044. |
| M3 | Sau khi ghép ổn định I2C, T018 chốt phạm vi từng đợt → T028/T029/T030 → T031/T032. T035 bổ sung mapping theo cùng tiến độ. Mỗi đợt chỉ công bố kết quả theo mode và tốc độ có bằng chứng. |
| M4 | US6 dùng schema M0 để thử ngoại tuyến. T045/T046 + đường xác nhận US2/US4 → T047 → T048. |
| M5 | Sau các mốc tích hợp tương ứng, T049–T051 cung cấp đầu vào cho T052. Reviewer chỉ xác nhận ca thiết bị thật từ số đo lab. |

## Lịch làm việc theo ba người

| Phạm vi | Người 1 | Người 2 | Người 3 |
|---|---|---|---|
| M0 | T001 → T003, sau đó T005 → T007 → T008 khi T006 sẵn sàng. | T002 → T006. | T004, sau đó T009 khi đủ đầu vào. |
| US1 | T010 → T012 → T013, T011 → T014; ghép analyzer khi US2/US3 sẵn sàng. | Tiếp tục T033 của US4 với fixture. | T015 khi luồng Manual đã ghép. |
| US2 | T016 → T017 → T018 → T019 → T020. | Chuẩn bị mapping netlist T035 sau T033. | T021 khi profile và verdict sẵn sàng. |
| US3 | T022 → T024 → T025, sau đó T023 → T026; T028–T031 theo từng đợt mở rộng. | Hoàn thiện mapping theo interface trong T035. | T027 cho I2C, T032 cho từng đợt M3. |
| US4 | T034 → T036 → T037 khi driver và mapping sẵn sàng. | T033 → T035, có thể song song với T034. | T038 sau tích hợp Auto. |
| US5 | T039 → T041 ở M1, T042 → T043 ở M2. | Cung cấp device/pin/net để đối chiếu dòng báo cáo khi cần. | T040 song song với T039; T044 theo đầu ra M1/M2. |
| US6 | T046 → T047. | T045 song song với T046. | T048 khi luồng duyệt đề xuất sẵn sàng. |

Sau M0, Người 1 ưu tiên tích hợp I2C theo M1, Người 2 làm T033 với graph fixture và Người 3 review đầu ra đã bàn giao. Các phần GUI và Excel dùng fixture để kiểm tra từng bước trước khi nối driver thật.
