module mac_top import mac_pkg::*; (
    input  logic              clk,
    input  logic              rst_n,
    input  logic              mac_en,
    input  logic              mac_clear,
    input  logic [DATA_W-1:0] sample_a,
    input  logic [DATA_W-1:0] sample_b,
    output logic [ACC_W-1:0]  mac_result,
    output logic              mac_valid
);
    mac_core u_core (
        .clk       (clk),
        .rst_n     (rst_n),
        .en        (mac_en),
        .clear     (mac_clear),
        .a_data    (sample_a),
        .b_data    (sample_b),
        .acc_out   (mac_result),
        .valid_out (mac_valid)
    );
endmodule
