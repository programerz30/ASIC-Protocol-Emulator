// Program memory split into one bank per core.
//
// A single array with one write port (the SPI loader writes it) and one combinational
// read port per core. Core g reads only its own bank: words g*2**BAW .. (g+1)*2**BAW-1.
module prog_mem #(
    parameter NC  = 4,        // cores
    parameter BAW = 6,        // address bits inside one bank (64 words)
    parameter AW  = 8         // address bits of the whole memory (2 bank bits + BAW)
) (
    input  wire              clk,
    input  wire              we,
    input  wire [AW-1:0]     waddr,
    input  wire [15:0]       wdata,
    input  wire [BAW*NC-1:0] raddr,     // one bank-relative address per core
    output wire [16*NC-1:0]  rdata      // one instruction per core
);
    genvar g;
    generate
        for (g = 0; g < NC; g = g + 1) begin : ports
            wire [BAW-1:0] a = raddr[BAW*g +: BAW];
            wire bank_we = we && (waddr[AW-1:BAW] == g);
            reg [15:0] mem [0:(1<<BAW)-1];

            always @(posedge clk)
                if (bank_we) mem[waddr[BAW-1:0]] <= wdata;

            assign rdata[16*g +: 16] = mem[a];
        end
    endgenerate
endmodule
