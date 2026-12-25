module sram_array (
    input  logic        clk, en, we,
    input  logic [11:0] addr,
    input  logic [31:0] wdata,
    output logic [31:0] rdata
);
    logic [31:0] words [0:4095];

    always_ff @(posedge clk) begin
        if (en) begin
            if (we) words[addr] <= wdata;
            else    rdata <= words[addr];
        end
    end
endmodule
