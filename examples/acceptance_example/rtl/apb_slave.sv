module apb_slave #(
    parameter int ADDR_WIDTH = 8,
    parameter int DATA_WIDTH = 32
) (
    input  logic                  pclk,
    input  logic                  presetn,
    input  logic [ADDR_WIDTH-1:0] paddr,
    input  logic                  pwrite,
    input  logic [DATA_WIDTH-1:0] pwdata,
    output logic [DATA_WIDTH-1:0] prdata,
    output logic                  pslverr
);
    logic [DATA_WIDTH-1:0] control;

    always_ff @(posedge pclk or negedge presetn) begin
        if (!presetn)
            control <= '0;
        else if (pwrite && paddr == '0)
            control <= pwdata;
    end

    assign prdata = paddr == '0 ? control : '0;
    assign pslverr = paddr != '0;
endmodule
