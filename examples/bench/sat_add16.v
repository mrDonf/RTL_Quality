// signed saturating adder
module sat_add16(input clk, input signed [15:0] a, b, output reg signed [15:0] y, output reg ovf);
  reg signed [15:0] ra, rb; wire signed [16:0] s = ra + rb;
  wire pos = (s > 17'sd32767), neg = (s < -17'sd32768);
  always @(posedge clk) begin
    ra <= a; rb <= b;
    y <= pos ? 16'sh7FFF : (neg ? 16'sh8000 : s[15:0]);
    ovf <= pos | neg;
  end
endmodule
