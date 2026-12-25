`timescale 1ns/1ns
module fifo_properties (
    input logic clk, rst_n, wr_en, rd_en, full, empty
);
    default clocking cb @(posedge clk); endclocking
    default disable iff (!rst_n);
    a_exclusive: assert property (!(full && empty));
    a_overflow:  assert property (full && wr_en && !rd_en |=> full);
    a_underflow: assert property (empty && rd_en && !wr_en |=> empty);
    c_boundary:  cover property (full ##1 full);
endmodule
