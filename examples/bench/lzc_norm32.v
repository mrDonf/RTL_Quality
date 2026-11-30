// leading-zero count + normalisation shift (floating-point style)
module lzc_norm32(input clk, input [31:0] m, output reg [31:0] norm, output reg [5:0] lz);
  reg [31:0] r; reg [5:0] z; integer i; reg found;
  always @(*) begin
    z = 32; found = 0;
    for (i = 31; i >= 0; i = i - 1)
      if (!found && r[i]) begin z = 31 - i; found = 1; end
  end
  always @(posedge clk) begin r <= m; lz <= z; norm <= r << z; end
endmodule
