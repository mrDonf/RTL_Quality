// long priority if/else-if chain (typical LLM decoder style)
module ifelse_chain(input clk, input [15:0] cond, input [255:0] vals, output reg [15:0] out);
  reg [15:0] c; reg [255:0] v; reg [15:0] o;
  always @(*) begin
    if (c[0]) o = v[15:0];
    else if (c[1]) o = v[31:16];
    else if (c[2]) o = v[47:32];
    else if (c[3]) o = v[63:48];
    else if (c[4]) o = v[79:64];
    else if (c[5]) o = v[95:80];
    else if (c[6]) o = v[111:96];
    else if (c[7]) o = v[127:112];
    else if (c[8]) o = v[143:128];
    else if (c[9]) o = v[159:144];
    else if (c[10]) o = v[175:160];
    else if (c[11]) o = v[191:176];
    else if (c[12]) o = v[207:192];
    else if (c[13]) o = v[223:208];
    else if (c[14]) o = v[239:224];
    else o = v[255:240];
  end
  always @(posedge clk) begin c <= cond; v <= vals; out <= o; end
endmodule
