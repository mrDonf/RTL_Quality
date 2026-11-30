// population count via for loop
module popcount32(input clk, input [31:0] v, output reg [5:0] cnt);
  reg [31:0] r; integer i; reg [5:0] c;
  always @(*) begin c = 0; for (i = 0; i < 32; i = i + 1) c = c + r[i]; end
  always @(posedge clk) begin r <= v; cnt <= c; end
endmodule
