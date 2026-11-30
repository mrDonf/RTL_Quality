<h1 align="center">rtlq</h1>

<p align="center">
  <b>Ước lượng critical path của RTL trong vài giây, không cần synthesis</b><br>
  Đánh giá sớm chất lượng timing của RTL do LLM sinh ra, bằng mô hình cell chuẩn ASIC, STA và lớp suy luận LLM
</p>

<p align="center">
  <a href="https://github.com/mrDonf/RTL_Quality/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/mrDonf/RTL_Quality/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey">
  <img alt="Target" src="https://img.shields.io/badge/target-ASIC%20standard%20cells-success">
</p>

---

## Mục lục

1. [Giới thiệu](#1-giới-thiệu)
2. [Tính năng](#2-tính-năng)
3. [Cách hoạt động](#3-cách-hoạt-động)
4. [Cài đặt](#4-cài-đặt)
5. [Bắt đầu nhanh](#5-bắt-đầu-nhanh)
6. [Hướng dẫn sử dụng](#6-hướng-dẫn-sử-dụng)
7. [Kết quả đo kiểm](#7-kết-quả-đo-kiểm)
8. [Hạn chế](#8-hạn-chế)
9. [Cấu trúc mã nguồn](#9-cấu-trúc-mã-nguồn)
10. [Phát triển và kiểm thử](#10-phát-triển-và-kiểm-thử)
11. [Tài liệu tham khảo](#11-tài-liệu-tham-khảo)

---

## 1. Giới thiệu

LLM viết RTL rất nhanh, nhưng muốn biết RTL đó **chạy được ở tần số nào** thì thường phải synthesis
với thư viện cell rồi chạy STA. Bước này mất từ vài phút đến hàng giờ cho mỗi ứng viên, quá chậm
nếu muốn đánh giá hàng chục phương án do LLM tạo ra.

`rtlq` trả lời câu hỏi đó **trước synthesis**:

* **đường timing nào dài nhất** (startpoint → endpoint, từng operator, kèm `file:line` trong RTL);
* **giá trị của nó**: chu kỳ clock tối thiểu, Fmax, slack, WNS/TNS theo ràng buộc clock;
* **dòng RTL nào nằm trên đường critical**: slack được chú thích lên từng dòng mã nguồn.

Một thiết kế nhỏ cho kết quả dưới 1 giây; một bộ điều khiển DDR4 hơn 460 nghìn cell cho kết quả
trong khoảng 30 giây.

Công cụ kết hợp hai thành phần:

| Thành phần | Vai trò |
|---|---|
| **Engine tất định** (phần mềm, script) | Front-end Yosys (chỉ parse và elaborate, **không** ánh xạ vào thư viện cell), đồ thị timing chính xác tới từng bit, mô hình delay theo operator dựng từ **delay cell chuẩn ASIC** của công nghệ do người dùng cung cấp, và STA đầy đủ. Mọi con số đều do engine tính. |
| **Lớp suy luận LLM** (Claude) | Đọc RTL và các đường critical để bổ sung phần mà phân tích cấu trúc không biết được: false path / multicycle path chức năng, chỗ mô hình dễ sai, đề xuất tối ưu, lỗi chất lượng RTL. Đề xuất của LLM được engine **chạy lại STA để kiểm chứng** (LLM đề xuất, công cụ xác minh). |

> **Chỉ mô hình ASIC.** Engine và các prompt LLM chỉ lập luận bằng cell chuẩn (INV, NAND/NOR, AOI/OAI,
> XOR, MUX, full adder, DFF) và các kiến trúc số học dựng từ chúng (bộ cộng parallel-prefix,
> bộ nhân Booth/Wallace). Không dùng LUT, carry chain, DSP hay bất kỳ cấu trúc FPGA nào làm tham
> chiếu để tính timing hoặc để suy luận và tổng hợp logic.

## 2. Tính năng

* **Đầu vào:** Verilog-2005 và SystemVerilog đầy đủ (package, struct, interface, `unique case`, ...)
  qua yosys-slang; file list kiểu simulator (`-f`, `+incdir+`, `+define+`); nhiều file, nhiều module.
* **Timing:** chu kỳ tối thiểu và Fmax, top-K path (mỗi endpoint một path), WNS/TNS, nhiều miền clock
  kèm báo cáo đường CDC, phát hiện vòng tổ hợp, ràng buộc input/output delay.
* **Ngoại lệ timing:** false path, multicycle path, disable timing qua cell hoặc qua `file:line`;
  khai báo bằng tham số dòng lệnh hoặc file YAML.
* **Công nghệ:** NanGate45 và Sky130 HD có sẵn (trích từ Liberty), `unit` (chuẩn hoá FO4);
  `rtlq techgen` tạo file công nghệ từ bất kỳ `.lib` nào; có thể ghi đè từng delay cell.
* **Hiệu chỉnh:** `rtlq calibrate` fit 6 hệ số có ý nghĩa vật lý theo kết quả synthesis của chính bạn,
  báo cáo sai số leave-one-out.
* **Báo cáo:** text, JSON (cho script và pipeline), HTML với mã nguồn tô màu theo slack.
* **Xếp hạng hàng loạt:** `rtlq batch` chạy song song và xếp hạng nhiều ứng viên RTL (pass@k theo timing).
* **LLM:** review có kiểm chứng (`analyze --llm`), vòng lặp tối ưu RTL có kiểm tra tương đương bằng
  mô phỏng (`optimize`), xuất prompt và ngữ cảnh cho bất kỳ LLM hoặc agent nào (`context`).
* **Tài nguyên:** mặc định dùng **tối đa 4 CPU** (affinity mask, kế thừa xuống Yosys và các worker).
* **Dễ cài:** chỉ cần Python. Yosys và front-end SystemVerilog đi kèm dưới dạng wheel WebAssembly,
  chạy giống nhau trên Linux, macOS và Windows.

## 3. Cách hoạt động

### 3.1 Tổng quan

```
 RTL (.v / .sv / file list)
   │
   ▼  Bước 1  Front-end Yosys: read_slang | read_verilog → hierarchy → proc → flatten → opt
   │          → fsm → opt_expr -mux_bool -fine → wreduce → peepopt → alumacc → memory -nomap
   │          (KHÔNG techmap/abc vào thư viện cell; chạy một lần cho cả hai biểu diễn)
   │
   ├──► Bước 2a  Biểu diễn WORD: operator ($add, $alu, $macc_v2, $mux, $pmux, $shiftx, $eq, $mem_v2, FF, ...)
   └──► Bước 2b  Biểu diễn SOG : cổng bit-level AND/OR/XOR/MUX/NOT + FF ("simple operator graph")
          │
          ▼  Bước 3  Dựng đồ thị timing chính xác tới từng bit
          │          + mô hình delay ASIC cho từng operator  ◄── file công nghệ (delay cell của bạn)
          ▼  Bước 4  STA: arrival / required / slack, top-K path, CDC, vòng tổ hợp, ngoại lệ,
          │          slack theo từng dòng RTL
          ▼  Bước 5  Hiệu chỉnh theo lớp delay + ensemble WORD/SOG → chu kỳ tối thiểu, Fmax, WNS/TNS,
          │          sai số kỳ vọng
          ├──► Báo cáo text / JSON / HTML
          └──► Bước 6  Lớp LLM: review → ngoại lệ → STA lại  |  optimize → ước lượng lại + mô phỏng
```

### 3.2 Bước 1: Front-end (Yosys, không thư viện cell)

Yosys chỉ được dùng để **hiểu RTL**: parse, elaborate tham số, làm phẳng phân cấp, gấp hằng số, tách
FSM, rút gọn độ rộng bit và gom cây cộng/nhân thành `$macc` (giống bước datapath extraction của công
cụ synthesis thương mại). Không có bước ánh xạ công nghệ nào, nên front-end chỉ tốn khoảng 1 giây
với thiết kế nhỏ. File `.sv` tự động đi qua `read_slang` (yosys-slang, hỗ trợ IEEE 1800 đầy đủ). Cả
hai biểu diễn được sinh ra trong **một lần chạy** Yosys (`design -save` / `-load`).

### 3.3 Bước 2: Hai biểu diễn bổ sung cho nhau

* **WORD:** mỗi operator RTL giữ nguyên ngữ nghĩa (một bộ cộng 32 bit là một nút), nên có thể áp dụng
  mô hình kiến trúc mà synthesis hướng timing sẽ chọn (prefix adder, Booth multiplier, ...).
* **SOG:** cùng thiết kế nhưng phân rã thành cổng logic bit-level, theo ý tưởng của MasterRTL. Biểu
  diễn này bắt được cấu trúc logic mà mức operator không thấy.

Hai kết quả được so chéo (`agreement: good / fair / poor`); khi lệch nhiều, báo cáo sẽ cảnh báo.

### 3.4 Bước 3: Đồ thị timing và mô hình delay ASIC

Phụ thuộc được theo dõi **tới từng bit** (bit *i* của bộ cộng chỉ phụ thuộc các bit ≤ *i*), nên các
"vòng giả" ở mức word thường gặp trong code LLM, như `assign c[7:1] = g | p & c[6:0]`, được xử lý đúng.
Mọi delay là tổ hợp của **delay cell** trong file công nghệ:

| Cấu trúc RTL | Mô hình (mô phỏng synthesis hướng timing) |
|---|---|
| `+`, `-`, so sánh | Bộ cộng parallel-prefix: `t(i) = PG + ⌈log2(i+1)⌉·t_AOI/OAI + XOR`. Cộng với hằng số lan truyền hằng theo từng đoạn bit (`x+1` thành prefix-AND, `63-x` chỉ còn là cổng NOT). |
| `*`, MAC (`a*b + c + ...`) | Booth radix-4, cây nén CSA Wallace/Dadda, rồi CPA prefix. Nhân với hằng số dùng shift-add theo CSD. |
| `/`, `%` | Mảng chia restoring (n tầng cộng/trừ). |
| Cây AND/OR/XOR, reduce | Cây cân bằng theo **thời gian đến** (Huffman), tín hiệu đến muộn được đặt gần gốc. |
| if/else-if, `case`, vòng `for` | Chuỗi mux ưu tiên được tái cấu trúc thành AND-OR. Mux có đầu vào hằng được rút về cổng AND/OR theo từng bit. Mux suy biến (A==B, A/~A) trở thành dây hoặc XOR. |
| Logic tổng quát | Nhìn theo AIG: cổng đảo được hấp thụ (De Morgan), áp dụng luật hấp thụ `p \| (q & ~p) = p \| q` ở cả hai cực tính, cặp AND-OR gộp thành cổng phức AOI/OAI, logic prefix có fanout nhỏ được nhân bản. |
| Dịch | Barrel shifter log2(n) tầng mux. Dịch dữ liệu hằng (`1 << addr`) được mô hình như bộ giải mã. |
| Fanout | Delay tải tuyến tính kết hợp cây buffer khi fanout lớn (lấy cảm hứng từ logical effort). Tải tính cả các chân bên trong operator word-level (select của mux 32 bit tải 32 cổng). |
| Flip-flop | clk→Q và setup, cộng mux enable và cổng reset đồng bộ nếu có. |
| Bộ nhớ | Mảng flip-flop, hoặc macro SRAM khi dung lượng vượt ngưỡng (`memory.sram_min_bits`). |

### 3.5 Bước 4: Static timing analysis

* Sắp xếp topo (Kahn). Vòng tổ hợp được phát hiện bằng Tarjan SCC, cắt vòng và báo cáo.
* Lan truyền arrival time và required time, tính slack cho mọi nút. Mỗi endpoint (nhóm theo tên tín
  hiệu, hoặc theo từng bit với `--all-bits`) giữ một path, rồi lấy top-K.
* Nhiều clock: mỗi FF thuộc một miền clock. Đường giữa các miền được báo cáo riêng (CDC); có thể
  khai báo chu kỳ cho từng clock.
* Áp dụng ngoại lệ: false path, multicycle (nhân required time), disable timing qua cell hoặc qua dòng RTL.
* Slack nhỏ nhất của các cell sinh ra từ mỗi dòng được gán lại cho dòng đó, giống ý tưởng chú thích
  slack lên mã nguồn của RTL-Timer.

### 3.6 Bước 5: Hiệu chỉnh và ensemble

Mỗi biểu diễn có 6 hệ số theo **lớp delay** (`logic`, `xor`, `arith`, `mult`, `mux`, `seq`). Kết quả
cuối là trung bình hình học có trọng số của hai biểu diễn:

```
T = exp( w·ln T_word + (1 − w)·ln T_sog )
```

Các hệ số và `w` được fit bằng Nelder–Mead trên log-error, có ridge kéo về 1.0, và báo cáo sai số
**leave-one-out**. Chỉ cần khoảng 20–30 thiết kế đã synthesis. Cách này thay thế mô hình ML hộp đen
của MasterRTL/RTL-Timer bằng một vài tham số giải thích được. File công nghệ có sẵn đã kèm bộ hiệu
chỉnh (fit trên 31 thiết kế của `examples/bench`), và báo cáo in ra **sai số kỳ vọng** tương ứng.

### 3.7 Bước 6: Lớp suy luận LLM

| Lệnh | Quy trình |
|---|---|
| `rtlq analyze --llm` | Engine tạo ngữ cảnh gồm tóm tắt, top-K path dạng bảng operator kèm `file:line`, và RTL đánh số dòng. Claude trả lời theo JSON schema (structured output) với các mục: phán quyết cho từng path (real / false / multicycle), caveat của mô hình, đề xuất tối ưu, lỗi chất lượng. Phán quyết có độ tin cậy ≥ 0.8 được chuyển thành ngoại lệ và **engine chạy lại STA**. Điều chỉnh số theo caveat bị giới hạn ±30% và báo cáo tách riêng. |
| `rtlq optimize` | Claude viết lại RTL, giữ nguyên module và cổng. Engine ước lượng lại, rồi **Icarus Verilog mô phỏng ngẫu nhiên** để so sánh tương đương với bản gốc theo từng chu kỳ. Lặp N vòng và giữ phiên bản tốt nhất đã qua kiểm tra. |
| `rtlq context` | Xuất ngữ cảnh dạng Markdown (`--with-prompt`: kèm chỉ dẫn và schema) để dùng với bất kỳ LLM hay agent nào, không cần API. |

Toàn bộ prompt nằm trong [`rtlq/prompts/`](rtlq/prompts/) (system prompt, user prompt, JSON schema),
có thể thay thế qua biến `RTLQ_PROMPTS_DIR`. Xem [`rtlq/prompts/README.md`](rtlq/prompts/README.md).

## 4. Cài đặt

**Yêu cầu:** Python ≥ 3.9. Không cần cài Yosys: wheel `yowasp-yosys` (Yosys và yosys-slang biên
dịch sang WebAssembly) được cài tự động.

### Linux / macOS

```bash
git clone https://github.com/mrDonf/RTL_Quality.git
cd RTL_Quality
./install.sh                    # tạo .venv, cài rtlq + SDK Claude, khởi động Yosys lần đầu
source .venv/bin/activate
rtlq techs                      # kiểm tra: liệt kê các công nghệ có sẵn
```

Tuỳ chọn của `install.sh` (tương tự với `install.ps1`): `NO_LLM=1` bỏ qua SDK Claude, `DEV=1` cài thêm
pytest, `VENV=~/rtlq-venv` đổi thư mục venv,
`PYTHON=python3.11` chọn trình thông dịch. Nếu máy thiếu gói `python3-venv` (Debian/Ubuntu), script tự
tạo venv không kèm pip và dùng pip của hệ thống. Lần chạy Yosys đầu tiên cần 20–60 giây để biên dịch
module WebAssembly; các lần sau dùng bản đã cache.

### Windows (PowerShell)

```powershell
git clone https://github.com/mrDonf/RTL_Quality.git
cd RTL_Quality
powershell -ExecutionPolicy Bypass -File install.ps1
.venv\Scripts\Activate.ps1
rtlq techs
```

### Cài thủ công (mọi nền tảng)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[llm]"         # bỏ [llm] nếu không dùng lớp LLM; thêm [dev] để chạy test
```

### Thành phần tuỳ chọn

| Thành phần | Dùng cho | Cài đặt |
|---|---|---|
| SDK `anthropic` | `analyze --llm`, `optimize` | `pip install -e ".[llm]"` (install script đã cài sẵn) |
| API key Claude | `analyze --llm`, `optimize` | `export ANTHROPIC_API_KEY=...` |
| Icarus Verilog | kiểm tra tương đương trong `optimize` | `sudo apt install iverilog` / `brew install icarus-verilog` |
| Yosys native | nhanh hơn bản WASM với thiết kế rất lớn | `export RTLQ_YOSYS=/usr/local/bin/yosys` (cần plugin slang nếu dùng `.sv`) |

### Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `RTLQ_CPUS` | `4` | Số CPU tối đa (tương đương `--cpus`) |
| `RTLQ_YOSYS` | wheel `yowasp-yosys` | Đường dẫn tới Yosys native |
| `RTLQ_TMPDIR` | `~/.cache/rtlq/tmp` (Linux/macOS) | Thư mục làm việc tạm. Bản WASM không truy cập được `/tmp` của máy; file nguồn trong `/tmp` được tự sao chép vào thư mục này. |
| `RTLQ_PROMPTS_DIR` | prompt đóng gói | Thư mục chứa prompt thay thế |
| `RTLQ_LLM_MODEL` | `claude-opus-5-5` | Model Claude cho lớp LLM |
| `ANTHROPIC_API_KEY` | | Khoá API Claude |
| `RTLQ_DEBUG` | | In traceback đầy đủ khi lỗi |

## 5. Bắt đầu nhanh

Các lệnh sau dùng ví dụ có sẵn trong repo:

```bash
# 1. Một file Verilog, clock 1 ns (1000 ps), công nghệ NanGate45, kèm báo cáo HTML
rtlq analyze examples/bench/alu32.v --clock 1000 --html alu32.html

# 2. Thiết kế SystemVerilog nhiều file (package, struct, include) qua file list
rtlq analyze -f examples/sv_mac/mac.f --top mac_top --clock 1500

# 3. Cùng thiết kế, công nghệ Sky130, có ngoại lệ timing, xuất JSON
rtlq analyze -f examples/sv_mac/mac.f --top mac_top --tech sky130hd \
     --exceptions examples/sv_mac/exceptions.yaml --json mac.json

# 4. Xếp hạng nhiều ứng viên RTL (ví dụ k phiên bản do LLM sinh ra)
rtlq batch examples/bench --jobs 4 --csv ranking.csv

# 5. Lớp LLM (cần ANTHROPIC_API_KEY)
rtlq analyze examples/bench/alu32.v --llm
rtlq optimize examples/bench/ripple_add32.v --top ripple_add32 --iterations 2
```

## 6. Hướng dẫn sử dụng

### 6.1 Các lệnh

| Lệnh | Chức năng |
|---|---|
| `rtlq analyze` | Ước lượng critical path của một thiết kế (lệnh chính) |
| `rtlq batch` | Phân tích song song và xếp hạng nhiều thiết kế (mỗi file một thiết kế) |
| `rtlq context` | Xuất ngữ cảnh/prompt Markdown cho LLM |
| `rtlq optimize` | Vòng lặp LLM viết lại RTL, ước lượng lại và kiểm tra tương đương |
| `rtlq techgen` | Tạo file công nghệ (delay cell) từ thư viện Liberty `.lib` |
| `rtlq calibrate` | Hiệu chỉnh mô hình theo kết quả synthesis của bạn |
| `rtlq techs` | Liệt kê các công nghệ có sẵn |

`rtlq <lệnh> -h` hiển thị đầy đủ tham số.

### 6.2 `rtlq analyze`

```bash
rtlq analyze [files...] [-f list.f] [--top TOP] [--tech nangate45|sky130hd|unit|file.yaml]
             [--clock PS] [--html out.html] [--json out.json] [--llm] ...
```

| Nhóm | Tham số | Ý nghĩa |
|---|---|---|
| Nguồn | `files...`, `-f/--filelist` | File RTL hoặc file list (`+incdir+`, `+define+`, `-I`, `-D`, `-f` lồng nhau; đường dẫn tương đối theo vị trí file list) |
| | `--top` | Module top (mặc định tự nhận diện) |
| | `-D NAME[=VAL]`, `-I DIR` | Define và thư mục include |
| | `--frontend auto\|slang\|verilog` | `auto` chọn slang khi có file `.sv` |
| | `--ignore-unknown-modules` | Coi module không có mã nguồn (IP, macro) là hộp đen |
| Công nghệ | `--tech` | Tên công nghệ có sẵn hoặc đường dẫn file YAML |
| | `--gate nand2=18` | Ghi đè delay một cell (ps) |
| | `--arch adder=ripple` | Ghi đè giả định kiến trúc (`adder=prefix\|ripple`, `multiplier=booth\|array`, ...) |
| | `--calib calib.json` | Dùng bộ hiệu chỉnh khác bộ đi kèm file công nghệ |
| Ràng buộc | `--clock PS` | Chu kỳ clock ràng buộc (ps) |
| | `--input-delay`, `--output-delay` | Delay ngoài tại cổng vào/ra (ps) |
| | `--ignore-io` | Chỉ xét đường reg→reg |
| Ngoại lệ | `--false-path FROM:TO` | False path (glob trên tên thanh ghi/cổng) |
| | `--multicycle FROM:TO:N` | Multicycle path N chu kỳ |
| | `--disable PATTERN\|file.v:42` | Bỏ timing qua cell hoặc qua một dòng RTL |
| | `--exceptions file.yaml` | Khai báo các ngoại lệ trên bằng YAML |
| Báo cáo | `--top-k N` | Số path in ra (mặc định 5) |
| | `--all-bits` | Endpoint theo từng bit thay vì theo tín hiệu |
| | `--modes word,sog` | Biểu diễn được dùng (mặc định cả hai) |
| | `--show-sog` | In thêm path của mô hình SOG |
| | `--json`, `--html`, `--quiet` | Xuất JSON / HTML; không in text |
| | `--fail-on-violation` | Trả mã thoát 1 nếu slack < 0 (dùng trong CI) |
| LLM | `--llm` | Thêm review của Claude |
| | `--llm-model`, `--llm-effort low..max` | Model và mức suy luận |
| | `--no-llm-exceptions` | Không chạy lại STA với ngoại lệ do LLM đề xuất |
| Tài nguyên | `--cpus N` | Số CPU tối đa (mặc định 4) |

### 6.3 Đọc báo cáo

```text
rtlq 0.1.0 - synthesis-free RTL timing estimate
=====================================================================================
 Design      : alu32   (alu32.v)
 Technology  : nangate45   clock period 1,000 ps
-------------------------------------------------------------------------------------
 Critical path (min clock period) : 726 ps   ->  Fmax ~ 1,378 MHz   [calibrated ensemble]
 Expected error (leave-one-out)   : +/-14% (MAPE on the calibration set)
 Slack @ 1,000 ps                 : +274 ps
 Representations (cross-check)    : word-level 773 ps | bit-level SOG 696 ps   (agreement: good)
 Critical endpoint                : rb[0] -> zero   data path 538 ps, 15 gate levels
 Endpoints                        : 134 (0 violating, TNS 0 ps)   clocks: clk
-------------------------------------------------------------------------------------
 #1  rb[0] (reg) -> zero (reg)   arrival 735 ps  required 962 ps  slack +227 ps   [15 gate levels]
       delay  arrival  operator / arc                     RTL                to
         197      197  launch: reg rb
         271      468  sshr 32b by 5b (5 mux levels)      alu32.v:15         ~sshr@alu32.v:15[1]
          96      564  pmux 10-way x32b (AND-OR)          alu32.v:14         res[1]
         171      735  logic_not x32                      alu32.v:19         ~zero.next
          38      773  setup / output delay
```

* **Critical path (min clock period):** chu kỳ nhỏ nhất mà thiết kế đáp ứng. Đây là giá trị chính,
  sau hiệu chỉnh và ensemble.
* **Expected error:** sai số leave-one-out của bộ hiệu chỉnh, dùng làm khoảng tin cậy thực tế.
* **Representations:** giá trị riêng của hai biểu diễn. Nếu `agreement` là `poor`, nên xem lại thiết kế.
* **Bảng path:** mỗi dòng là một operator trên đường critical, với delay, arrival tích luỹ, vị trí
  `file:line` và tín hiệu được lái. Dấu `~` đánh dấu net nội bộ do front-end tạo.
* **JSON (`--json`):** `estimate` (min period, Fmax, WNS/TNS, critical start/endpoint, sai số kỳ vọng)
  và `results.<word|sog>` (`paths[]` với `steps[]`, `endpoint_groups`, `line_slack` theo
  `file → dòng → [slack, arrival]`, `cdc_paths`, `loops`, `warnings`, thời gian chạy).
* **HTML (`--html`):** mã nguồn RTL tô màu theo slack từng dòng, kèm bảng path; mở bằng trình duyệt.

### 6.4 Ràng buộc và ngoại lệ timing

```yaml
# exceptions.yaml  (rtlq analyze ... --exceptions exceptions.yaml)
false_paths:
  - {from: "cfg_*", to: "*"}              # thanh ghi cấu hình gần như tĩnh
multicycle:
  - {from: "div_a*", to: "div_q*", cycles: 4}
disable:
  - "dbg_unit.v:120"                       # bỏ timing qua logic sinh ra từ dòng này
```

Nhiều clock: khai báo chu kỳ từng clock trong file công nghệ (`constraints.clocks: {clk_a: 800,
clk_b: 2000}`). Đường giữa hai miền clock được liệt kê riêng ở mục CDC.

### 6.5 Công nghệ và delay cell

| Công nghệ | Nguồn | Hiệu chỉnh |
|---|---|---|
| `nangate45` (mặc định) | NanGate FreePDK45 Open Cell Library, typical | fit trên 31 thiết kế |
| `sky130hd` | SkyWater SKY130 `sky130_fd_sc_hd`, tt_025C_1v80 | dùng lại hệ số của NanGate45 |
| `unit` | Delay chuẩn hoá theo logical effort (1.0 = inverter FO4) | không |

**Dùng thư viện của bạn:**

```bash
rtlq techgen --liberty my_stdcells_tt.lib --name mylib -o mylib.yaml   # trích delay cell tại tải FO3
rtlq analyze design.v --tech mylib.yaml
```

Hoặc tự viết file YAML. Khoá nào bị thiếu sẽ lấy giá trị mặc định; `time_unit` có thể là `ps` hoặc `ns`:

```yaml
name: mylib_tt
time_unit: ps
gates:            # inv buf nand2 nor2 and2 or2 xor2 xnor2 aoi21 oai21 mux2 mux2_sel fa_sum fa_carry
  inv: 15
  nand2: 20
  nor2: 26
  xor2: 45
  aoi21: 30
  oai21: 28
  mux2: 50
  fa_sum: 95
  fa_carry: 60
load:       {fanout_delay: 4.0, max_fanout: 8, buffer_branching: 4}
sequential: {clk_to_q: 85, setup: 35, enable_mux: true, sync_reset_gate: true}
memory:     {style: auto, sram_min_bits: 4096, sram_access: 400, sram_setup: 100}   # auto | flops | sram
arch:       {adder: prefix, multiplier: booth, booth_min_width: 8, mux_chain: restructure}
constraints:
  clock_period: 1000
  input_delay: 0
  output_delay: 0
  io_paths: true
  clocks: {}      # chu kỳ riêng cho từng clock, ví dụ {clk_core: 800}
```

### 6.6 Hiệu chỉnh theo flow của bạn

Synthesis một lần khoảng 20–30 thiết kế đại diện bằng flow và thư viện của bạn, ghi lại chu kỳ tối
thiểu, rồi:

```bash
# truth.csv: name,files,top,period_ps   (nhiều file cách nhau bằng ';', đường dẫn tương đối theo file CSV)
rtlq calibrate --truth truth.csv --tech mylib.yaml -o calib.json --embed mylib.yaml
```

Lệnh in sai số trước và sau hiệu chỉnh cùng sai số leave-one-out. `--embed` ghi bộ hiệu chỉnh vào file
công nghệ để mọi lần `analyze` sau tự dùng.

### 6.7 Lớp LLM

```bash
export ANTHROPIC_API_KEY=sk-ant-...

# review: phán quyết path, caveat, tối ưu, lỗi chất lượng + STA lại với ngoại lệ đã kiểm chứng
rtlq analyze design.v --llm --json review.json

# tối ưu: LLM viết lại → ước lượng lại → mô phỏng tương đương (cần iverilog)
rtlq optimize design.v --top my_top --iterations 3 --out opt/
rtlq optimize design.v --top my_top --allow-latency-change    # cho phép thêm pipeline

# không có API: xuất prompt đầy đủ để dán vào bất kỳ LLM / agent nào
rtlq context design.v --with-prompt -o prompt.md
```

Kết quả `optimize` nằm trong `opt/iterN/` cùng `optimize_summary.json`, gồm chu kỳ từng vòng, trạng
thái tương đương và giải thích của LLM. Một phiên bản chỉ được chọn khi vừa nhanh hơn vừa qua kiểm
tra tương đương.

### 6.8 Dùng trong pipeline sinh RTL bằng LLM

```bash
# cổng chất lượng trong CI: thất bại nếu không đạt 500 MHz
rtlq analyze -f rtl.f --top core --clock 2000 --quiet --json timing.json --fail-on-violation

# chọn ứng viên tốt nhất trong k phiên bản LLM sinh ra
rtlq batch candidates/ --clock 2000 --csv rank.csv
```

Từ Python:

```python
from rtlq.analyze import analyze_design
from rtlq.tech import Tech

rep = analyze_design(["design.v"], Tech.load("nangate45"), top="my_top")
print(rep.estimate["nominal_min_period_ps"], rep.estimate["critical_endpoint"])
```

## 7. Kết quả đo kiểm

Độ tin cậy của rtlq được đo bằng cách so với synthesis thật. Các luồng đo (script synthesis tham
chiếu, Vivado, dữ liệu kết quả) được thực hiện riêng và **không nằm trong repo này**; repo chỉ chứa
engine và prompt AI. Mục này mô tả những gì đã chạy và kết quả thu được.

### 7.1 Đã chạy những gì

| Phép đo | Tham chiếu ("đáp án") | Thiết kế |
|---|---|---|
| **A. Benchmark ASIC** | Synthesis Yosys `synth -booth` (carry logic Kogge-Stone), ánh xạ ABC hướng delay vào thư viện cell (`strash; balance; dch -f; map -D; topo; buffer -p; upsize; dnsize`), sau đó STA với bảng NLDM (delay/slew theo tải thực, worst rise/fall, sửa DRV bằng cây buffer khi vượt `max_capacitance`). Thư viện: NanGate45 typical, Sky130 HD tt_025C_1v80. | 31 thiết kế trong `examples/bench`: cộng, nhân, MAC, chia, ALU, FSM, shifter, mux, CRC, popcount, sort, các kiểu code LLM hay viết (vòng `for`, chuỗi if/else-if, ripple adder viết tay, ...) |
| **B. Thiết kế thật, giữ ngoài** (không dùng để hiệu chỉnh) | Cùng luồng ASIC như A, NanGate45 | DMA-350 ([mrDonf/DMA-Controller](https://github.com/mrDonf/DMA-Controller)), I2C APB ([mrDonf/I2C-Controller](https://github.com/mrDonf/I2C-Controller)), DDR4 controller ([mrDonf/DDR4-Memory-Controller](https://github.com/mrDonf/DDR4-Memory-Controller)), viết bằng SystemVerilog |
| **C. Kiểm tra chéo độc lập** | Vivado 2022.2 trên Virtex-7 `xc7vx485tffg1761-2`: `synth_design` out-of-context, clock 2 ns, chu kỳ tối thiểu = requirement − slack của đường xấu nhất | 31 benchmark + 3 thiết kế thật (chỉ đường reg→reg) |

Chỉ số đo: Pearson R và Spearman ρ giữa chu kỳ dự đoán và tham chiếu; MAPE; tương quan arrival theo
từng endpoint (như RTL-Timer); vị trí endpoint critical của tham chiếu trong xếp hạng của rtlq; thời
gian chạy. Hệ số hiệu chỉnh được đánh giá bằng **leave-one-out** (fit trên N−1 thiết kế, dự đoán
thiết kế còn lại).

### 7.2 A. Benchmark ASIC (31 thiết kế)

| Cấu hình | Pearson R | Spearman ρ | MAPE |
|---|---:|---:|---:|
| NanGate45, mô hình thô (chưa hiệu chỉnh), WORD | 0.968 | 0.898 | 21.8% |
| NanGate45, sau hiệu chỉnh, **leave-one-out**, ensemble | **0.987** | – | **14.1%** |
| Sky130 HD, dùng nguyên hệ số fit trên NanGate45 (chuyển công nghệ) | 0.860 | 0.748 | 21.3% |

Ở mức endpoint: tương quan arrival trung bình R ≈ 0.99; endpoint critical của tham chiếu đứng
hạng 1 trong dự đoán của rtlq ở 97% thiết kế và nằm trong top-2 ở 100% thiết kế.

### 7.3 B. Thiết kế thật, giữ ngoài (tham chiếu ASIC NanGate45)

| Thiết kế | Quy mô sau synthesis | Tham chiếu | rtlq | Sai số | Tương quan endpoint | Endpoint critical tham chiếu trong xếp hạng rtlq | rtlq | Synthesis + STA | Nhanh hơn |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DMA-350 | 102 nghìn cell | 3.62 ns | 3.94 ns | +8.7% | 0.90 | hạng 3 | 26.5 s | 177 s | 6.7× |
| I2C | 10.6 nghìn cell | 1.06 ns | 1.15 ns | +8.4% | 0.89 | hạng 3 | 2.6 s | 18 s | 6.9× |
| DDR4 | 462 nghìn cell | 5.98 ns | 6.62 ns | +10.7% | 0.997 | hạng 6 | 34.1 s | 660 s | 19.4× |

Trên cả 3 thiết kế, rtlq ước lượng cao hơn tham chiếu 8–11%, tức là thiên về phía bi quan.

### 7.4 C. Kiểm tra chéo với Vivado / Virtex-7 (34 thiết kế)

Engine vẫn chạy **mô hình ASIC** (NanGate45). Vivado chỉ là một lần synthesis thật, độc lập, dùng để
kiểm tra rtlq có xếp hạng đúng và tìm đúng vùng critical hay không. Vì công nghệ khác nhau, chỉ so
sánh tương đối:

| Chỉ số | Kết quả |
|---|---|
| Tương quan chu kỳ tối thiểu giữa các thiết kế | Pearson R = 0.966, Spearman ρ = 0.86 |
| Tương quan arrival theo endpoint (trung bình) | 0.94 |
| Endpoint critical của Vivado nằm trong top-1 / top-5 của rtlq | 84% / 97% thiết kế |
| Một ánh xạ tuyến tính ASIC→Virtex-7 fit trên benchmark, áp cho 3 thiết kế thật | MAPE 13.5% |
| Thời gian chạy cho cả 34 thiết kế | rtlq 139 s, Vivado synthesis 3 778 s |

Trên 3 thiết kế thật: DMA-350 trùng endpoint critical top-1; I2C nằm trong top-5; DDR4 có tương quan
endpoint 0.98 nhưng endpoint critical khác (`u_sched.act_block_s_q` của rtlq so với `act_timer_q`
của Vivado). Ánh xạ tuyến tính chỉ tồn tại trong script đo, không thuộc engine.

### 7.5 Cải tiến rút ra từ đo kiểm

Phân tích sai lệch trên 3 thiết kế thật dẫn tới các cải tiến mô hình (đều ở mức cell chuẩn ASIC):
hấp thụ cổng đảo theo De Morgan (kể cả luật hấp thụ ở miền đảo), rút gọn mux có đầu vào hằng theo
từng bit (mẫu cờ `found` trong vòng lặp), dịch dữ liệu hằng được mô hình như bộ giải mã, bỏ nhánh mặc
định thừa của `case`, tối ưu FSM, hỗ trợ `$bwmux`, đặt tên thanh ghi theo khai báo gốc. Nhờ đó sai số
trên DMA-350 / I2C / DDR4 giảm từ **+16% / +31% / +31%** xuống **+9% / +8% / +11%**.

### 7.6 Kiểm thử cài đặt

Cài đặt sạch bằng `install.sh` trên Ubuntu 24.04 / Python 3.12 mất khoảng 25 giây, toàn bộ test đều
qua (test kiểm tra tương đương được bỏ qua nếu chưa cài `iverilog`) và cho kết quả trùng với Windows.
CI của repo chạy test trên Ubuntu (Python 3.9, 3.12) và Windows (Python 3.12).

## 8. Hạn chế

* Đây là **ước lượng trước synthesis**: không có tối ưu logic Boole tổng quát (ví dụ so sánh có dấu
  `s > 32767` được front-end tách thành phép trừ và kiểm tra dấu, trong khi synthesis rút gọn còn 2 bit),
  không có placement và routing thật, nên delay dây chỉ được mô hình qua fanout.
* Công cụ không biết ràng buộc thật của hệ thống (input/output delay, false path chức năng). Hãy khai
  báo ngoại lệ hoặc dùng `--llm`.
* Clock gating và clock sinh ra bên trong được coi là clock lý tưởng; latch được coi như flip-flop
  (có cảnh báo).
* Bộ hiệu chỉnh đi kèm được fit trên bộ benchmark công khai với một flow tham chiếu mã nguồn mở. Với
  flow hoặc thư viện thương mại, nên chạy `rtlq calibrate` trên khoảng 20 thiết kế của bạn.
* Kiểm tra tương đương trong `optimize` là mô phỏng ngẫu nhiên, không phải chứng minh hình thức.

## 9. Cấu trúc mã nguồn

```
RTL_Quality/
├── rtlq/                    # engine + lớp LLM (package Python)
│   ├── cli.py               # giao diện dòng lệnh, đọc file list
│   ├── yosys.py             # front-end Yosys (WASM hoặc native), script word/SOG dùng chung
│   ├── netlist.py           # đọc netlist JSON, tên tín hiệu, vị trí file:line
│   ├── builder.py           # mô hình delay ASIC theo operator, dựng đồ thị timing
│   ├── graph.py             # cấu trúc đồ thị timing, lớp delay
│   ├── sta.py               # STA, cây Huffman, ngoại lệ, phát hiện vòng
│   ├── analyze.py           # điều phối, top-K path, slack theo dòng, ensemble
│   ├── calibrate.py         # hiệu chỉnh theo lớp delay, leave-one-out
│   ├── tech.py              # mô tả công nghệ, giá trị mặc định
│   ├── liberty.py           # đọc Liberty, bảng NLDM, techgen
│   ├── report.py            # báo cáo text / HTML
│   ├── llm.py               # review / optimize / context với Claude
│   ├── cpu.py               # giới hạn CPU (affinity + thread)
│   ├── prompts/             # prompt AI: system/user prompt, JSON schema
│   └── tech/                # nangate45.yaml, sky130hd.yaml, unit.yaml
├── examples/
│   ├── bench/               # 31 thiết kế benchmark (sinh bởi make_bench.py)
│   └── sv_mac/              # ví dụ SystemVerilog nhiều file + file list + ngoại lệ
├── tests/                   # pytest (engine, front-end, LLM offline với phản hồi mẫu)
├── install.sh / install.ps1 # cài đặt một lệnh (Linux/macOS, Windows)
└── pyproject.toml
```

## 10. Phát triển và kiểm thử

```bash
DEV=1 ./install.sh                 # hoặc: pip install -e ".[dev,llm]"
pytest -q                          # test engine, front-end, SystemVerilog, ngoại lệ, LLM offline
python examples/make_bench.py      # sinh lại bộ benchmark
```

Test của lớp LLM thay lời gọi Claude bằng phản hồi mẫu, nên chạy được khi không có mạng hay API key.
Test vòng lặp `optimize` cần `iverilog` và sẽ tự bỏ qua nếu chưa cài. Lịch sử thay đổi:
[CHANGELOG.md](CHANGELOG.md).

## 11. Tài liệu tham khảo

1. W. Fang et al., **MasterRTL: A Pre-Synthesis PPA Estimation Framework for Any RTL Design**, ICCAD 2023 /
   IEEE TCAD 2025: biểu diễn SOG, mô hình critical path tường minh. [arXiv:2311.08441](https://arxiv.org/abs/2311.08441)
2. W. Fang et al., **Annotating Slack Directly on Your Verilog: Fine-Grained RTL Timing Evaluation for Early
   Optimization (RTL-Timer)**, DAC 2024: arrival theo endpoint, ensemble nhiều biểu diễn, chú thích slack lên RTL.
   [arXiv:2403.18453](https://arxiv.org/abs/2403.18453)
3. Z. Guo, W. Fang et al., **RTL-Sequencer: Towards Scalable RTL Timing Prediction with the Sequence-based
   Paradigm**, DAC 2026. [arXiv:2607.15830](https://arxiv.org/abs/2607.15830)
4. C. Xu, C. Kjellqvist, L. W. Wills, **SNS's not a Synthesizer: A Deep-Learning-Based Synthesis Predictor**,
   ISCA 2022: mô hình hoá theo path. [PDF](https://users.cs.duke.edu/~lkw34/papers/xu-sns-isca2022.pdf)
5. A. Abdollahi et al., **TimingLLM: A Two-Stage Retrieval-Augmented Framework for Pre-Synthesis Timing Prediction
   from Verilog**, 2026: LLM suy luận mức path. [arXiv:2604.23602](https://arxiv.org/abs/2604.23602)
6. **VeriLoC: Line-of-Code Level Prediction of Hardware Design Quality from Verilog Code**, 2025.
   [arXiv:2506.07239](https://arxiv.org/abs/2506.07239)
7. **The Graph's Apprentice: Teaching an LLM Low-Level Knowledge for Circuit Quality Estimation**, IJCAI 2025.
   [PDF](https://www.ijcai.org/proceedings/2025/1033.pdf)
8. X. Yao et al., **RTLRewriter: Methodologies for Large Models aided RTL Code Optimization**, ICCAD 2024:
   vòng lặp LLM tối ưu RTL. [arXiv:2409.11414](https://arxiv.org/abs/2409.11414)
9. K. Thorat et al., **VeriPPA / LLM-VeriPPA: PPA-aware Verilog generation with LLMs**.
   [arXiv:2312.01022](https://arxiv.org/abs/2312.01022), [arXiv:2510.15899](https://arxiv.org/abs/2510.15899)
10. **Rethinking LLM-Based RTL Code Optimization Via Timing Logic Metamorphosis**, 2025.
    [arXiv:2507.16808](https://arxiv.org/abs/2507.16808)
11. I. Sutherland, R. Sproull, D. Harris, *Logical Effort: Designing Fast CMOS Circuits*, 1999: mô hình tải/fanout.
12. P. Kogge, H. Stone, 1973; R. Brent, H. T. Kung, *A Regular Layout for Parallel Adders*, 1982: bộ cộng prefix.
13. C. Wallace, 1964; L. Dadda, *Some Schemes for Parallel Multipliers*, 1965: cây nén CSA.
14. C. Wolf, *Yosys Open SYnthesis Suite*; M. Povišer et al., *yosys-slang*; YoWASP.

---

Delay cell của `nangate45` và `sky130hd` được trích từ NanGate FreePDK45 Open Cell Library và
SkyWater SKY130 PDK (`sky130_fd_sc_hd`); bản quyền các thư viện đó thuộc chủ sở hữu tương ứng.
© 2026 tác giả rtlq. Mọi quyền được bảo lưu.
