// RTL Integration Studio
// Top module  : multi_ip_top
// Language    : SystemVerilog
// Project     : multi_ip_top
// DRC STATUS : PASSED (0 error(s), 0 warning(s))

module multi_ip_top (
    input  logic        sys_clk,
    input  logic        sys_rst_n,
    input  logic        sensor_en,
    input  logic [15:0] sensor_raw,
    input  logic [15:0] coeff_b,
    input  logic        mac_clear,
    input  logic [7:0]  wdt_limit,
    output logic [31:0] mac_result,
    output logic        pwm_out,
    output logic        wdt_irq
);

    logic mac_valid;
    logic [15:0] sample_data;
    logic sample_valid;

    mac_top u_mac (
        .clk        (sys_clk),
        .rst_n      (sys_rst_n),
        .mac_en     (sample_valid),
        .mac_clear  (mac_clear),
        .sample_a   (sample_data),
        .sample_b   (coeff_b),
        .mac_result (mac_result),
        .mac_valid  (mac_valid)
    );

    sensor_hub u_sensor (
        .clk          (sys_clk),
        .rst_n        (sys_rst_n),
        .sensor_en    (sensor_en),
        .sensor_raw   (sensor_raw),
        .sample_ready (1'b1),
        .sample_data  (sample_data),
        .sample_valid (sample_valid)
    );

    pwm_top u_pwm (
        .clk        (sys_clk),
        .rst_n      (sys_rst_n),
        .pwm_en     (mac_valid),
        .duty_cycle (mac_result[15:8]),
        .pwm_out    (pwm_out)
    );

    watchdog u_wdt (
        .clk       (sys_clk),
        .rst_n     (sys_rst_n),
        .wdt_kick  (mac_valid),
        .wdt_limit (wdt_limit),
        .wdt_irq   (wdt_irq)
    );

endmodule
