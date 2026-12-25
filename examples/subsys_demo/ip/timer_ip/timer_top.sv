module timer_top (
    input  logic        sys_clk, sys_rst_n, enable, load,
    input  logic [31:0] reload,
    output logic [31:0] count,
    output logic        timer_irq
);
    timer_cnt u_cnt (
        .clk(sys_clk), .rst_n(sys_rst_n), .enable(enable), .load(load),
        .reload(reload), .count(count), .expired(timer_irq)
    );
endmodule
