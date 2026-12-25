module uart_tx #(
    parameter int CLKS_PER_BIT = 8
) (
    input  logic       clk, rst_n, start,
    input  logic [7:0] data,
    output logic       tx, busy
);
    localparam int COUNT_WIDTH = (CLKS_PER_BIT > 1) ? $clog2(CLKS_PER_BIT) : 1;
    localparam logic [COUNT_WIDTH-1:0] LAST_TICK = COUNT_WIDTH'(CLKS_PER_BIT - 1);
    logic [COUNT_WIDTH-1:0] ticks;
    logic [9:0] frame;
    logic [3:0] bits_left;

    assign busy = bits_left != 0;
    assign tx = busy ? frame[0] : 1'b1;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ticks <= '0;
            frame <= '1;
            bits_left <= '0;
        end else if (!busy && start) begin
            ticks <= LAST_TICK;
            frame <= {1'b1, data, 1'b0};
            bits_left <= 4'd10;
        end else if (busy) begin
            if (ticks == 0) begin
                ticks <= LAST_TICK;
                frame <= {1'b1, frame[9:1]};
                bits_left <= bits_left - 4'd1;
            end else begin
                ticks <= ticks - 1'b1;
            end
        end
    end
endmodule
