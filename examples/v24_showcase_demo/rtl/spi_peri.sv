// Slow-domain SPI peripheral serializing bytes received from the UART stage.

module spi_peri (
    input  logic       clk_slow,
    input  logic       rst_slow_n,
    input  logic [7:0] tx_in,
    output logic       spi_mosi,
    output logic       spi_cs_n
);
    logic [7:0] shift_q;
    logic [2:0] bit_cnt_q;
    logic       cs_n_q;

    always_ff @(posedge clk_slow or negedge rst_slow_n) begin
        if (!rst_slow_n) begin
            shift_q   <= 8'h00;
            bit_cnt_q <= 3'd0;
            cs_n_q    <= 1'b1;
        end else begin
            if (bit_cnt_q == 3'd0) begin
                shift_q <= tx_in;
                cs_n_q  <= 1'b0;
            end else begin
                shift_q <= {shift_q[6:0], 1'b0};
                cs_n_q  <= 1'b0;
            end
            bit_cnt_q <= bit_cnt_q + 3'd1;
        end
    end

    assign spi_mosi = shift_q[7];
    assign spi_cs_n = cs_n_q;
endmodule
