// One multiply-accumulate lane: input register -> multiplier -> saturating accumulator.
module mac_unit
  import mac_pkg::*;
(
  input  logic                    clk,
  input  logic                    rst_n,
  input  mode_e                   mode,
  input  sample_t                 in,
  output logic signed [ACC_W-1:0] acc,
  output logic                    acc_valid
);
  sample_t                    s_q;
  logic signed [2*DATA_W-1:0] prod;

  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) s_q <= '0;
    else        s_q <= in;

  assign prod = s_q.a * s_q.b;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      acc       <= '0;
      acc_valid <= 1'b0;
    end else begin
      acc_valid <= s_q.valid;
      if (s_q.valid)
        unique case (mode)
          MODE_MAC: acc <= sat_add(acc, ACC_W'(prod));
          MODE_MUL: acc <= ACC_W'(prod);
          MODE_ADD: acc <= sat_add(acc, ACC_W'(s_q.a));
          MODE_CLR: acc <= '0;
        endcase
    end
  end
endmodule
