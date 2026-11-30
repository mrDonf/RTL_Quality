// 4x4 matrix (8-bit) times vector (8-bit) -> 4 x 18-bit
module matvec4(input clk, input [127:0] mat, input [31:0] vec, output reg [71:0] res);
  reg [127:0] m; reg [31:0] v; integer i, j; reg [17:0] acc0, acc1, acc2, acc3;
  always @(*) begin
    acc0 = m[7:0]*v[7:0] + m[15:8]*v[15:8] + m[23:16]*v[23:16] + m[31:24]*v[31:24];
    acc1 = m[39:32]*v[7:0] + m[47:40]*v[15:8] + m[55:48]*v[23:16] + m[63:56]*v[31:24];
    acc2 = m[71:64]*v[7:0] + m[79:72]*v[15:8] + m[87:80]*v[23:16] + m[95:88]*v[31:24];
    acc3 = m[103:96]*v[7:0] + m[111:104]*v[15:8] + m[119:112]*v[23:16] + m[127:120]*v[31:24];
  end
  always @(posedge clk) begin m <= mat; v <= vec; res <= {acc3, acc2, acc1, acc0}; end
endmodule
