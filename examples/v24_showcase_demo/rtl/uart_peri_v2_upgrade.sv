/* verilator lint_off DECLFILENAME */
// Slow-domain UART peripheral (v2 upgrade) for live IP Upgrade Sync Diff demo:
//   + Added   : rx_ready, tx_valid
//   - Removed : tx_en (renamed -> tx_valid)
//   ~ Width   : rx_cmd [7:0] -> [15:0]

module uart_peri (
    input  logic        clk_slow,
    input  logic        rst_slow_n,
    axis_if.slave       s_axis,
    input  logic [15:0] rx_cmd,
    output logic        rx_ready,
    output logic        tx_valid,
    output logic [7:0]  tx_data,
    output logic        rx_ovf
);
    logic       rx_ready_q;
    logic       tx_valid_q;
    logic [7:0] tx_data_q;
    logic       rx_ovf_q;

    always_ff @(posedge clk_slow or negedge rst_slow_n) begin
        if (!rst_slow_n) begin
            rx_ready_q <= 1'b1;
            tx_valid_q <= 1'b0;
            tx_data_q  <= 8'h00;
            rx_ovf_q   <= 1'b0;
        end else begin
            rx_ready_q <= ~s_axis.tlast;
            tx_valid_q <= s_axis.tvalid;
            if (s_axis.tvalid) begin
                tx_data_q <= s_axis.tdata ^ rx_cmd[7:0] ^ rx_cmd[15:8];
            end
            rx_ovf_q   <= s_axis.tvalid & s_axis.tlast & tx_valid_q;
        end
    end

    assign s_axis.tready = rx_ready_q;
    assign rx_ready      = rx_ready_q;
    assign tx_valid      = tx_valid_q;
    assign tx_data       = tx_data_q;
    assign rx_ovf        = rx_ovf_q;
endmodule
/* verilator lint_on DECLFILENAME */
