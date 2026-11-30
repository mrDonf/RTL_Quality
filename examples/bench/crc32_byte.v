// CRC-32 (0x04C11DB7) byte-serial update, loop-unrolled
module crc32_byte(input clk, input rst, input en, input [7:0] data, output reg [31:0] crc);
  integer i; reg [31:0] c;
  always @(*) begin
    c = crc;
    for (i = 0; i < 8; i = i + 1)
      c = (c[31] ^ data[7-i]) ? ((c << 1) ^ 32'h04C11DB7) : (c << 1);
  end
  always @(posedge clk) if (rst) crc <= 32'hFFFFFFFF; else if (en) crc <= c;
endmodule
