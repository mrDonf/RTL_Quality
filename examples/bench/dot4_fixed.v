// 4-element fixed-point dot product with rounding and saturation (DSP style)
module dot4_fixed(input clk, input signed [63:0] a, b, output reg signed [15:0] y);
  reg signed [15:0] a0, a1, a2, a3, b0, b1, b2, b3;
  wire signed [33:0] s = a0*b0 + a1*b1 + a2*b2 + a3*b3;
  wire signed [33:0] r = (s + 34'sd16384) >>> 15;
  always @(posedge clk) begin
    {a3, a2, a1, a0} <= a; {b3, b2, b1, b0} <= b;
    y <= (r > 34'sd32767) ? 16'sh7FFF : (r < -34'sd32768) ? 16'sh8000 : r[15:0];
  end
endmodule
