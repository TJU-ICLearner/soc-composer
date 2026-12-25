module sram_bank_top (
    input  logic        sys_clk, sys_rst_n,
    input  logic        test_en,
    input  logic        mem_req, mem_we,
    input  logic [11:0] mem_addr,
    input  logic [31:0] mem_wdata,
    output logic [31:0] mem_rdata,
    output logic        mem_ready
);
    logic array_en;

    sram_ctrl_core u_ctrl (
        .clk(sys_clk), .rst_n(sys_rst_n), .req(mem_req), .array_en(array_en), .ready(mem_ready)
    );
    // Test mode permits array reads while protecting stored words.
    sram_array u_array (
        .clk(sys_clk), .en(array_en), .we(mem_we && !test_en), .addr(mem_addr),
        .wdata(mem_wdata), .rdata(mem_rdata)
    );
endmodule
