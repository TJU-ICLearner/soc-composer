// APB word addresses and length feed the DMA controller.
module dma_top (
    input  logic        sys_clk, sys_rst_n,
    input  logic [15:0] paddr,
    input  logic        psel, penable, pwrite,
    input  logic [31:0] pwdata,
    output logic [31:0] prdata,
    output logic        pready, pslverr,
    output logic        mem_req, mem_we,
    output logic [11:0] mem_addr,
    output logic [31:0] mem_wdata,
    input  logic [31:0] mem_rdata,
    input  logic        mem_ready,
    output logic        dma_irq
);
    localparam logic [15:0] SRC = 16'h0000, DST = 16'h0004, LENGTH = 16'h0008, CONTROL = 16'h000c;
    logic [11:0] src_addr, dst_addr, word_count;
    logic busy, access_active, write_ok;
    logic fifo_full, fifo_empty, fifo_push, fifo_pop;

    assign pready = 1'b1;
    assign access_active = psel && penable;
    assign write_ok = access_active && pwrite && !pslverr;

    always_comb begin
        prdata = '0;
        pslverr = 1'b0;
        case (paddr)
            SRC:     prdata = {20'b0, src_addr};
            DST:     prdata = {20'b0, dst_addr};
            LENGTH:  prdata = {20'b0, word_count};
            CONTROL: prdata = {30'b0, dma_irq, busy};
            default: pslverr = access_active;
        endcase
        if (access_active && pwrite) begin
            if (paddr == CONTROL) pslverr = (|pwdata[31:2]) || (pwdata[0] && busy);
            else if (paddr == SRC || paddr == DST || paddr == LENGTH)
                pslverr = busy || (|pwdata[31:12]);
        end
    end

    always_ff @(posedge sys_clk or negedge sys_rst_n) begin
        if (!sys_rst_n) begin
            src_addr <= '0;
            dst_addr <= '0;
            word_count <= '0;
        end else if (write_ok) begin
            case (paddr)
                SRC:    src_addr <= pwdata[11:0];
                DST:    dst_addr <= pwdata[11:0];
                LENGTH: word_count <= pwdata[11:0];
                default: ;
            endcase
        end
    end

    dma_ctrl u_ctrl (
        .clk(sys_clk), .rst_n(sys_rst_n),
        .start(write_ok && paddr == CONTROL && pwdata[0]),
        .clear_irq(write_ok && paddr == CONTROL && pwdata[1]),
        .src_addr(src_addr), .dst_addr(dst_addr), .word_count(word_count),
        .fifo_full(fifo_full), .fifo_empty(fifo_empty), .mem_ready(mem_ready),
        .fifo_push(fifo_push), .fifo_pop(fifo_pop), .mem_req(mem_req),
        .mem_we(mem_we), .mem_addr(mem_addr), .busy(busy), .irq(dma_irq)
    );
    dma_fifo u_fifo (
        .clk(sys_clk), .rst_n(sys_rst_n), .push(fifo_push), .pop(fifo_pop),
        .din(mem_rdata), .dout(mem_wdata), .full(fifo_full), .empty(fifo_empty)
    );
endmodule
