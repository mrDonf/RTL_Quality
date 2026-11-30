// priority encoder written with a for loop (common LLM style)
module prio_enc32(input clk, input [31:0] req, output reg [4:0] idx, output reg valid);
  reg [31:0] r; integer i; reg [4:0] tmp; reg v;
  always @(*) begin
    tmp = 0; v = 0;
    for (i = 0; i < 32; i = i + 1)
      if (r[i]) begin tmp = i[4:0]; v = 1'b1; end
  end
  always @(posedge clk) begin r <= req; idx <= tmp; valid <= v; end
endmodule
