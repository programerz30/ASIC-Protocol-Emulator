`timescale 1ns/1ps
// Harness used by lockstep.py. Not a pass/fail testbench by itself: it runs a
// program with a given input stimulus and writes the core's full state after
// every cycle, so Python can compare it with the golden model.
//
//   vvp lockstep.vvp +prog=prog.hex +in=stim.hex +out=trace.txt +cycles=N
module tb_lockstep;
    reg clk = 0, rst = 1;
    reg  [7:0] pins_in = 8'd0;
    reg  [2:0] aux_in  = 3'd0;
    wire [2:0] aux_oe;
    wire [7:0] claim_pins, mbx_data;
    wire [2:0] claim_aux;
    wire       mbx_we;
    wire [1:0] mbx_idx;
    wire [7:0] pins_out;
    wire [7:0] imem_addr;
    wire       halted;

    reg [15:0] mem  [0:255];
    reg [15:0] stim [0:131071];
    wire [15:0] imem_data = mem[imem_addr];

    pemu_core dut (.clk(clk), .rst(rst), .pins_in(pins_in), .pins_out(pins_out),
                   .aux_in(aux_in), .aux_oe(aux_oe),
                   .mbx_rdata(32'd0), .claim_pins(claim_pins), .claim_aux(claim_aux),
                   .mbx_we(mbx_we), .mbx_idx(mbx_idx), .mbx_data(mbx_data),
                   .imem_addr(imem_addr), .imem_data(imem_data), .halted(halted));

    always #5 clk = ~clk;

    reg [8*256-1:0] progfile, infile, outfile;
    integer cycles, n, fd;

    initial begin
        for (n = 0; n < 256;   n = n + 1) mem[n]  = 16'h0000;   // 0000 = NOP
        for (n = 0; n < 131072; n = n + 1) stim[n] = 16'h0000;
        if (!$value$plusargs("prog=%s", progfile)) begin
            $display("missing +prog=<file>"); $finish;
        end
        if (!$value$plusargs("out=%s", outfile)) begin
            $display("missing +out=<file>"); $finish;
        end
        if ($value$plusargs("in=%s", infile)) $readmemh(infile, stim);
        if (!$value$plusargs("cycles=%d", cycles)) cycles = 100;
        $readmemh(progfile, mem);

        fd = $fopen(outfile, "w");
        repeat (2) @(posedge clk);          // two cycles of reset
        #1 rst = 0;
        for (n = 0; n < cycles; n = n + 1) begin
            pins_in = stim[n][7:0];         // input applied during cycle n
            aux_in  = stim[n][10:8];
            @(posedge clk); #1;             // end of cycle n: sample state
            $fwrite(fd, "%02x %02x%02x%02x%02x %0d %02x %04x %0d %0d %02x %x %0d %0d %02x\n",
                    dut.pc, dut.regs[0], dut.regs[1], dut.regs[2], dut.regs[3],
                    dut.f, pins_out, dut.d, halted, aux_oe,
                    claim_pins, claim_aux, mbx_we, mbx_idx, mbx_data);
        end
        $fclose(fd);
        $finish;
    end
endmodule
