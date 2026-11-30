// 32x32 multiplier split into two pipeline stages (partial products of halves)
module pipe_mul32(input clk, input [31:0] a, b, output reg [63:0] p);
  reg [31:0] ra, rb; reg [47:0] lo, hi;
  always @(posedge clk) begin
    ra <= a; rb <= b;
    lo <= ra * rb[15:0];
    hi <= ra * rb[31:16];
    p <= {16'd0, lo} + {hi, 16'd0};
  end
endmodule
