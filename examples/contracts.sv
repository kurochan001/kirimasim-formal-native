// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// A one-entry buffer expects a read only when it holds a word.
module slot(input logic clk, put, take, output logic full = 0);
  always_ff @(posedge clk) begin
    if (take) full <= 0;
    else if (put) full <= 1;
  end
  has_word: assume property (@(posedge clk) take |-> full);
  empty_after_read: assert property (@(posedge clk) take |=> !full);
endmodule

module contracts(input logic clk, put, request);
  logic full;
  // Deliberate bug. The correct connection is request && full.
  wire take = request;
  slot u (.*);
  can_read: cover property (@(posedge clk) take);
endmodule
