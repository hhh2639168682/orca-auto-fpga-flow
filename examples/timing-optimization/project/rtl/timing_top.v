// Identical timing harness for both variants. The encoder interface is unchanged.
// The extra input registers belong only to the FPGA measurement boundary.
module timing_top (
    input wire clk, rst_n, in_valid,
    input wire [63:0] req,
    output wire out_valid,
    output wire [5:0] grant_idx
);
    reg [63:0] req_q;
    reg valid_q;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            req_q <= 64'd0;
            valid_q <= 1'b0;
        end else begin
            req_q <= req;
            valid_q <= in_valid;
        end
    end

    prio_encoder64 encoder (
        .clk(clk), .rst_n(rst_n), .in_valid(valid_q), .req(req_q),
        .out_valid(out_valid), .grant_idx(grant_idx)
    );
endmodule
