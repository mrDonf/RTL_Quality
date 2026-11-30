// 4-digit BCD adder (ripple of digit adders with correction)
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
