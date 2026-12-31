`timescale 1ns/1ps
// System-level harness: drives the REAL top level (tt_um_programerz30_pemu) the way the
// outside world would. It loads the program through the SPI loader, then runs
// with a given input stimulus and records uo_out + halted every cycle.
//
//   vvp top.vvp +prog=prog.hex +words=N +in=stim.hex +out=trace.txt +cycles=N [+reload=1]
// +reload=1 first loads and runs a different dummy program, then loads the
// real one, to prove that re-loading a running chip works. The dummy frame
// ends with 5 stray clock bits that must be discarded.
module tb_top;
    reg clk = 0, rst_n = 0, ena = 1;
    reg  [7:0] ui_in  = 8'd0;
    reg  [7:0] uio_in = 8'b0000_0100;       // CS_N high, SCK low
    wire [7:0] uo_out, uio_out, uio_oe;

    tt_um_programerz30_pemu dut (.ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out),
                    .uio_oe(uio_oe), .ena(ena), .clk(clk), .rst_n(rst_n));

    always #5 clk = ~clk;

    reg [15:0] mem  [0:1023];
    reg [15:0] stim [0:131071];
    reg [8*256-1:0] progfile, infile, outfile;
    integer cycles, words, reload, expect_nwords, check_nwords, n, fd;

    task spi_word(input [15:0] w);
        integer i;
        begin
            for (i = 15; i >= 0; i = i - 1) begin
                uio_in[1] = w[i];            // MOSI, stable before the rising edge
                #40 uio_in[0] = 1'b1;        // SCK high
                #40 uio_in[0] = 1'b0;        // SCK low   (sck = clk/8)
            end
        end
    endtask

    task spi_partial(input integer nbits);   // an incomplete word: must be discarded
        integer i;
        begin
            for (i = 0; i < nbits; i = i + 1) begin
                uio_in[1] = 1'b1;
                #40 uio_in[0] = 1'b1;
                #40 uio_in[0] = 1'b0;
            end
        end
    endtask

    task wait_core_running;
        begin
            n = 0;
            while (dut.core_rst && n < 200) begin @(posedge clk); #1; n = n + 1; end
        end
    endtask

    initial begin
        for (n = 0; n < 1024;   n = n + 1) mem[n]  = 16'h0000;
        for (n = 0; n < 131072; n = n + 1) stim[n] = 16'h0000;
        if (!$value$plusargs("prog=%s", progfile))  begin $display("missing +prog"); $finish; end
        if (!$value$plusargs("out=%s", outfile))    begin $display("missing +out");  $finish; end
        if (!$value$plusargs("words=%d", words))    words = 0;
        if (!$value$plusargs("cycles=%d", cycles))  cycles = 100;
        if (!$value$plusargs("reload=%d", reload))  reload = 0;
        check_nwords = $value$plusargs("expect_nwords=%d", expect_nwords);
        if ($value$plusargs("in=%s", infile)) $readmemh(infile, stim);
        $readmemh(progfile, mem);

        fd = $fopen(outfile, "w");
        repeat (4) @(posedge clk);
        #1 rst_n = 1;
        repeat (3) @(posedge clk);

        if (reload) begin                    // dummy program: outi 0xFF ; halt
            #1 uio_in[2] = 0; #100;
            spi_word(16'h50FF); spi_word(16'hF000);
            spi_partial(5);                  // stray bits at the end of the frame
            #100 uio_in[2] = 1;
            repeat (60) @(posedge clk);      // let the dummy run and halt
        end

        #1 uio_in[2] = 0; #100;              // CS_N low: start the real frame
        for (n = 0; n < words; n = n + 1) spi_word(mem[n]);
        #100 uio_in[2] = 1;                  // CS_N high: run
        wait_core_running;                   // start the trace on the first core cycle
        if (check_nwords && dut.nwords !== expect_nwords)
            $fatal(1, "loader accepted %0d words; expected %0d", dut.nwords, expect_nwords);

        for (n = 0; n < cycles; n = n + 1) begin
            ui_in = stim[n][7:0];
            uio_in[3] = stim[n][8];                 // aux pin 0 as seen on uio[3]
            uio_in[6] = stim[n][9];                 // aux pin 1 on uio[6]
            uio_in[7] = stim[n][10];                // aux pin 2 on uio[7]
            @(posedge clk); #1;
            $fwrite(fd, "%02x %0d %0d\n", uo_out, uio_out[5], {uio_oe[7], uio_oe[6], uio_oe[3]});
        end
        $fclose(fd);
        $finish;
    end
endmodule
