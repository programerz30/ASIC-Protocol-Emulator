// Tiny Tapeout top level for pemu: up to three cores side by side.
//
//   ui_in[7:0]   protocol inputs   (every core sees them, through its own 2-flop synchronizer)
//   uo_out[7:0]  protocol outputs  (each pin is driven by the core that OWNS it)
//   uio_in[0]    SCK      \
//   uio_in[1]    MOSI      } program loader (SPI mode 0, write-only)
//   uio_in[2]    CS_N     /
//   uio_out[4]   running  (the cores are executing)
//   uio_out[5]   halted   (every running core has reached HALT)
//   uio[3], uio[6], uio[7]   aux pins 0..2: open-drain bus lines (e.g. I2C SDA, SCL),
//                pulled low or released by the core that owns them, readable with SAMPA
//
// Loading: hold CS_N low, clock in 16-bit words MSB first (word 0 first), raise CS_N.
// The image is split into banks of 128 words: core i runs bank i. A core only starts if the
// image is long enough to reach its bank, so a program of up to 128 words runs on core 0 alone.
// At reset core 0 owns all pins; cores take pins with CLAIM / CLAIMA. Cores talk through a
// 4-byte mailbox (MPUT / MGET). Claims and mailbox writes take effect one cycle after the
// instruction (lowest core number wins a tie). See docs/isa.md.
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
    localparam NC  = 3;                       // cores
    localparam BAW = 7;                       // address bits in one bank: 128 words per core
    localparam AW  = 9;                       // 9-bit loader address; physical memory is capped at 384 words

    wire rst = ~rst_n;

    wire          we;
    wire [AW-1:0] waddr;
    wire [15:0]   wdata;
    wire          loading, loaded;
    wire [AW:0]   nwords;

    spi_loader #(.AW(AW), .MAX_WORDS(NC*(1<<BAW))) loader (
        .clk(clk), .rst(rst),
        .sck(uio_in[0]), .mosi(uio_in[1]), .cs_n(uio_in[2]),
        .we(we), .waddr(waddr), .wdata(wdata),
        .active(loading), .nwords(nwords), .loaded(loaded)
    );

    wire core_rst = rst | loading | ~loaded;

    // a core exists if the loaded image reaches its bank
    wire [NC-1:0] active;
    genvar g;
    generate
        for (g = 0; g < NC; g = g + 1) begin : act
            assign active[g] = (nwords > (g << BAW));
        end
    endgenerate

    wire [BAW*NC-1:0] raddr_v;
    wire [16*NC-1:0]  rdata_v;

    prog_mem #(.NC(NC), .BAW(BAW), .AW(AW)) pmem (
        .clk(clk), .we(we), .waddr(waddr), .wdata(wdata),
        .raddr(raddr_v), .rdata(rdata_v)
    );

    // ---------------------------------------------------------------- the cores
    wire [8*NC-1:0] pins_out_v;
    wire [3*NC-1:0] aux_oe_v;
    wire [NC-1:0]   halted_v;
    wire [8*NC-1:0] claim_pins_v;
    wire [3*NC-1:0] claim_aux_v;
    wire [NC-1:0]   mbx_we_v;
    wire [2*NC-1:0] mbx_idx_v;
    wire [8*NC-1:0] mbx_data_v;
    reg  [31:0]     mbx_r;                    // the shared mailbox: 4 byte slots

    generate
        for (g = 0; g < NC; g = g + 1) begin : cores
            pemu_core #(.AW(BAW), .CORE_ID(g)) core (
                .clk(clk), .rst(core_rst | ~active[g]),
                .pins_in(ui_in), .pins_out(pins_out_v[8*g +: 8]),
                .aux_in({uio_in[7], uio_in[6], uio_in[3]}), .aux_oe(aux_oe_v[3*g +: 3]),
                .imem_addr(raddr_v[BAW*g +: BAW]), .imem_data(rdata_v[16*g +: 16]),
                .halted(halted_v[g]),
                .mbx_rdata(mbx_r), .claim_pins(claim_pins_v[8*g +: 8]), .claim_aux(claim_aux_v[3*g +: 3]),
                .mbx_we(mbx_we_v[g]), .mbx_idx(mbx_idx_v[2*g +: 2]), .mbx_data(mbx_data_v[8*g +: 8])
            );
        end
    endgenerate

    // ------------------------------------------- shared resources: pin owners and mailbox
    reg [15:0] own_pin_r;                     // 2 bits per output pin: the owning core
    reg [5:0]  own_aux_r;                     // 2 bits per aux pin
    integer i, n;
    always @(posedge clk) begin
        if (core_rst) begin
            own_pin_r <= 16'd0;               // core 0 owns everything after reset
            own_aux_r <= 6'd0;
            mbx_r     <= 32'd0;
        end else begin
            for (i = NC - 1; i >= 0; i = i - 1) begin     // high to low: the lowest core wins a tie
                for (n = 0; n < 8; n = n + 1)
                    if (claim_pins_v[8*i + n]) own_pin_r[2*n +: 2] <= i[1:0];
                for (n = 0; n < 3; n = n + 1)
                    if (claim_aux_v[3*i + n]) own_aux_r[2*n +: 2] <= i[1:0];
                if (mbx_we_v[i]) mbx_r[8*mbx_idx_v[2*i +: 2] +: 8] <= mbx_data_v[8*i +: 8];
            end
        end
    end

    // each output pin takes the value of the register of the core that owns it
    wire [2:0] aux_oe;
    generate
        for (g = 0; g < 8; g = g + 1) begin : outmux
            wire [NC-1:0] cand = {pins_out_v[16 + g], pins_out_v[8 + g], pins_out_v[g]};
            // Owners are reset to 0 and assigned only core IDs 0..2.
            assign uo_out[g] = cand[own_pin_r[2*g +: 2]];
        end
        for (g = 0; g < 3; g = g + 1) begin : auxmux
            wire [NC-1:0] cand = {aux_oe_v[6 + g], aux_oe_v[3 + g], aux_oe_v[g]};
            assign aux_oe[g] = cand[own_aux_r[2*g +: 2]];
        end
    endgenerate

    wire all_halted = &(halted_v | ~active);
    wire halted  = ~core_rst & all_halted;
    wire running = ~core_rst & ~all_halted;
    // Aux pins are open-drain: the output value is always 0, the output enable pulls the line low.
    assign uio_out = {2'b00, halted, running, 4'b0000};
    assign uio_oe  = {aux_oe[2], aux_oe[1], 2'b11, aux_oe[0], 3'b000};

    wire _unused = &{ena, uio_in[5:4], 1'b0};
endmodule
