// 32-bit registered adder
module add32_reg(input clk, input [32-1:0] a, b, output reg [32:0] s);
  reg [32-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; s <= ra + rb; end
endmodule
