`include "defs.svh"

package mac_pkg;
  parameter int DATA_W = 16;
  parameter int ACC_W  = `MAC_ACC_W;

  typedef struct packed {
    logic                     valid;
    logic signed [DATA_W-1:0] a;
    logic signed [DATA_W-1:0] b;
  } sample_t;

  typedef enum logic [1:0] {MODE_MAC, MODE_MUL, MODE_ADD, MODE_CLR} mode_e;

  // saturating signed addition
  function automatic logic signed [ACC_W-1:0] sat_add(input logic signed [ACC_W-1:0] x,
                                                      input logic signed [ACC_W-1:0] y);
    logic signed [ACC_W:0] s;
    s = x + y;
    if (s[ACC_W] != s[ACC_W-1])
      return s[ACC_W] ? {1'b1, {(ACC_W-1){1'b0}}} : {1'b0, {(ACC_W-1){1'b1}}};
    return s[ACC_W-1:0];
  endfunction
endpackage
