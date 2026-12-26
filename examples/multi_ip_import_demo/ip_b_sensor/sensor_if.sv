interface sensor_if #(
    parameter int WIDTH = 16
);
    logic [WIDTH-1:0] data;
    logic             valid;
    logic             ready;

    modport producer (
        output data,
        output valid,
        input  ready
    );

    modport consumer (
        input  data,
        input  valid,
        output ready
    );
endinterface
