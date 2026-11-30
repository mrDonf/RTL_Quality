// RISC-V style ALU (typical LLM-generated structure)
module alu32(input clk, input [3:0] op, input [31:0] a, b, output reg [31:0] y, output reg zero);
  reg [31:0] ra, rb; reg [3:0] rop; reg [31:0] res;
  always @(*) begin
    case (rop)
      4'd0: res = ra + rb;
      4'd1: res = ra - rb;
      4'd2: res = ra & rb;
      4'd3: res = ra | rb;
      4'd4: res = ra ^ rb;
      4'd5: res = ($signed(ra) < $signed(rb)) ? 32'd1 : 32'd0;
      4'd6: res = (ra < rb) ? 32'd1 : 32'd0;
      4'd7: res = ra << rb[4:0];
      4'd8: res = ra >> rb[4:0];
      4'd9: res = $signed(ra) >>> rb[4:0];
      default: res = 32'd0;
    endcase
  end
  always @(posedge clk) begin ra <= a; rb <= b; rop <= op; y <= res; zero <= (res == 32'd0); end
endmodule
