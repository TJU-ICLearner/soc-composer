module uart_rx #(
    parameter int CLKS_PER_BIT = 8
) (
    input  logic       clk, rst_n, rx,
    output logic [7:0] data,
    output logic       valid
);
    localparam int COUNT_WIDTH = (CLKS_PER_BIT > 1) ? $clog2(CLKS_PER_BIT) : 1;
    localparam logic [COUNT_WIDTH-1:0] LAST_TICK = COUNT_WIDTH'(CLKS_PER_BIT - 1);
    localparam logic [COUNT_WIDTH-1:0] MID_TICK = COUNT_WIDTH'((CLKS_PER_BIT - 1) / 2);
    typedef enum logic [1:0] {IDLE, START, DATA_BITS, STOP} receive_state;
    receive_state state;
    (* async_reg = "true" *) logic rx_meta, rx_sample;
    logic [COUNT_WIDTH-1:0] ticks;
    logic [2:0] bit_index;
    logic [7:0] shift;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rx_meta <= 1'b1;
            rx_sample <= 1'b1;
        end else begin
            rx_meta <= rx;
            rx_sample <= rx_meta;
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= IDLE;
            ticks <= '0;
            bit_index <= '0;
            shift <= '0;
            data <= '0;
            valid <= 1'b0;
        end else begin
            valid <= 1'b0;
            if (state == IDLE) begin
                if (!rx_sample) begin
                    state <= START;
                    ticks <= MID_TICK;
                end
            end else if (ticks != 0) begin
                ticks <= ticks - 1'b1;
            end else begin
                ticks <= LAST_TICK;
                case (state)
                    START: begin
                        state <= rx_sample ? IDLE : DATA_BITS;
                        bit_index <= '0;
                    end
                    DATA_BITS: begin
                        shift <= {rx_sample, shift[7:1]};
                        bit_index <= bit_index + 3'd1;
                        if (bit_index == 3'd7) state <= STOP;
                    end
                    STOP: begin
                        if (rx_sample) begin
                            data <= shift;
                            valid <= 1'b1;
                        end
                        state <= IDLE;
                    end
                    default: state <= IDLE;
                endcase
            end
        end
    end
endmodule
