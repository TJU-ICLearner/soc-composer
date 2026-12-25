module clk_div (
    input  logic clk_in,
    input  logic arst_n,
    output logic clk_out
);
    always_ff @(posedge clk_in or negedge arst_n) begin
        if (!arst_n) clk_out <= 1'b0;
        else         clk_out <= ~clk_out;
    end
endmodule
