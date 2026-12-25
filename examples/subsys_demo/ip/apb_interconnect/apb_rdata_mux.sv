module apb_rdata_mux (
    input  logic [2:0]  select,
    input  logic        access_active,
    input  logic [31:0] rdata0, rdata1, rdata2,
    input  logic [2:0]  ready, error,
    output logic [31:0] prdata,
    output logic        pready, pslverr
);
    always_comb begin
        case (select)
            3'b001: {prdata, pready, pslverr} = {rdata0, ready[0], error[0]};
            3'b010: {prdata, pready, pslverr} = {rdata1, ready[1], error[1]};
            3'b100: {prdata, pready, pslverr} = {rdata2, ready[2], error[2]};
            default: {prdata, pready, pslverr} = {32'b0, access_active, access_active};
        endcase
    end
endmodule
