// parity written as a sequential xor chain in a loop
module parity64(input clk, input [63:0] d, output reg p);
  reg [63:0] r; reg x; integer i;
  always @(*) begin x = 1'b0; for (i = 0; i < 64; i = i + 1) x = x ^ r[i]; end
  always @(posedge clk) begin r <= d; p <= x; end
endmodule
