"""Generate the benchmark RTL suite used for calibration and regression tests (examples/bench/*.v).

The designs cover arithmetic (adders, multipliers, MAC, divider, dot products),
control (FSM, timer, priority encoder), data movement (shifters, muxes, register
file) and several typical LLM coding styles (for-loops, long if/else-if chains,
hand-written ripple adders, sequential XOR chains).
"""

from pathlib import Path

OUT = Path(__file__).parent / "bench"

D = {}

for W in (8, 32, 64):
    D[f"add{W}_reg"] = f"""// {W}-bit registered adder
module add{W}_reg(input clk, input [{W}-1:0] a, b, output reg [{W}:0] s);
  reg [{W}-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; s <= ra + rb; end
endmodule
"""

for W in (8, 16, 32):
    D[f"mul{W}_reg"] = f"""// {W}x{W} registered unsigned multiplier
module mul{W}_reg(input clk, input [{W}-1:0] a, b, output reg [2*{W}-1:0] p);
  reg [{W}-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; p <= ra * rb; end
endmodule
"""

D["mac16"] = """// multiply-accumulate with enable and synchronous clear
module mac16(input clk, input rst, input en, input signed [15:0] a, b, output reg signed [39:0] acc);
  reg signed [15:0] ra, rb;
  always @(posedge clk) begin
    ra <= a; rb <= b;
    if (rst) acc <= 0;
    else if (en) acc <= acc + ra * rb;
  end
endmodule
"""

D["alu32"] = """// RISC-V style ALU (typical LLM-generated structure)
module alu32(input clk, input [3:0] op, input [31:0] a, b, output reg [31:0] y, output reg zero);
  reg [31:0] ra, rb; reg [3:0] rop; reg [31:0] res;
  always @(*) begin
    case (rop)
      4'd0: res = ra + rb;
      4'd1: res = ra - rb;
      4'd2: res = ra & rb;
      4'd3: res = ra | rb;
      4'd4: res = ra ^ rb;
      4'd5: res = ($signed(ra) < $signed(rb)) ? 32'd1 : 32'd0;
      4'd6: res = (ra < rb) ? 32'd1 : 32'd0;
      4'd7: res = ra << rb[4:0];
      4'd8: res = ra >> rb[4:0];
      4'd9: res = $signed(ra) >>> rb[4:0];
      default: res = 32'd0;
    endcase
  end
  always @(posedge clk) begin ra <= a; rb <= b; rop <= op; y <= res; zero <= (res == 32'd0); end
endmodule
"""

D["barrel_rot32"] = """// variable rotate left/right
module barrel_rot32(input clk, input dir, input [4:0] sh, input [31:0] d, output reg [31:0] q);
  reg [31:0] rd; reg [4:0] rs; reg rdir;
  wire [63:0] dbl = {rd, rd};
  wire [31:0] rl = dbl[63 - rs -: 32];
  wire [31:0] rr = dbl[rs +: 32];
  always @(posedge clk) begin rd <= d; rs <= sh; rdir <= dir; q <= rdir ? rr : rl; end
endmodule
"""

D["max8x16"] = """// maximum of 8 values (comparator tree)
module max8x16(input clk, input [127:0] din, output reg [15:0] mx);
  reg [127:0] r;
  wire [15:0] v0 = r[15:0], v1 = r[31:16], v2 = r[47:32], v3 = r[63:48];
  wire [15:0] v4 = r[79:64], v5 = r[95:80], v6 = r[111:96], v7 = r[127:112];
  wire [15:0] m01 = (v0 > v1) ? v0 : v1;
  wire [15:0] m23 = (v2 > v3) ? v2 : v3;
  wire [15:0] m45 = (v4 > v5) ? v4 : v5;
  wire [15:0] m67 = (v6 > v7) ? v6 : v7;
  wire [15:0] ma = (m01 > m23) ? m01 : m23;
  wire [15:0] mb = (m45 > m67) ? m45 : m67;
  always @(posedge clk) begin r <= din; mx <= (ma > mb) ? ma : mb; end
endmodule
"""

D["prio_enc32"] = """// priority encoder written with a for loop (common LLM style)
module prio_enc32(input clk, input [31:0] req, output reg [4:0] idx, output reg valid);
  reg [31:0] r; integer i; reg [4:0] tmp; reg v;
  always @(*) begin
    tmp = 0; v = 0;
    for (i = 0; i < 32; i = i + 1)
      if (r[i]) begin tmp = i[4:0]; v = 1'b1; end
  end
  always @(posedge clk) begin r <= req; idx <= tmp; valid <= v; end
endmodule
"""

D["crc32_byte"] = """// CRC-32 (0x04C11DB7) byte-serial update, loop-unrolled
module crc32_byte(input clk, input rst, input en, input [7:0] data, output reg [31:0] crc);
  integer i; reg [31:0] c;
  always @(*) begin
    c = crc;
    for (i = 0; i < 8; i = i + 1)
      c = (c[31] ^ data[7-i]) ? ((c << 1) ^ 32'h04C11DB7) : (c << 1);
  end
  always @(posedge clk) if (rst) crc <= 32'hFFFFFFFF; else if (en) crc <= c;
endmodule
"""

D["fir8"] = """// 8-tap FIR, constant coefficients, direct form
module fir8(input clk, input signed [11:0] x, output reg signed [26:0] y);
  reg signed [11:0] d0, d1, d2, d3, d4, d5, d6, d7;
  always @(posedge clk) begin
    d0 <= x; d1 <= d0; d2 <= d1; d3 <= d2; d4 <= d3; d5 <= d4; d6 <= d5; d7 <= d6;
    y <= d0*13 - d1*27 + d2*91 + d3*211 + d4*211 + d5*91 - d6*27 + d7*13;
  end
endmodule
"""

D["uart_tx"] = """// UART transmitter FSM with baud counter
module uart_tx #(parameter CLKS_PER_BIT = 868) (input clk, input rst, input start, input [7:0] data,
  output reg tx, output reg busy);
  localparam IDLE = 2'd0, START = 2'd1, DATA = 2'd2, STOP = 2'd3;
  reg [1:0] state; reg [15:0] cnt; reg [2:0] bitn; reg [7:0] sh;
  always @(posedge clk) begin
    if (rst) begin state <= IDLE; tx <= 1'b1; busy <= 1'b0; cnt <= 0; bitn <= 0; end
    else case (state)
      IDLE: begin tx <= 1'b1; busy <= 1'b0; if (start) begin sh <= data; state <= START; busy <= 1'b1; cnt <= 0; end end
      START: begin tx <= 1'b0; if (cnt == CLKS_PER_BIT-1) begin cnt <= 0; state <= DATA; bitn <= 0; end else cnt <= cnt + 1; end
      DATA: begin tx <= sh[bitn]; if (cnt == CLKS_PER_BIT-1) begin cnt <= 0; if (bitn == 7) state <= STOP; else bitn <= bitn + 1; end else cnt <= cnt + 1; end
      STOP: begin tx <= 1'b1; if (cnt == CLKS_PER_BIT-1) begin cnt <= 0; state <= IDLE; end else cnt <= cnt + 1; end
    endcase
  end
endmodule
"""

D["div16"] = """// combinational 16/16 divider between registers
module div16(input clk, input [15:0] n, d, output reg [15:0] q, r);
  reg [15:0] rn, rd;
  always @(posedge clk) begin rn <= n; rd <= d; q <= rn / rd; r <= rn % rd; end
endmodule
"""

D["popcount32"] = """// population count via for loop
module popcount32(input clk, input [31:0] v, output reg [5:0] cnt);
  reg [31:0] r; integer i; reg [5:0] c;
  always @(*) begin c = 0; for (i = 0; i < 32; i = i + 1) c = c + r[i]; end
  always @(posedge clk) begin r <= v; cnt <= c; end
endmodule
"""

D["sort4"] = """// 4-element sorting network (5 compare-swap units)
module sort4(input clk, input [63:0] din, output reg [63:0] dout);
  reg [15:0] a0, a1, a2, a3;
  function [31:0] cs; input [15:0] x, y; cs = (x > y) ? {x, y} : {y, x}; endfunction
  wire [31:0] s01 = cs(a0, a1), s23 = cs(a2, a3);
  wire [31:0] s02 = cs(s01[15:0], s23[15:0]), s13 = cs(s01[31:16], s23[31:16]);
  wire [31:0] s12 = cs(s02[31:16], s13[15:0]);
  always @(posedge clk) begin
    {a3, a2, a1, a0} <= din;
    dout <= {s13[31:16], s12[31:16], s12[15:0], s02[15:0]};
  end
endmodule
"""

D["ripple_add32"] = """// explicit ripple-carry adder with generate (LLM style)
module ripple_add32(input clk, input [31:0] a, b, output reg [32:0] s);
  reg [31:0] ra, rb; wire [32:0] c; wire [31:0] sum;
  assign c[0] = 1'b0;
  genvar i;
  generate for (i = 0; i < 32; i = i + 1) begin : fa
    assign sum[i] = ra[i] ^ rb[i] ^ c[i];
    assign c[i+1] = (ra[i] & rb[i]) | (c[i] & (ra[i] ^ rb[i]));
  end endgenerate
  always @(posedge clk) begin ra <= a; rb <= b; s <= {c[32], sum}; end
endmodule
"""

D["timer32"] = """// 32-bit timer: counter, compare, auto-reload, interrupt
module timer32(input clk, input rst, input en, input [31:0] reload, cmp, output reg irq, output reg [31:0] cnt);
  reg [31:0] rl, cm;
  always @(posedge clk) begin
    rl <= reload; cm <= cmp;
    if (rst) begin cnt <= 0; irq <= 0; end
    else if (en) begin
      if (cnt == cm) begin cnt <= rl; irq <= 1'b1; end
      else begin cnt <= cnt + 1; irq <= 1'b0; end
    end
  end
endmodule
"""

D["regfile16x32"] = """// 16x32 register file, 2 read ports, 1 write port, registered outputs
module regfile16x32(input clk, input we, input [3:0] wa, ra1, ra2, input [31:0] wd, output reg [31:0] rd1, rd2);
  reg [31:0] mem [0:15];
  reg [3:0] a1, a2;
  always @(posedge clk) begin
    if (we) mem[wa] <= wd;
    a1 <= ra1; a2 <= ra2;
    rd1 <= mem[a1];
    rd2 <= mem[a2];
  end
endmodule
"""

D["lzc_norm32"] = """// leading-zero count + normalisation shift (floating-point style)
module lzc_norm32(input clk, input [31:0] m, output reg [31:0] norm, output reg [5:0] lz);
  reg [31:0] r; reg [5:0] z; integer i; reg found;
  always @(*) begin
    z = 32; found = 0;
    for (i = 31; i >= 0; i = i - 1)
      if (!found && r[i]) begin z = 31 - i; found = 1; end
  end
  always @(posedge clk) begin r <= m; lz <= z; norm <= r << z; end
endmodule
"""

D["matvec4"] = """// 4x4 matrix (8-bit) times vector (8-bit) -> 4 x 18-bit
module matvec4(input clk, input [127:0] mat, input [31:0] vec, output reg [71:0] res);
  reg [127:0] m; reg [31:0] v; integer i, j; reg [17:0] acc0, acc1, acc2, acc3;
  always @(*) begin
    acc0 = m[7:0]*v[7:0] + m[15:8]*v[15:8] + m[23:16]*v[23:16] + m[31:24]*v[31:24];
    acc1 = m[39:32]*v[7:0] + m[47:40]*v[15:8] + m[55:48]*v[23:16] + m[63:56]*v[31:24];
    acc2 = m[71:64]*v[7:0] + m[79:72]*v[15:8] + m[87:80]*v[23:16] + m[95:88]*v[31:24];
    acc3 = m[103:96]*v[7:0] + m[111:104]*v[15:8] + m[119:112]*v[23:16] + m[127:120]*v[31:24];
  end
  always @(posedge clk) begin m <= mat; v <= vec; res <= {acc3, acc2, acc1, acc0}; end
endmodule
"""

D["lfsr_gray"] = """// 16-bit LFSR and binary-to-gray conversion
module lfsr_gray(input clk, input rst, output reg [15:0] lfsr, output reg [15:0] gray);
  always @(posedge clk) begin
    if (rst) lfsr <= 16'hACE1;
    else lfsr <= {lfsr[14:0], lfsr[15] ^ lfsr[13] ^ lfsr[12] ^ lfsr[10]};
    gray <= lfsr ^ (lfsr >> 1);
  end
endmodule
"""

D["mux64"] = """// 64:1 x 8-bit mux via indexed part-select
module mux64(input clk, input [5:0] sel, input [511:0] din, output reg [7:0] q);
  reg [511:0] r; reg [5:0] s;
  always @(posedge clk) begin r <= din; s <= sel; q <= r[s*8 +: 8]; end
endmodule
"""

D["pipe_mul32"] = """// 32x32 multiplier split into two pipeline stages (partial products of halves)
module pipe_mul32(input clk, input [31:0] a, b, output reg [63:0] p);
  reg [31:0] ra, rb; reg [47:0] lo, hi;
  always @(posedge clk) begin
    ra <= a; rb <= b;
    lo <= ra * rb[15:0];
    hi <= ra * rb[31:16];
    p <= {16'd0, lo} + {hi, 16'd0};
  end
endmodule
"""

_chain = "\n".join(
    f"    {'if' if i == 0 else 'else if'} (c[{i}]) o = v[{16 * i + 15}:{16 * i}];" for i in range(15))
D["ifelse_chain"] = f"""// long priority if/else-if chain (typical LLM decoder style)
module ifelse_chain(input clk, input [15:0] cond, input [255:0] vals, output reg [15:0] out);
  reg [15:0] c; reg [255:0] v; reg [15:0] o;
  always @(*) begin
{_chain}
    else o = v[255:240];
  end
  always @(posedge clk) begin c <= cond; v <= vals; out <= o; end
endmodule
"""

D["parity64"] = """// parity written as a sequential xor chain in a loop
module parity64(input clk, input [63:0] d, output reg p);
  reg [63:0] r; reg x; integer i;
  always @(*) begin x = 1'b0; for (i = 0; i < 64; i = i + 1) x = x ^ r[i]; end
  always @(posedge clk) begin r <= d; p <= x; end
endmodule
"""

D["sat_add16"] = """// signed saturating adder
module sat_add16(input clk, input signed [15:0] a, b, output reg signed [15:0] y, output reg ovf);
  reg signed [15:0] ra, rb; wire signed [16:0] s = ra + rb;
  wire pos = (s > 17'sd32767), neg = (s < -17'sd32768);
  always @(posedge clk) begin
    ra <= a; rb <= b;
    y <= pos ? 16'sh7FFF : (neg ? 16'sh8000 : s[15:0]);
    ovf <= pos | neg;
  end
endmodule
"""

D["dot4_fixed"] = """// 4-element fixed-point dot product with rounding and saturation (DSP style)
module dot4_fixed(input clk, input signed [63:0] a, b, output reg signed [15:0] y);
  reg signed [15:0] a0, a1, a2, a3, b0, b1, b2, b3;
  wire signed [33:0] s = a0*b0 + a1*b1 + a2*b2 + a3*b3;
  wire signed [33:0] r = (s + 34'sd16384) >>> 15;
  always @(posedge clk) begin
    {a3, a2, a1, a0} <= a; {b3, b2, b1, b0} <= b;
    y <= (r > 34'sd32767) ? 16'sh7FFF : (r < -34'sd32768) ? 16'sh8000 : r[15:0];
  end
endmodule
"""

D["fsm_seqdet"] = """// Moore sequence detector (1011) with one-hot-ish case FSM + event counter
module fsm_seqdet(input clk, input rst, input din, output reg det, output reg [7:0] count);
  reg [2:0] st;
  always @(posedge clk) begin
    if (rst) begin st <= 0; det <= 0; count <= 0; end
    else begin
      case (st)
        3'd0: st <= din ? 3'd1 : 3'd0;
        3'd1: st <= din ? 3'd1 : 3'd2;
        3'd2: st <= din ? 3'd3 : 3'd0;
        3'd3: st <= din ? 3'd4 : 3'd2;
        3'd4: st <= din ? 3'd1 : 3'd2;
        default: st <= 3'd0;
      endcase
      det <= (st == 3'd4);
      if (st == 3'd4) count <= count + 1;
    end
  end
endmodule
"""

D["bcd_add4"] = """// 4-digit BCD adder (ripple of digit adders with correction)
module bcd_add4(input clk, input [15:0] a, b, output reg [15:0] s, output reg cout);
  reg [15:0] ra, rb; reg [15:0] t; reg c; reg [4:0] d; integer i;
  always @(*) begin
    c = 0;
    for (i = 0; i < 4; i = i + 1) begin
      d = ra[4*i +: 4] + rb[4*i +: 4] + c;
      if (d > 9) begin d = d + 6; c = 1; end else c = 0;
      t[4*i +: 4] = d[3:0];
    end
  end
  always @(posedge clk) begin ra <= a; rb <= b; s <= t; cout <= c; end
endmodule
"""


def main():
    OUT.mkdir(exist_ok=True)
    for name, src in D.items():
        (OUT / f"{name}.v").write_text(src, encoding="utf-8")
    print(f"wrote {len(D)} designs to {OUT}")


if __name__ == "__main__":
    main()
