module rst_sync (
    input  logic clk,
    input  logic arst_n,
    output logic rst_n
);
    (* async_reg = "true" *) logic release_meta;

    always_ff @(posedge clk or negedge arst_n) begin
        if (!arst_n) begin
            release_meta <= 1'b0;
            rst_n <= 1'b0;
        end else begin
            release_meta <= 1'b1;
            rst_n <= release_meta;
        end
    end
endmodule
