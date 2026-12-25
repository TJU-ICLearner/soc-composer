module fifo #(
    parameter int DATA_WIDTH = 32,
    parameter int ADDR_WIDTH = 4
) (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  wr_en,
    input  logic                  rd_en,
    input  logic [DATA_WIDTH-1:0] din,
    output logic [DATA_WIDTH-1:0] dout,
    output logic                  empty,
    output logic                  full
);
    localparam int DEPTH = 2 ** ADDR_WIDTH;
    logic [DATA_WIDTH-1:0] memory [0:DEPTH-1];
    logic [ADDR_WIDTH:0] read_pointer, write_pointer;
    logic [ADDR_WIDTH-1:0] read_index, write_index;

    assign read_index = read_pointer[ADDR_WIDTH-1:0];
    assign write_index = write_pointer[ADDR_WIDTH-1:0];
    assign empty = read_pointer == write_pointer;
    assign full = read_index == write_index && read_pointer[ADDR_WIDTH] != write_pointer[ADDR_WIDTH];

    always_ff @(posedge clk) begin
        if (rst_n && wr_en && !full)
            memory[write_index] <= din;
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            read_pointer <= '0;
            write_pointer <= '0;
            dout <= '0;
        end else begin
            if (wr_en && !full)
                write_pointer <= write_pointer + 1'b1;
            if (rd_en && !empty) begin
                dout <= memory[read_index];
                read_pointer <= read_pointer + 1'b1;
            end
        end
    end
endmodule
