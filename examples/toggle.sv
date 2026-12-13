// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
module toggle(input logic clk, en, output logic q);
  always_ff @(posedge clk) begin
    if (en) q <= !q;
  end
  ap_flip: assert property (@(posedge clk) en |=> q != $past(q));
  ap_pause: assert property (@(posedge clk) !en |=> q == $past(q));
  cp_high: cover property (@(posedge clk) q && en);
endmodule
