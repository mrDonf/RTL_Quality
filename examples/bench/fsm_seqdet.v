// Moore sequence detector (1011) with one-hot-ish case FSM + event counter
module fsm_seqdet(input clk, input rst, input din, output reg det, output reg [7:0] count);
  reg [2:0] st;
  always @(posedge clk) begin
    if (rst) begin st <= 0; det <= 0; count <= 0; end
    else begin
      case (st)
        3'd0: st <= din ? 3'd1 : 3'd0;
        3'd1: st <= din ? 3'd1 : 3'd2;
        3'd2: st <= din ? 3'd3 : 3'd0;
        3'd3: st <= din ? 3'd4 : 3'd2;
        3'd4: st <= din ? 3'd1 : 3'd2;
        default: st <= 3'd0;
      endcase
      det <= (st == 3'd4);
      if (st == 3'd4) count <= count + 1;
    end
  end
endmodule
