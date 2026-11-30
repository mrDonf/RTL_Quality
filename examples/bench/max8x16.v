// maximum of 8 values (comparator tree)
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
