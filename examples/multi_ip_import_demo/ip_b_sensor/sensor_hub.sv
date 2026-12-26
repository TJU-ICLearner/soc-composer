module sensor_hub #(
    parameter int WIDTH = 16
) (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             sensor_en,
    input  logic [WIDTH-1:0] sensor_raw,
    input  logic             sample_ready,
    output logic [WIDTH-1:0] sample_data,
    output logic             sample_valid
);
    sensor_if #(.WIDTH(WIDTH)) u_sensor_if ();

    assign u_sensor_if.ready = sample_ready;
    assign sample_data       = u_sensor_if.data;
    assign sample_valid      = u_sensor_if.valid;

    sensor_core #(.WIDTH(WIDTH)) u_core (
        .clk    (clk),
        .rst_n  (rst_n),
        .enable (sensor_en),
        .raw_in (sensor_raw),
        .out_if (u_sensor_if.producer)
    );
endmodule
