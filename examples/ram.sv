// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
module ram(input logic clk, we, input logic [1:0] addr, input logic [7:0] d);
  logic [7:0] mem [0:3];
  wire [7:0] current = mem[addr];
  logic [7:0] rd = 0;
  logic wrote = 0;

  always @(posedge clk) begin
    if (we) mem[addr] <= d;
    rd <= mem[addr];
    wrote <= we;
  end

  ap_read: assert property (@(posedge clk) 1'b1 |=> rd == $past(current));
  for (genvar i = 0; i < 4; ++i) begin : slot
    wire [7:0] data = mem[i];
    ap_write: assert property (@(posedge clk) we && addr == i |=> data == $past(d));
  end
  cp_read: cover property (@(posedge clk) wrote && rd == 8'ha5);
endmodule
