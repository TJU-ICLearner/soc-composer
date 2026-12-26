`include "mac_defs.svh"

module mac_core import mac_pkg::*; (
    input  logic              clk,
    input  logic              rst_n,
    input  logic              en,
    input  logic              clear,
    input  logic [DATA_W-1:0] a_data,
    input  logic [DATA_W-1:0] b_data,
    output logic [ACC_W-1:0]  acc_out,
    output logic              valid_out
);
    logic [ACC_W-1:0] prod;

    assign prod = {{(ACC_W - DATA_W){1'b0}}, a_data} * {{(ACC_W - DATA_W){1'b0}}, b_data};

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            acc_out   <= '0;
            valid_out <= 1'b0;
        end else if (clear) begin
            acc_out   <= '0;
            valid_out <= 1'b0;
        end else if (en && `MAC_DEFAULT_EN) begin
            acc_out   <= acc_out + prod;
            valid_out <= 1'b1;
        end else begin
            valid_out <= 1'b0;
        end
    end
endmodule
