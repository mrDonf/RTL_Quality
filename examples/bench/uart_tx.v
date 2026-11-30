// UART transmitter FSM with baud counter
module uart_tx #(parameter CLKS_PER_BIT = 868) (input clk, input rst, input start, input [7:0] data,
  output reg tx, output reg busy);
  localparam IDLE = 2'd0, START = 2'd1, DATA = 2'd2, STOP = 2'd3;
  reg [1:0] state; reg [15:0] cnt; reg [2:0] bitn; reg [7:0] sh;
  always @(posedge clk) begin
    if (rst) begin state <= IDLE; tx <= 1'b1; busy <= 1'b0; cnt <= 0; bitn <= 0; end
    else case (state)
      IDLE: begin tx <= 1'b1; busy <= 1'b0; if (start) begin sh <= data; state <= START; busy <= 1'b1; cnt <= 0; end end
      START: begin tx <= 1'b0; if (cnt == CLKS_PER_BIT-1) begin cnt <= 0; state <= DATA; bitn <= 0; end else cnt <= cnt + 1; end
      DATA: begin tx <= sh[bitn]; if (cnt == CLKS_PER_BIT-1) begin cnt <= 0; if (bitn == 7) state <= STOP; else bitn <= bitn + 1; end else cnt <= cnt + 1; end
      STOP: begin tx <= 1'b1; if (cnt == CLKS_PER_BIT-1) begin cnt <= 0; state <= IDLE; end else cnt <= cnt + 1; end
    endcase
  end
endmodule
