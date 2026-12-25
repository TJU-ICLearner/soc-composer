// Alternate SRAM read bursts and write bursts using a four-word staging FIFO.
module dma_ctrl (
    input  logic        clk, rst_n,
    input  logic        start, clear_irq,
    input  logic [11:0] src_addr, dst_addr, word_count,
    input  logic        fifo_full, fifo_empty, mem_ready,
    output logic        fifo_push, fifo_pop,
    output logic        mem_req, mem_we,
    output logic [11:0] mem_addr,
    output logic        busy, irq
);
    typedef enum logic [1:0] {IDLE, FILL, DRAIN} transfer_state;
    transfer_state state;
    logic [11:0] read_addr, write_addr, reads_left, writes_left;

    assign busy = state != IDLE;
    assign mem_req = ((state == FILL) && !fifo_full && (reads_left != 0)) ||
                     ((state == DRAIN) && !fifo_empty);
    assign mem_we = state == DRAIN;
    assign mem_addr = mem_we ? write_addr : read_addr;
    assign fifo_push = mem_req && mem_ready && !mem_we;
    assign fifo_pop = mem_req && mem_ready && mem_we;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= IDLE;
            read_addr <= '0;
            write_addr <= '0;
            reads_left <= '0;
            writes_left <= '0;
            irq <= 1'b0;
        end else begin
            if (clear_irq) irq <= 1'b0;
            case (state)
                IDLE: if (start && (word_count != 0)) begin
                    read_addr <= src_addr;
                    write_addr <= dst_addr;
                    reads_left <= word_count;
                    writes_left <= word_count;
                    irq <= 1'b0;
                    state <= FILL;
                end
                FILL: if (fifo_full || reads_left == 0) begin
                    state <= DRAIN;
                end else if (fifo_push) begin
                    read_addr <= read_addr + 12'd1;
                    reads_left <= reads_left - 12'd1;
                end
                DRAIN: if (fifo_empty) begin
                    state <= FILL;
                end else if (fifo_pop) begin
                    write_addr <= write_addr + 12'd1;
                    writes_left <= writes_left - 12'd1;
                    if (writes_left == 12'd1) begin
                        irq <= 1'b1;
                        state <= IDLE;
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
