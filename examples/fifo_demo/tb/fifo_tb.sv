`timescale 1ns/1ns
module fifo_tb;
    bit clk, rst_n, wr_en, rd_en;
    logic full, empty;
    logic [7:0] wr_data, rd_data;
    byte unsigned model[$];
    int checks;
    sync_fifo dut (.*);
    fifo_properties properties (.*);
    always #5 clk = !clk;

    task automatic step(input bit wr, rd, input byte unsigned data = 0);
        bit can_write, can_read;
        byte unsigned expected;
        wr_en = wr;
        rd_en = rd;
        wr_data = data;
        can_write = wr && model.size() < 4;
        can_read = rd && model.size() > 0;
        if (can_read) expected = model.pop_front();
        if (can_write) model.push_back(data);
        @(posedge clk);
        #1;
        assert (full === (model.size() == 4)) else $fatal(1, "full flag mismatch");
        assert (empty === (model.size() == 0)) else $fatal(1, "empty flag mismatch");
        if (can_read)
            assert (rd_data === expected) else $fatal(1, "ordering mismatch");
        checks++;
        @(negedge clk);
    endtask

    initial begin
        $dumpfile("waves/fifo.vcd");
        $dumpvars(0, fifo_tb);
        @(negedge clk);
        assert (empty && !full) else $fatal(1, "reset flags");
        rst_n = 1;
        step(1, 0, 'hA1);
        step(1, 0, 'hB2);
        step(0, 1);
        step(1, 1, 'hC3);
        step(1, 0, 'hD4);
        step(1, 0, 'hE5);
        step(1, 0, 'hF6);
        step(1, 0, 'hFF); // Rejected at full
        repeat (5) step(0, 1); // Final request rejected at empty
        step(0, 0);
        $display("PASS: %0d checked FIFO cycles", checks);
        $finish;
    end
endmodule
