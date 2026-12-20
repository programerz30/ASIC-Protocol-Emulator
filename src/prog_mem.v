`timescale 1ns/1ps
// Program memory: synchronous write (from the SPI loader), combinational read
// (so the core gets its instruction in the same cycle).
module prog_mem #(
    parameter AW = 6
) (
    input  wire          clk,
    input  wire          we,
    input  wire [AW-1:0] waddr,
    input  wire [15:0]   wdata,
    input  wire [AW-1:0] raddr,
    output wire [15:0]   rdata
);
    reg [15:0] mem [0:(1<<AW)-1];
    always @(posedge clk)
        if (we) mem[waddr] <= wdata;
    assign rdata = mem[raddr];
endmodule
