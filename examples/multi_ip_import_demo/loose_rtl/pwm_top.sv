module pwm_top (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       pwm_en,
    input  logic [7:0] duty_cycle,
    output logic       pwm_out
);
    pwm_core u_pwm_core (
        .clk     (clk),
        .rst_n   (rst_n),
        .en      (pwm_en),
        .duty    (duty_cycle),
        .pwm_out (pwm_out)
    );
endmodule
