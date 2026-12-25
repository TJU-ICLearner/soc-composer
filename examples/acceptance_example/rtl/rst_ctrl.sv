module rst_ctrl (
    input  logic clk,
    input  logic arst_n,
    output logic srst_n
);
    logic stage_one;

    always_ff @(posedge clk or negedge arst_n) begin
        if (!arst_n) begin
            stage_one <= 1'b0;
            srst_n <= 1'b0;
        end else begin
            stage_one <= 1'b1;
            srst_n <= stage_one;
        end
    end
endmodule
