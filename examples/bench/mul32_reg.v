// 32x32 registered unsigned multiplier
module mul32_reg(input clk, input [32-1:0] a, b, output reg [2*32-1:0] p);
  reg [32-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; p <= ra * rb; end
endmodule
