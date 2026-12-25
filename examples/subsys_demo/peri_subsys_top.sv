// RTL Integration Studio
// Top module  : peri_subsys_top
// Language    : SystemVerilog
// Project     : peri_subsys_top
// DRC STATUS : PASSED (0 error(s), 0 warning(s))

module peri_subsys_top (
    input  logic        clk_in,
    input  logic        arst_n,
    input  logic [15:0] paddr,
    input  logic        psel,
    input  logic        penable,
    input  logic        pwrite,
    input  logic [31:0] pwdata,
    output logic [31:0] prdata,
    output logic        pready,
    output logic        pslverr,
    output logic        uart_tx,
    input  logic        uart_rx,
    output logic        uart_irq,
    output logic        spi_sclk,
    output logic        spi_mosi,
    input  logic        spi_miso,
    output logic        spi_cs_n,
    output logic        dma_irq,
    inout  wire  [3:0]  gpio_io
);

    logic m2_pwrite;
    logic m1_psel;
    logic u_dma_pslverr;
    logic [7:0] m2_paddr;
    logic [7:0] m0_paddr;
    logic u_spi_pready;
    logic [11:0] mem_addr;
    logic [31:0] u_spi_prdata;
    logic [31:0] u_dma_prdata;
    logic mem_req;
    logic [31:0] mem_rdata;
    logic u_uart_pready;
    logic m2_psel;
    logic [31:0] u_uart_prdata;
    logic [31:0] m0_pwdata;
    logic u_uart_pslverr;
    logic m0_psel;
    logic sys_rst_n;
    logic [7:0] m1_paddr;
    logic u_spi_pslverr;
    logic mem_we;
    logic u_dma_pready;
    logic m1_pwrite;
    logic mem_ready;
    logic m0_penable;
    logic [31:0] mem_wdata;
    logic m2_penable;
    logic m1_penable;
    logic [31:0] m1_pwdata;
    logic m0_pwrite;
    logic sys_clk;
    logic [31:0] m2_pwdata;

    clk_rst_top u_clk_rst (
        .clk_in    (clk_in),
        .arst_n    (arst_n),
        .sys_clk   (sys_clk),
        .sys_rst_n (sys_rst_n)
    );

    apb_xbar u_apb_xbar (
        .sys_clk    (sys_clk),
        .sys_rst_n  (sys_rst_n),
        .paddr      (paddr),
        .psel       (psel),
        .penable    (penable),
        .pwrite     (pwrite),
        .pwdata     (pwdata),
        .prdata     (prdata),
        .pready     (pready),
        .pslverr    (pslverr),
        .m0_paddr   (m0_paddr),
        .m1_paddr   (m1_paddr),
        .m2_paddr   (m2_paddr),
        .m0_psel    (m0_psel),
        .m1_psel    (m1_psel),
        .m2_psel    (m2_psel),
        .m0_penable (m0_penable),
        .m1_penable (m1_penable),
        .m2_penable (m2_penable),
        .m0_pwrite  (m0_pwrite),
        .m1_pwrite  (m1_pwrite),
        .m2_pwrite  (m2_pwrite),
        .m0_pwdata  (m0_pwdata),
        .m1_pwdata  (m1_pwdata),
        .m2_pwdata  (m2_pwdata),
        .m0_prdata  (u_dma_prdata),
        .m1_prdata  (u_uart_prdata),
        .m2_prdata  (u_spi_prdata),
        .m0_pready  (u_dma_pready),
        .m1_pready  (u_uart_pready),
        .m2_pready  (u_spi_pready),
        .m0_pslverr (u_dma_pslverr),
        .m1_pslverr (u_uart_pslverr),
        .m2_pslverr (u_spi_pslverr)
    );

    dma_top u_dma (
        .sys_clk   (sys_clk),
        .sys_rst_n (sys_rst_n),
        .paddr     ({{8{1'b0}}, m0_paddr}),
        .psel      (m0_psel),
        .penable   (m0_penable),
        .pwrite    (m0_pwrite),
        .pwdata    (m0_pwdata),
        .prdata    (u_dma_prdata),
        .pready    (u_dma_pready),
        .pslverr   (u_dma_pslverr),
        .mem_req   (mem_req),
        .mem_we    (mem_we),
        .mem_addr  (mem_addr),
        .mem_wdata (mem_wdata),
        .mem_rdata (mem_rdata),
        .mem_ready (mem_ready),
        .dma_irq   (dma_irq)
    );

    uart_top #(
        .CLKS_PER_BIT (8)
    ) u_uart (
        .sys_clk    (sys_clk),
        .sys_rst_n  (sys_rst_n),
        .paddr      (m1_paddr),
        .psel       (m1_psel),
        .penable    (m1_penable),
        .pwrite     (m1_pwrite),
        .pwdata     (m1_pwdata),
        .prdata     (u_uart_prdata),
        .pready     (u_uart_pready),
        .pslverr    (u_uart_pslverr),
        .uart_tx    (uart_tx),
        .uart_irq   (uart_irq),
        .uart_rx    (uart_rx),
        .rx_overrun () /* NC */
    );

    spi_top u_spi (
        .sys_clk   (sys_clk),
        .sys_rst_n (sys_rst_n),
        .paddr     (m2_paddr),
        .psel      (m2_psel),
        .penable   (m2_penable),
        .pwrite    (m2_pwrite),
        .pwdata    (m2_pwdata),
        .prdata    (u_spi_prdata),
        .pready    (u_spi_pready),
        .pslverr   (u_spi_pslverr),
        .spi_sclk  (spi_sclk),
        .spi_mosi  (spi_mosi),
        .spi_cs_n  (spi_cs_n),
        .spi_miso  (spi_miso),
        .gpio_io   (gpio_io)
    );

    sram_bank_top u_sram (
        .sys_clk   (sys_clk),
        .sys_rst_n (sys_rst_n),
        .test_en   (1'b0),
        .mem_req   (mem_req),
        .mem_we    (mem_we),
        .mem_addr  (mem_addr),
        .mem_wdata (mem_wdata),
        .mem_rdata (mem_rdata),
        .mem_ready (mem_ready)
    );

endmodule
