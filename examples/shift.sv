// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
module shift(input logic clk, en, d);
  logic [3:0] history = '0;
  always_ff @(posedge clk) begin
    if (en) begin
      history[3:1] <= history[2:0];
      history[0] <= d;
    end
  end
  ap_shift: assert property (@(posedge clk) en |=> history == $past({history[2:0], d}));
  ap_hold: assert property (@(posedge clk) !en |=> history == $past(history));
  cp_pattern: cover property (@(posedge clk) history == 4'b1011);
endmodule
