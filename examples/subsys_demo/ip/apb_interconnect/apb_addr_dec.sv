module apb_addr_dec (
    input  logic       psel,
    input  logic [7:0] page,
    output logic [2:0] select
);
    always_comb begin
        select = 3'b000;
        if (psel) begin
            case (page)
                8'h00: select = 3'b001;
                8'h01: select = 3'b010;
                8'h02: select = 3'b100;
                default: select = 3'b000;
            endcase
        end
    end
endmodule
