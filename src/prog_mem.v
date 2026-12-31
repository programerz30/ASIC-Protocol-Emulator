// Program memory split into one bank per core, with no unused addresses above the last bank.
module prog_mem #(
    parameter NC  = 3,        // cores
    parameter BAW = 7,        // address bits inside one bank (128 words)
    parameter AW  = 9         // address bits of the whole memory (2 bank bits + BAW)
) (
    input  wire              clk,
    input  wire              we,
    input  wire [AW-1:0]     waddr,
    input  wire [15:0]       wdata,
    input  wire [BAW*NC-1:0] raddr,     // one bank-relative address per core
    output wire [16*NC-1:0]  rdata      // one instruction per core
);
    reg [15:0] mem [0:NC*(1<<BAW)-1];
    always @(posedge clk)
        if (we && waddr < NC*(1<<BAW)) mem[waddr] <= wdata;

    genvar g;
    generate
        for (g = 0; g < NC; g = g + 1) begin : ports
            wire [BAW-1:0] a = raddr[BAW*g +: BAW];
            assign rdata[16*g +: 16] = mem[(g << BAW) + a];
        end
    endgenerate
endmodule
