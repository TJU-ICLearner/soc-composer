// Each peripheral owns a 256-byte APB page and sees the address within it.
module apb_xbar (
    input  logic        sys_clk, sys_rst_n,
    input  logic [15:0] paddr,
    input  logic        psel, penable, pwrite,
    input  logic [31:0] pwdata,
    output logic [31:0] prdata,
    output logic        pready, pslverr,

    output logic [7:0]  m0_paddr, m1_paddr, m2_paddr,
    output logic        m0_psel, m1_psel, m2_psel,
    output logic        m0_penable, m1_penable, m2_penable,
    output logic        m0_pwrite, m1_pwrite, m2_pwrite,
    output logic [31:0] m0_pwdata, m1_pwdata, m2_pwdata,
    input  logic [31:0] m0_prdata, m1_prdata, m2_prdata,
    input  logic        m0_pready, m1_pready, m2_pready,
    input  logic        m0_pslverr, m1_pslverr, m2_pslverr
);
    logic enabled;
    logic [2:0] select;

    always_ff @(posedge sys_clk or negedge sys_rst_n) begin
        if (!sys_rst_n) enabled <= 1'b0;
        else            enabled <= 1'b1;
    end

    apb_addr_dec u_dec (.psel(psel && enabled), .page(paddr[15:8]), .select(select));
    apb_rdata_mux u_mux (
        .select(select), .access_active(psel && penable && enabled),
        .rdata0(m0_prdata), .rdata1(m1_prdata), .rdata2(m2_prdata),
        .ready({m2_pready, m1_pready, m0_pready}),
        .error({m2_pslverr, m1_pslverr, m0_pslverr}),
        .prdata(prdata), .pready(pready), .pslverr(pslverr)
    );

    assign {m2_psel, m1_psel, m0_psel} = select;
    assign {m2_paddr, m1_paddr, m0_paddr} = {3{paddr[7:0]}};
    assign {m2_penable, m1_penable, m0_penable} = {3{penable}};
    assign {m2_pwrite, m1_pwrite, m0_pwrite} = {3{pwrite}};
    assign {m2_pwdata, m1_pwdata, m0_pwdata} = {3{pwdata}};
endmodule
