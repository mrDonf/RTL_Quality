// 8-tap FIR, constant coefficients, direct form
module fir8(input clk, input signed [11:0] x, output reg signed [26:0] y);
  reg signed [11:0] d0, d1, d2, d3, d4, d5, d6, d7;
  always @(posedge clk) begin
    d0 <= x; d1 <= d0; d2 <= d1; d3 <= d2; d4 <= d3; d5 <= d4; d6 <= d5; d7 <= d6;
    y <= d0*13 - d1*27 + d2*91 + d3*211 + d4*211 + d5*91 - d6*27 + d7*13;
  end
endmodule
