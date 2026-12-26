// ============================================================
// Copyright (c) 2026 Acme SoC Labs
// Author      : SoC Integration Team
// Top Module  : soc_showcase_top (SystemVerilog)
// Generator   : SoC Composer (rtl-studio v0.1.0)
// ============================================================
// verilator lint_off PINCONNECTEMPTY

// RTL Integration Studio
// Top module  : soc_showcase_top
// Language    : SystemVerilog
// Project     : soc_showcase_top
// DRC STATUS : PASSED (0 error(s), 1 warning(s))

module soc_showcase_top (
  input  logic clk_fast,
  input  logic rst_fast_n,
  input  logic clk_slow,
  input  logic rst_slow_n,
  output logic dma_irq,
  output logic uart_tx_en,
  output logic spi_mosi,
  output logic spi_cs_n
);

  logic [7:0] w_tx_data;
  logic [7:0] w_data_fast;

  apb_if u_apb_if_0 ();
  axis_if u_axis_if_0 ();

  cpu_ctrl u_cpu (
    .clk_fast   (clk_fast),
    .rst_fast_n (rst_fast_n),
    .m_apb      (u_apb_if_0.master),
    .data_fast  (w_data_fast),
    .test_mode  (1'b0)
  );

  dma_engine u_dma (
    .clk_fast   (clk_fast),
    .rst_fast_n (rst_fast_n),
    .s_apb      (u_apb_if_0.slave),
    .m_axis     (u_axis_if_0.master),
    .dma_irq    (dma_irq)
  );

  uart_peri u_uart (
    .clk_slow   (clk_slow),
    .rst_slow_n (rst_slow_n),
    .s_axis     (u_axis_if_0.slave),
    .rx_cmd     (w_data_fast),
    .tx_en      (uart_tx_en),
    .tx_data    (w_tx_data),
    .rx_ovf () /* NC */
  );

  spi_peri u_spi (
    .clk_slow   (clk_slow),
    .rst_slow_n (rst_slow_n),
    .tx_in      (w_tx_data),
    .spi_mosi   (spi_mosi),
    .spi_cs_n   (spi_cs_n)
  );

endmodule
