// 8-bit registered adder
module add8_reg(input clk, input [8-1:0] a, b, output reg [8:0] s);
  reg [8-1:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; s <= ra + rb; end
endmodule
