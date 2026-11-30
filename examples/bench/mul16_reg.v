// 16x16 registered unsigned multiplier
module mul16_reg(input clk, input [16-1:0] a, b, output reg [2*16-1:0] p);
  reg [16-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; p <= ra * rb; end
endmodule
