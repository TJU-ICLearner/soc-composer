module uart_top #(
    parameter int CLKS_PER_BIT = 8
) (
    input  logic        sys_clk, sys_rst_n,
    input  logic [7:0]  paddr,
    input  logic        psel, penable, pwrite,
    input  logic [31:0] pwdata,
    output logic [31:0] prdata,
    output logic        pready, pslverr,
    output logic        uart_tx, uart_irq,
    input  logic        uart_rx,
    output logic        rx_overrun
);
    localparam logic [7:0] DATA = 8'h00, STATUS = 8'h04;
    logic access_active, tx_busy, rx_valid;
    logic [7:0] rx_data, received;

    assign pready = 1'b1;
    assign access_active = psel && penable;
    assign rx_overrun = rx_valid && uart_irq && !(access_active && !pwrite && paddr == DATA);
    assign pslverr = access_active && (
        (paddr != DATA && paddr != STATUS) ||
        (pwrite && (paddr != DATA || tx_busy || (|pwdata[31:8])))
    );
    assign prdata = (paddr == DATA)   ? {24'b0, received} :
                    (paddr == STATUS) ? {30'b0, uart_irq, tx_busy} : 32'b0;

    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_tx (
        .clk(sys_clk), .rst_n(sys_rst_n),
        .start(access_active && pwrite && !pslverr),
        .data(pwdata[7:0]), .tx(uart_tx), .busy(tx_busy)
    );
    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_rx (
        .clk(sys_clk), .rst_n(sys_rst_n), .rx(uart_rx), .data(rx_data), .valid(rx_valid)
    );

    always_ff @(posedge sys_clk or negedge sys_rst_n) begin
        if (!sys_rst_n) begin
            received <= '0;
            uart_irq <= 1'b0;
        end else begin
            if (access_active && !pwrite && paddr == DATA) uart_irq <= 1'b0;
            if (rx_valid) begin
                received <= rx_data;
                uart_irq <= 1'b1;
            end
        end
    end
endmodule
