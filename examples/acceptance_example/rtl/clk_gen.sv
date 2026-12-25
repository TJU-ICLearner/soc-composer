module clk_gen #(
    parameter int DIV = 2
) (
    input  logic clk_in,
    input  logic rst_n,
    output logic clk_out
);
    localparam int COUNT_WIDTH = DIV > 1 ? $clog2(DIV) : 1;
    logic [COUNT_WIDTH-1:0] count;

    always_ff @(posedge clk_in or negedge rst_n) begin
        if (!rst_n) begin
            count <= '0;
            clk_out <= 1'b0;
        end else if (count == $unsigned(COUNT_WIDTH'(DIV - 1))) begin
            count <= '0;
            clk_out <= ~clk_out;
        end else begin
            count <= count + 1'b1;
        end
    end
endmodule
