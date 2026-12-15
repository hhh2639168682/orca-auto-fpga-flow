// 64-bit registered priority encoder (lowest index wins).
// Candidate RTL: same-cycle 8x8 two-level grouped tree to break the 64-step
// linear combinational chain while preserving exact cycle-by-cycle behavior.
module prio_encoder64 (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        in_valid,
    input  wire [63:0] req,
    output reg         out_valid,
    output reg  [5:0]  grant_idx
);
    wire [7:0] grp_any;
    wire [2:0] grp_idx [0:7];

    genvar g;
    generate
        for (g = 0; g < 8; g = g + 1) begin : gen_grp
            wire [7:0] lane = req[g*8 +: 8];
            assign grp_any[g] = |lane;
            assign grp_idx[g] =
                lane[0] ? 3'd0 :
                lane[1] ? 3'd1 :
                lane[2] ? 3'd2 :
                lane[3] ? 3'd3 :
                lane[4] ? 3'd4 :
                lane[5] ? 3'd5 :
                lane[6] ? 3'd6 : 3'd7;
        end
    endgenerate

    wire       any_valid = |grp_any;
    wire [2:0] top_idx =
        grp_any[0] ? 3'd0 :
        grp_any[1] ? 3'd1 :
        grp_any[2] ? 3'd2 :
        grp_any[3] ? 3'd3 :
        grp_any[4] ? 3'd4 :
        grp_any[5] ? 3'd5 :
        grp_any[6] ? 3'd6 : 3'd7;

    wire [2:0] sub_idx  = grp_idx[top_idx];
    wire [5:0] idx_comb = {top_idx, sub_idx};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            out_valid <= 1'b0;
            grant_idx <= 6'd0;
        end else begin
            out_valid <= in_valid && any_valid;
            grant_idx <= (in_valid && any_valid) ? idx_comb : 6'd0;
        end
    end
endmodule
