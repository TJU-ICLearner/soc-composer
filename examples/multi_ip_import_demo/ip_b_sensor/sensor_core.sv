module sensor_core #(
    parameter int WIDTH = 16
) (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             enable,
    input  logic [WIDTH-1:0] raw_in,
    sensor_if.producer       out_if
);
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            out_if.data  <= '0;
            out_if.valid <= 1'b0;
        end else if (enable && out_if.ready) begin
            out_if.data  <= raw_in;
            out_if.valid <= 1'b1;
        end else if (out_if.ready) begin
            out_if.valid <= 1'b0;
        end
    end
endmodule
