// 16x32 register file, 2 read ports, 1 write port, registered outputs
module regfile16x32(input clk, input we, input [3:0] wa, ra1, ra2, input [31:0] wd, output reg [31:0] rd1, rd2);
  reg [31:0] mem [0:15];
  reg [3:0] a1, a2;
  always @(posedge clk) begin
    if (we) mem[wa] <= wd;
    a1 <= ra1; a2 <= ra2;
    rd1 <= mem[a1];
    rd2 <= mem[a2];
  end
endmodule
