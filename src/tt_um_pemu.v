`timescale 1ns/1ps
// Tiny Tapeout top level for pemu.
//
//   ui_in[7:0]   protocol inputs   (into the core's 2-flop synchronizer)
//   uo_out[7:0]  protocol outputs  (driven by the program)
//   uio_in[0]    SCK      \
//   uio_in[1]    MOSI      } program loader (SPI mode 0, write-only)
//   uio_in[2]    CS_N     /
//   uio_out[4]   running  (core is executing)
//   uio_out[5]   halted   (program reached HALT)
//   uio[3], uio[6], uio[7]   aux pins 0..2: open-drain bus lines (e.g. I2C SDA, SCL).
//                the program pulls them low or releases them; an external pull-up
//                makes a released line high. They are also readable (SAMPA).
//
// Protocol: hold CS_N low, clock in 16-bit words MSB first (word 0 first),
// raise CS_N. The core stays in reset while loading and starts at address 0
// once CS_N is high. Loading again restarts the new program.
module tt_um_programerz30_pemu (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
    localparam AW = 6;                       // 64 program words

    wire rst = ~rst_n;

    wire          we;
    wire [AW-1:0] waddr;
    wire [15:0]   wdata;
    wire          loading, loaded;

    spi_loader #(.AW(AW)) loader (
        .clk(clk), .rst(rst),
        .sck(uio_in[0]), .mosi(uio_in[1]), .cs_n(uio_in[2]),
        .we(we), .waddr(waddr), .wdata(wdata),
        .active(loading), .loaded(loaded)
    );

    wire          core_rst = rst | loading | ~loaded;
    wire [AW-1:0] imem_addr;
    wire [15:0]   imem_data;
    wire          halted;
    wire [2:0]    aux_oe;

    prog_mem #(.AW(AW)) pmem (
        .clk(clk), .we(we), .waddr(waddr), .wdata(wdata),
        .raddr(imem_addr), .rdata(imem_data)
    );

    pemu_core #(.AW(AW)) core (
        .clk(clk), .rst(core_rst), .pins_in(ui_in), .pins_out(uo_out),
        .aux_in({uio_in[7], uio_in[6], uio_in[3]}), .aux_oe(aux_oe),
        .imem_addr(imem_addr), .imem_data(imem_data), .halted(halted)
    );

    wire running = ~core_rst & ~halted;
    // Aux pins are open-drain: the output value is always 0, the output enable pulls the line low.
    assign uio_out = {2'b00, halted, running, 4'b0000};
    assign uio_oe  = {aux_oe[2], aux_oe[1], 2'b11, aux_oe[0], 3'b000};

    wire _unused = &{ena, uio_in[5:4], 1'b0};
endmodule
