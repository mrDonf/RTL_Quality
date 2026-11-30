// Two MAC lanes sharing a quasi-static mode register, followed by a lane-sum register.
module mac_top
  import mac_pkg::*;
(
  input  logic                  clk,
  input  logic                  rst_n,
  input  logic                  cfg_we,
  input  mode_e                 cfg_mode,
  input  sample_t               in0,
  input  sample_t               in1,
  output logic signed [ACC_W:0] sum,
  output logic                  sum_valid
);
  mode_e                   mode_q;
  logic signed [ACC_W-1:0] acc0, acc1;
  logic                    v0, v1;

  // configuration register: written by software only while the datapath is idle
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n)      mode_q <= MODE_MAC;
    else if (cfg_we) mode_q <= cfg_mode;

  mac_unit u_lane0 (.clk, .rst_n, .mode(mode_q), .in(in0), .acc(acc0), .acc_valid(v0));
  mac_unit u_lane1 (.clk, .rst_n, .mode(mode_q), .in(in1), .acc(acc1), .acc_valid(v1));

  always_ff @(posedge clk) begin
    sum       <= acc0 + acc1;
    sum_valid <= v0 & v1;
  end
endmodule
