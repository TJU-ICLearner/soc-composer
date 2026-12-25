// SPI mode 0, MSB first, at half the subsystem clock frequency.
module spi_shift (
    input  logic       clk, rst_n, start,
    input  logic [7:0] tx_data,
    input  logic       miso,
    output logic       mosi, sclk, cs_n, busy,
    output logic [7:0] rx_data
);
    logic [7:0] shift;
    logic [2:0] bit_index;
    logic sampled_bit;

    assign mosi = shift[7];
    assign cs_n = !busy;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            shift <= '0;
            bit_index <= '0;
            sampled_bit <= 1'b0;
            busy <= 1'b0;
            sclk <= 1'b0;
            rx_data <= '0;
        end else if (!busy) begin
            if (start) begin
                shift <= tx_data;
                bit_index <= '0;
                busy <= 1'b1;
            end
        end else begin
            sclk <= ~sclk;
            if (!sclk) begin
                sampled_bit <= miso;
            end else begin
                shift <= {shift[6:0], sampled_bit};
                bit_index <= bit_index + 3'd1;
                if (bit_index == 3'd7) begin
                    busy <= 1'b0;
                    rx_data <= {shift[6:0], sampled_bit};
                end
            end
        end
    end
endmodule
