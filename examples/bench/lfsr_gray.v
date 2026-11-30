// 16-bit LFSR and binary-to-gray conversion
module lfsr_gray(input clk, input rst, output reg [15:0] lfsr, output reg [15:0] gray);
  always @(posedge clk) begin
    if (rst) lfsr <= 16'hACE1;
    else lfsr <= {lfsr[14:0], lfsr[15] ^ lfsr[13] ^ lfsr[12] ^ lfsr[10]};
    gray <= lfsr ^ (lfsr >> 1);
  end
endmodule
