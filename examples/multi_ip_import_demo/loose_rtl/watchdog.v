module watchdog (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       wdt_kick,
    input  wire [7:0] wdt_limit,
    output reg        wdt_irq
);
    reg [7:0] timer;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            timer   <= 8'd0;
            wdt_irq <= 1'b0;
        end else if (wdt_kick) begin
            timer   <= 8'd0;
            wdt_irq <= 1'b0;
        end else if (timer >= wdt_limit) begin
            wdt_irq <= 1'b1;
        end else begin
            timer   <= timer + 8'd1;
        end
    end
endmodule
