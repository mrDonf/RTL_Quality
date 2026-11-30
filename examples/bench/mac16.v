// multiply-accumulate with enable and synchronous clear
module mac16(input clk, input rst, input en, input signed [15:0] a, b, output reg signed [39:0] acc);
  reg signed [15:0] ra, rb;
  always @(posedge clk) begin
    ra <= a; rb <= b;
    if (rst) acc <= 0;
    else if (en) acc <= acc + ra * rb;
  end
endmodule
