`timescale 1ns/1ps

module tb_prio_encoder64;
    reg         clk;
    reg         rst_n;
    reg         in_valid;
    reg  [63:0] req;
    wire        out_valid;
    wire [5:0]  grant_idx;

    integer planned;
    integer passed;
    integer failed;
    integer k;

    prio_encoder64 dut (
        .clk       (clk),
        .rst_n     (rst_n),
        .in_valid  (in_valid),
        .req       (req),
        .out_valid (out_valid),
        .grant_idx (grant_idx)
    );

    initial clk = 1'b0;
    always #5 clk = ~clk;

    task check_cycle;
        input        v_in;
        input [63:0] r_in;
        input        exp_valid;
        input [5:0]  exp_idx;
        begin
            planned = planned + 1;
            @(negedge clk);
            in_valid = v_in;
            req      = r_in;
            @(posedge clk);
            #1;
            if (out_valid === exp_valid && grant_idx === exp_idx) begin
                passed = passed + 1;
            end else begin
                failed = failed + 1;
                $display("FAIL req=%h in_valid=%b exp=(%b,%0d) got=(%b,%0d)",
                         r_in, v_in, exp_valid, exp_idx, out_valid, grant_idx);
            end
        end
    endtask

    initial begin
        planned  = 0;
        passed   = 0;
        failed   = 0;
        rst_n    = 1'b0;
        in_valid = 1'b0;
        req      = 64'd0;

        @(posedge clk);
        #1;
        planned = planned + 1;
        if (out_valid === 1'b0 && grant_idx === 6'd0) begin
            passed = passed + 1;
        end else begin
            failed = failed + 1;
            $display("FAIL reset exp=(0,0) got=(%b,%0d)", out_valid, grant_idx);
        end

        @(negedge clk);
        rst_n = 1'b1;

        // Idle & empty requests
        check_cycle(1'b0, 64'hFFFF_FFFF_FFFF_FFFF, 1'b0, 6'd0);
        check_cycle(1'b1, 64'h0000_0000_0000_0000, 1'b0, 6'd0);

        // All 64 single-hot vectors
        for (k = 0; k < 64; k = k + 1) begin
            check_cycle(1'b1, (64'd1 << k), 1'b1, k[5:0]);
        end

        // Multi-bit priority tie-breaking across group boundaries
        check_cycle(1'b1, 64'h8000_0000_0000_0001, 1'b1, 6'd0);
        check_cycle(1'b1, 64'h0000_0000_0000_0180, 1'b1, 6'd7);
        check_cycle(1'b1, 64'h0000_0001_8000_0000, 1'b1, 6'd31);
        check_cycle(1'b1, 64'h0000_0003_0000_0000, 1'b1, 6'd32);
        check_cycle(1'b1, 64'hFFFF_FFFF_FFFF_FFFF, 1'b1, 6'd0);
        check_cycle(1'b1, 64'hFFFF_0000_0000_0000, 1'b1, 6'd48);
        check_cycle(1'b1, 64'h8000_0000_0000_0000, 1'b1, 6'd63);

        // Back-to-back invalid after valid
        check_cycle(1'b0, 64'h0000_0000_0000_0008, 1'b0, 6'd0);
        check_cycle(1'b1, 64'h0000_0000_0000_0008, 1'b1, 6'd3);

        $display("CASES planned=%0d passed=%0d failed=%0d skipped=0", planned, passed, failed);
        if (failed == 0) begin
            $display("FPGA_FLOW_PASS");
        end else begin
            $display("FPGA_FLOW_FAIL");
            $fatal(1, "Simulation failed");
        end
        $finish;
    end
endmodule
