// combinational 16/16 divider between registers
module div16(input clk, input [15:0] n, d, output reg [15:0] q, r);
  reg [15:0] rn, rd;
  always @(posedge clk) begin rn <= n; rd <= d; q <= rn / rd; r <= rn % rd; end
endmodule
