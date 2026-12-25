module dma_fifo (
    input  logic        clk, rst_n,
    input  logic        push, pop,
    input  logic [31:0] din,
    output logic [31:0] dout,
    output logic        full, empty
);
    logic [1:0] write_ptr, read_ptr;
    logic [2:0] used;
    logic write_word, read_word;

    assign full = used == 3'd4;
    assign empty = used == 3'd0;
    assign write_word = push && !full;
    assign read_word = pop && !empty;

    dma_fifo_mem u_mem (
        .clk(clk), .wr_en(write_word), .wr_addr(write_ptr),
        .rd_addr(read_ptr), .wr_data(din), .rd_data(dout)
    );

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            write_ptr <= '0;
            read_ptr <= '0;
            used <= '0;
        end else begin
            if (write_word) write_ptr <= write_ptr + 2'd1;
            if (read_word) read_ptr <= read_ptr + 2'd1;
            case ({write_word, read_word})
                2'b10: used <= used + 3'd1;
                2'b01: used <= used - 3'd1;
                default: ;
            endcase
        end
    end
endmodule
