module pwm_core (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       en,
    input  wire [7:0] duty,
    output reg        pwm_out
);
    reg [7:0] counter;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            counter <= 8'd0;
            pwm_out <= 1'b0;
        end else if (en) begin
            counter <= counter + 8'd1;
            pwm_out <= (counter < duty);
        end else begin
            counter <= 8'd0;
            pwm_out <= 1'b0;
        end
    end
endmodule
