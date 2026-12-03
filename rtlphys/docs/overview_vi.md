# rtlphys — đánh giá chất lượng RTL có tính đến vật lý (physical-aware)

## 1. Mục tiêu

Ở các node dưới 10 nm, độ trễ của một path không còn chỉ do số tầng logic quyết định: điện trở và
điện dung của dây (phụ thuộc vào vị trí cell sau placement) chiếm phần lớn. `rtlphys` trả lời ba
câu hỏi cho một khối RTL **trong vài giây đến vài phút, không cần chạy synthesis + technology
mapping cho node đích**:

1. Khối này chạy được tần số bao nhiêu, phần nào do logic, phần nào do dây?
2. Path nào critical, và nó đi qua những dòng RTL nào?
3. Có nguy cơ congestion không, và dòng RTL nào sinh ra vùng dây dày?

`rtlphys` không thay thế `rtlq`. Hai công cụ bổ sung nhau:

| | `rtlq` | `rtlphys` |
|---|---|---|
| Mô hình | đồ thị timing từ RTL, delay theo độ sâu logic tổ hợp (mô hình cell ASAP7/NanGate45/Sky130) | netlist BOG được đặt thật (DREAMPlace) và đo thật (OpenSTA) |
| Dây | không có (hoặc hệ số trung bình) | RC theo từng net, từ vị trí cell |
| Congestion | không có | bản đồ RUDY, cross-probing tới dòng RTL |
| Thời gian | < 1 s đến ~30 s | ~20 s (khối nhỏ) đến vài phút (100k cell) |
| Dùng khi | so sánh nhanh nhiều phương án RTL | kiểm tra một khối trước khi giao cho synthesis/P&R |

## 2. Flow

```
 RTL (Verilog / SystemVerilog)
   │  Yosys + yosys-slang + script rtlphys
   ▼
 Pseudo netlist dạng BOG (bit-level operator graph)
   - SOG (AND/OR/XOR/MUX/NOT) mặc định; AIG / XAG / AIMG là các biến thể
   - không technology mapping: mỗi cổng BOG được gắn 1:1 với một cell chuẩn (INV, AND2, XOR2,
     MUX = INV + AO22 ...) để có footprint, điện dung chân và bảng delay thật
   - flip-flop mang tên thanh ghi RTL (u_ctrl.r_cnt[3]$_DFF_PN0_), mỗi cell giữ file:line
   │  OpenROAD: floorplan tự động (utilization 60 %, tỉ lệ 1:1 như RTL Architect)
   ▼
 DREAMPlace: global placement → legalization → detailed placement
   - bản đồ congestion RUDY (cầu dây ngang / dọc chia cho sức chứa track của LEF)
   - heatmap, hotspot, mật độ chân
   │  OpenROAD trên vị trí cell của DREAMPlace
   ▼
 RC extraction theo placement
   - cây Steiner cho từng net, RC theo từng lớp kim loại của PDK → SPEF
   - repair_design (buffer / sizing theo mục tiêu slew, fanout như netlist đã synthesis)
   ▼
 OpenSTA (HeteroSTA nếu có thư viện; OpenTimer chạy thử nghiệm)
   - WNS / TNS / chu kỳ tối thiểu, top path; chạy lại với RC dây = 0 để tách phần trễ do dây
   - xuất netlist + SPEF + SDF + SDC cho bất kỳ STA nào
   ▼
 Hiệu chỉnh (calibration) → dự đoán chu kỳ cho thiết kế đã synthesis + P&R
   ▼
 LLM (Claude): đọc kết quả, đọc RTL qua tool, đánh giá và đề xuất kỹ thuật RTL restructuring
   - pipeline, retiming, chia mux rộng, one-hot thay binary, cây cân bằng thay chuỗi,
     nhân bản thanh ghi fanout lớn, đưa logic ra khỏi cone critical ...
   - tuỳ chọn: kiểm chứng đề xuất bằng cách chạy lại flow trên bản sao RTL đã sửa
   ▼
 Báo cáo text / HTML / JSON + ứng dụng desktop
```

Về "RC extraction": DREAMPlace chỉ cho vị trí cell (DEF). Phần trích RC được OpenROAD làm trên
chính vị trí đó (`estimate_parasitics -placement`), ghi ra `sta/final.spef`. Kiểm tra độc lập:
`sta` đọc lại netlist + SPEF + SDC cho đúng cùng con số với flow.

## 3. Ứng dụng desktop (`rtlphys gui`)

Cửa sổ native (pywebview), không server, không mở cổng mạng:

* **Overview** — chu kỳ dự đoán (logic / dây), WNS / TNS, congestion, kích thước netlist,
  thời gian từng bước, danh sách dòng RTL trên path critical và trong vùng congestion, đường dẫn
  bộ file STA (netlist / SPEF / SDF / SDC).
* **Layout & congestion** — heatmap RUDY (max H/V, H, V, mật độ chân), vẽ path critical đang chọn
  lên layout; **bấm một bin → danh sách dòng RTL có cell nằm trong bin đó → bấm để mở code**.
* **Critical paths** — bảng path (slack, delay cell, RC dây, ảnh hưởng của dây, số tầng, độ trải
  trên die), chi tiết từng stage với `file:line`.
* **RTL** — trình xem source, tô đỏ dòng nằm trên path critical, tô cam dòng nằm trong hotspot;
  bấm một dòng → các path đi qua nó, các bin nóng chứa cell của nó; mở trong VS Code.
* **LLM review** — chạy đánh giá của Claude, hiển thị findings và đề xuất (before / after), có
  đánh dấu đề xuất nào đã được kiểm chứng bằng cách chạy lại flow; hoặc copy prompt cho LLM khác.
* **Run** — chọn file / file list, top, clock, dạng netlist, utilization, chạy flow (trong WSL)
  và tự mở kết quả.

## 4. Kiểm chứng với synthesis thật (IP I2C, `apb_i2c`, 1453 flip-flop)

So sánh **thứ tự critical** của các nhóm thanh ghi (slack xấu nhất mỗi thanh ghi RTL), ghép tên
thanh ghi giữa hai bên. Mốc tham chiếu chỉ là bước synthesis (không cần routing):

| tham chiếu | dạng rtlphys | tương quan hạng | trùng top-10 | thanh ghi tệ nhất của tham chiếu đứng hạng ở rtlphys |
|---|---|---:|---:|---:|
| Vivado 2022.2 synthesis (FPGA, chỉ đối chiếu ngoài) | SOG | 0.92 | 50 % | 15 |
| | ABC | 0.95 | 60 % | 3 |
| | ABC + repair_timing | 0.92 | 50 % | 2 |
| ORFS post-synthesis (ASAP7, `1_synth`) | SOG | 0.86 | 10 % | 30 |
| | ABC | 0.91 | 20 % | 44 |
| | ABC + repair_timing | 0.91 | 20 % | 34 |
| *mốc nền: Vivado so với ORFS* | – | *0.87* | *70 %* | *3* |

* Thứ hạng tổng thể của rtlphys khớp với synthesis ở mức **ngang hoặc cao hơn** mức hai công cụ
  synthesis khớp với nhau (0.87).
* **Tập path critical** đúng: 80–90 % trong 10 nhóm đầu của rtlphys nằm trong tập gần-critical
  (≤ 10 % chu kỳ so với WNS) của ORFS.
* **Thứ tự chính xác ở đỉnh không ổn định**, kể cả giữa hai công cụ synthesis: Vivado và ORFS
  chọn hai thanh ghi tệ nhất khác nhau. Không nên đọc "path số 1" như một sự thật tuyệt đối.
* Congestion không so được với bước synthesis (chưa có placement). So với placement của ORFS (bước
  global placement, không routing): tổng chiều dài dây −4 % đến +10 %, mật độ RUDY trung bình
  ±10 %; với global router của OpenROAD trên placement của mỗi bên: wirelength +8.5 %, tổng nhu
  cầu track +4.9 %, cả hai không overflow.

Chi tiết và các design khác (gcd, aes, DMA, DDR4): `docs/validation.md`.

## 5. Giới hạn

* SOG giữ nguyên cấu trúc RTL (chuỗi `if/else if`, barrel shifter, chuỗi so sánh) nên bi quan
  và đôi khi đẩy một path cấu trúc nặng lên đầu; dạng ABC hoặc ensemble `sog,abc:timing` sát hơn.
* Hiệu chỉnh mới dựa trên 4 design ASAP7; nên thêm điểm chuẩn từ chính flow của bạn.
* Đồng hồ lý tưởng (không CTS); false / multicycle path chỉ khi có trong SDC.
* Thiết kế SystemVerilog lớn: bước netlist qua YoWASP (WebAssembly) chậm; `wsl/setup_slang.sh`
  cài plugin slang cho Yosys native.
