module sram_ctrl_core (
    input  logic clk, rst_n, req,
    output logic array_en, ready
);
    assign array_en = req && !ready;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) ready <= 1'b0;
        else        ready <= array_en;
    end
endmodule
