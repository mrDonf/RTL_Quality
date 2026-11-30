// 64-bit registered adder
module add64_reg(input clk, input [64-1:0] a, b, output reg [64:0] s);
  reg [64-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; s <= ra + rb; end
endmodule
