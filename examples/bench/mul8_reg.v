// 8x8 registered unsigned multiplier
module mul8_reg(input clk, input [8-1:0] a, b, output reg [2*8-1:0] p);
  reg [8-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; p <= ra * rb; end
endmodule
