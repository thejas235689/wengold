`timescale 1ns/1ns
// Synchronous FIFO with a registered read port.
module sync_fifo #(
    parameter int DATA_W = 8,
    parameter int ADDR_W = 2
) (
    input  logic              clk,
    input  logic              rst_n,
    input  logic              wr_en,
    input  logic              rd_en,
    input  logic [DATA_W-1:0] wr_data,
    output logic [DATA_W-1:0] rd_data,
    output logic              full,
    output logic              empty
);

    localparam int DEPTH = 1 << ADDR_W;
    logic [ADDR_W-1:0] wr_ptr, rd_ptr;
    logic [ADDR_W:0]   count;
    logic push, pop;

    // Reject writes when full and reads when empty.
    assign full  = (count == (ADDR_W+1)'(DEPTH));
    assign empty = (count == '0);
    assign push  = rst_n && wr_en && !full;
    assign pop   = rst_n && rd_en && !empty;

    fifo_mem #(.DW(DATA_W), .AW(ADDR_W)) u_mem (
        .clk, .push, .pop, .wr_ptr, .rd_ptr, .wr_data, .rd_data
    );

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= '0;
            rd_ptr <= '0;
            count  <= '0;
        end else begin
            if (push) wr_ptr <= wr_ptr + 1'b1;
            if (pop)  rd_ptr <= rd_ptr + 1'b1;
            case ({push, pop})
                2'b10: count <= count + 1'b1;
                2'b01: count <= count - 1'b1;
                default: count <= count;
            endcase
        end
    end
endmodule
