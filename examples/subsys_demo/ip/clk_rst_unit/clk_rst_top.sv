// Divide the incoming clock and release the subsystem reset synchronously.
module clk_rst_top (
    input  logic clk_in,
    input  logic arst_n,
    output logic sys_clk,
    output logic sys_rst_n
);
    clk_div u_clk_div (.clk_in(clk_in), .arst_n(arst_n), .clk_out(sys_clk));
    rst_sync u_rst_sync (.clk(sys_clk), .arst_n(arst_n), .rst_n(sys_rst_n));
endmodule
