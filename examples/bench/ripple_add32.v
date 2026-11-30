// explicit ripple-carry adder with generate (LLM style)
module ripple_add32(input clk, input [31:0] a, b, output reg [32:0] s);
  reg [31:0] ra, rb; wire [32:0] c; wire [31:0] sum;
  assign c[0] = 1'b0;
  genvar i;
  generate for (i = 0; i < 32; i = i + 1) begin : fa
    assign sum[i] = ra[i] ^ rb[i] ^ c[i];
    assign c[i+1] = (ra[i] & rb[i]) | (c[i] & (ra[i] ^ rb[i]));
  end endgenerate
  always @(posedge clk) begin ra <= a; rb <= b; s <= {c[32], sum}; end
endmodule
