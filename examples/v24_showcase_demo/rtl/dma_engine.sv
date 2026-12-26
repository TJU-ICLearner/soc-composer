// Fast-domain DMA engine bridging APB control registers to an AXI-Stream master.

module dma_engine (
    input  logic   clk_fast,
    input  logic   rst_fast_n,
    apb_if.slave   s_apb,
    axis_if.master m_axis,
    output logic   dma_irq
);
    logic [31:0] ctrl_reg_q;
    logic [1:0]  beat_cnt_q;
    logic        err_q;
    logic        irq_q;

    wire       apb_xfer = s_apb.psel & s_apb.penable;
    wire       addr_oob = |s_apb.paddr[15:8];
    wire [7:0] addr_low = s_apb.paddr[7:0];

    always_ff @(posedge clk_fast or negedge rst_fast_n) begin
        if (!rst_fast_n) begin
            ctrl_reg_q <= 32'h0000_0000;
            beat_cnt_q <= 2'd0;
            err_q      <= 1'b0;
            irq_q      <= 1'b0;
        end else begin
            err_q <= apb_xfer & addr_oob;
            if (apb_xfer && s_apb.pwrite && !addr_oob) begin
                ctrl_reg_q <= s_apb.pwdata ^ {24'd0, addr_low};
            end
            if (m_axis.tready) begin
                beat_cnt_q <= beat_cnt_q + 2'd1;
                irq_q      <= (beat_cnt_q == 2'd3);
            end else begin
                irq_q      <= 1'b0;
            end
        end
    end

    assign s_apb.prdata  = ctrl_reg_q ^ {24'd0, addr_low};
    assign s_apb.pready  = 1'b1;
    assign s_apb.pslverr = err_q;

    assign m_axis.tdata  = ctrl_reg_q[7:0]
                         ^ ctrl_reg_q[15:8]
                         ^ ctrl_reg_q[23:16]
                         ^ ctrl_reg_q[31:24]
                         ^ {6'd0, beat_cnt_q};
    assign m_axis.tvalid = 1'b1;
    assign m_axis.tlast  = (beat_cnt_q == 2'd3);
    assign dma_irq       = irq_q;
endmodule
