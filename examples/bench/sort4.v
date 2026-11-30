// 4-element sorting network (5 compare-swap units)
module sort4(input clk, input [63:0] din, output reg [63:0] dout);
  reg [15:0] a0, a1, a2, a3;
  function [31:0] cs; input [15:0] x, y; cs = (x > y) ? {x, y} : {y, x}; endfunction
  wire [31:0] s01 = cs(a0, a1), s23 = cs(a2, a3);
  wire [31:0] s02 = cs(s01[15:0], s23[15:0]), s13 = cs(s01[31:16], s23[31:16]);
  wire [31:0] s12 = cs(s02[31:16], s13[15:0]);
  always @(posedge clk) begin
    {a3, a2, a1, a0} <= din;
    dout <= {s13[31:16], s12[31:16], s12[15:0], s02[15:0]};
  end
endmodule
