module timer_cnt (
    input  logic        clk, rst_n, enable, load,
    input  logic [31:0] reload,
    output logic [31:0] count,
    output logic        expired
);
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            count <= '0;
            expired <= 1'b0;
        end else begin
            expired <= 1'b0;
            if (load) begin
                count <= reload;
            end else if (enable && count != 0) begin
                expired <= count == 32'd1;
                count <= count - 32'd1;
            end
        end
    end
endmodule
