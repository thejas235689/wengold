`timescale 1ns/1ns
module fifo_mem #(parameter int DW = 8, AW = 2) (
    input  logic clk, push, pop,
    input  logic [AW-1:0] wr_ptr, rd_ptr,
    input  logic [DW-1:0] wr_data,
    output logic [DW-1:0] rd_data
);
    logic [DW-1:0] mem [0:(1<<AW)-1];
    always_ff @(posedge clk) begin
        if (push) mem[wr_ptr] <= wr_data;
        if (pop)  rd_data <= mem[rd_ptr];
    end
endmodule
