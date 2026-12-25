module spi_top (
    input  logic        sys_clk, sys_rst_n,
    input  logic [7:0]  paddr,
    input  logic        psel, penable, pwrite,
    input  logic [31:0] pwdata,
    output logic [31:0] prdata,
    output logic        pready, pslverr,
    output logic        spi_sclk, spi_mosi, spi_cs_n,
    input  logic        spi_miso,
    inout  wire [3:0]   gpio_io
);
    localparam logic [7:0] DATA = 8'h00, STATUS = 8'h04, GPIO_DATA = 8'h08, GPIO_OE = 8'h0c;
    logic access_active, write_ok, busy;
    logic [7:0] rx_data;
    logic [3:0] gpio_out, gpio_oe;

    assign pready = 1'b1;
    assign access_active = psel && penable;
    assign write_ok = access_active && pwrite && !pslverr;

    always_comb begin
        prdata = '0;
        pslverr = 1'b0;
        case (paddr)
            DATA: begin
                prdata = {24'b0, rx_data};
                pslverr = access_active && pwrite && (busy || (|pwdata[31:8]));
            end
            STATUS: begin
                prdata = {31'b0, busy};
                pslverr = access_active && pwrite;
            end
            GPIO_DATA, GPIO_OE: begin
                prdata = {28'b0, (paddr == GPIO_DATA) ? gpio_io : gpio_oe};
                pslverr = access_active && pwrite && (|pwdata[31:4]);
            end
            default: pslverr = access_active;
        endcase
    end

    spi_shift u_shift (
        .clk(sys_clk), .rst_n(sys_rst_n), .start(write_ok && paddr == DATA),
        .tx_data(pwdata[7:0]), .miso(spi_miso), .mosi(spi_mosi),
        .sclk(spi_sclk), .cs_n(spi_cs_n), .busy(busy), .rx_data(rx_data)
    );

    for (genvar pin = 0; pin < 4; pin++) begin : g_gpio
        assign gpio_io[pin] = gpio_oe[pin] ? gpio_out[pin] : 1'bz;
    end

    always_ff @(posedge sys_clk or negedge sys_rst_n) begin
        if (!sys_rst_n) begin
            gpio_out <= '0;
            gpio_oe <= '0;
        end else if (write_ok) begin
            if (paddr == GPIO_DATA) gpio_out <= pwdata[3:0];
            if (paddr == GPIO_OE) gpio_oe <= pwdata[3:0];
        end
    end
endmodule
