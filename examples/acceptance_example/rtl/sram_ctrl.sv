module sram_ctrl (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        req,
    input  logic        we,
    input  logic [7:0]  addr,
    input  logic [31:0] wdata,
    output logic [31:0] rdata,
    output logic        ready
);
    logic [31:0] memory [0:255];

    always_ff @(posedge clk) begin
        if (rst_n && req && we)
            memory[addr] <= wdata;
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rdata <= '0;
            ready <= 1'b0;
        end else begin
            ready <= req;
            if (req && !we)
                rdata <= memory[addr];
        end
    end
endmodule
