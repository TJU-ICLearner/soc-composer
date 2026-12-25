module dma_fifo_mem (
    input  logic        clk,
    input  logic        wr_en,
    input  logic [1:0]  wr_addr, rd_addr,
    input  logic [31:0] wr_data,
    output logic [31:0] rd_data
);
    logic [31:0] words [0:3];

    always_ff @(posedge clk) begin
        if (wr_en) words[wr_addr] <= wr_data;
    end

    assign rd_data = words[rd_addr];
endmodule
