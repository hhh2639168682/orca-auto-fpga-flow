// 64-bit registered priority encoder (lowest index wins).
// Baseline RTL: linear priority chain in a single clock cycle, which creates
// a long combinational critical path under a tight user_clk constraint.
module prio_encoder64 (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        in_valid,
    input  wire [63:0] req,
    output reg         out_valid,
    output reg  [5:0]  grant_idx
);
    integer i;
    reg       found;
    reg [5:0] idx_comb;

    always @* begin
        found    = 1'b0;
        idx_comb = 6'd0;
        for (i = 63; i >= 0; i = i - 1) begin
            if (req[i]) begin
                found    = 1'b1;
                idx_comb = i[5:0];
            end
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            out_valid <= 1'b0;
            grant_idx <= 6'd0;
        end else begin
            out_valid <= in_valid && found;
            grant_idx <= (in_valid && found) ? idx_comb : 6'd0;
        end
    end
endmodule
