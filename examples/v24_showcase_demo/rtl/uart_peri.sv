// Slow-domain UART peripheral (v1) with AXI-Stream slave and intentional-NC overflow flag.

module uart_peri (
    input  logic       clk_slow,
    input  logic       rst_slow_n,
    axis_if.slave      s_axis,
    input  logic [7:0] rx_cmd,
    output logic       tx_en,
    output logic [7:0] tx_data,
    output logic       rx_ovf
);
    logic       tx_en_q;
    logic [7:0] tx_data_q;
    logic       rx_ovf_q;

    always_ff @(posedge clk_slow or negedge rst_slow_n) begin
        if (!rst_slow_n) begin
            tx_en_q   <= 1'b0;
            tx_data_q <= 8'h00;
            rx_ovf_q  <= 1'b0;
        end else begin
            tx_en_q   <= s_axis.tvalid;
            if (s_axis.tvalid) begin
                tx_data_q <= s_axis.tdata ^ rx_cmd;
            end
            rx_ovf_q  <= s_axis.tvalid & s_axis.tlast & tx_en_q;
        end
    end

    assign s_axis.tready = 1'b1;
    assign tx_en         = tx_en_q;
    assign tx_data       = tx_data_q;
    assign rx_ovf        = rx_ovf_q;
endmodule
