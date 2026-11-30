// variable rotate left/right
module barrel_rot32(input clk, input dir, input [4:0] sh, input [31:0] d, output reg [31:0] q);
  reg [31:0] rd; reg [4:0] rs; reg rdir;
  wire [63:0] dbl = {rd, rd};
  wire [31:0] rl = dbl[63 - rs -: 32];
  wire [31:0] rr = dbl[rs +: 32];
  always @(posedge clk) begin rd <= d; rs <= sh; rdir <= dir; q <= rdir ? rr : rl; end
endmodule
