module gpio_ctrl (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [7:0] oe,
    input  logic [7:0] out_data,
    output logic [7:0] in_data,
    inout  wire  [7:0] gpio
);
    logic [7:0] drive_enable, drive_data;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            drive_enable <= '0;
            drive_data <= '0;
            in_data <= '0;
        end else begin
            drive_enable <= oe;
            drive_data <= out_data;
            in_data <= gpio;
        end
    end

    for (genvar index = 0; index < 8; index++) begin : pins
        assign gpio[index] = drive_enable[index] ? drive_data[index] : 1'bz;
    end
endmodule
