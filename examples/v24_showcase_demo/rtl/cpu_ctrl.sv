// Fast-domain CPU controller driving APB master transactions and a fast data bus.

module cpu_ctrl (
    input  logic       clk_fast,
    input  logic       rst_fast_n,
    apb_if.master      m_apb,
    output logic [7:0] data_fast,
    input  logic       test_mode
);
    logic [15:0] addr_q;
    logic [31:0] wdata_q;
    logic        phase_q;
    logic [7:0]  data_q;

    always_ff @(posedge clk_fast or negedge rst_fast_n) begin
        if (!rst_fast_n) begin
            addr_q  <= 16'h0000;
            wdata_q <= 32'h0000_0001;
            phase_q <= 1'b0;
            data_q  <= 8'h00;
        end else if (test_mode) begin
            addr_q  <= 16'h0000;
            wdata_q <= 32'hA5A5_0001;
            phase_q <= 1'b0;
            data_q  <= 8'h5A;
        end else begin
            phase_q <= ~phase_q;
            if (phase_q && m_apb.pready) begin
                addr_q  <= addr_q + 16'd4;
                wdata_q <= wdata_q + 32'd1;
                data_q  <= m_apb.prdata[7:0]
                         ^ m_apb.prdata[15:8]
                         ^ m_apb.prdata[23:16]
                         ^ m_apb.prdata[31:24]
                         ^ {7'd0, m_apb.pslverr};
            end
        end
    end

    assign m_apb.paddr   = addr_q;
    assign m_apb.psel    = ~test_mode;
    assign m_apb.penable = phase_q & ~test_mode;
    assign m_apb.pwrite  = addr_q[2];
    assign m_apb.pwdata  = wdata_q;
    assign data_fast     = data_q;
endmodule
