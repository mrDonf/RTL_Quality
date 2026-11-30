// 64:1 x 8-bit mux via indexed part-select
module mux64(input clk, input [5:0] sel, input [511:0] din, output reg [7:0] q);
  reg [511:0] r; reg [5:0] s;
  always @(posedge clk) begin r <= din; s <= sel; q <= r[s*8 +: 8]; end
endmodule
