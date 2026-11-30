// 32-bit timer: counter, compare, auto-reload, interrupt
module timer32(input clk, input rst, input en, input [31:0] reload, cmp, output reg irq, output reg [31:0] cnt);
  reg [31:0] rl, cm;
  always @(posedge clk) begin
    rl <= reload; cm <= cmp;
    if (rst) begin cnt <= 0; irq <= 0; end
    else if (en) begin
      if (cnt == cm) begin cnt <= rl; irq <= 1'b1; end
      else begin cnt <= cnt + 1; irq <= 1'b0; end
    end
  end
endmodule
