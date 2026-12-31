// SPI-style program loader (mode 0, MSB first, write-only).
//
//   * While cs_n is LOW a frame is in progress: every 16 bits received on mosi
//     (sampled on rising sck) become one program word, written to consecutive
//     addresses starting at 0.
//   * When cs_n goes HIGH the frame ends. A frame with at least one complete
//     word sets `loaded` and `nwords` reports how many words it carried (this decides
//     how many cores start). Partial words are discarded.
//   * sck, mosi and cs_n are asynchronous: they go through 2-flop synchronizers,
//     so sck must be at most clk/4.
module spi_loader #(
    parameter AW = 8,
    parameter MAX_WORDS = (1 << AW)
) (
    input  wire          clk,
    input  wire          rst,        // synchronous, active high
    input  wire          sck,
    input  wire          mosi,
    input  wire          cs_n,
    output reg           we,         // one-cycle write strobe
    output reg  [AW-1:0] waddr,
    output reg  [15:0]   wdata,
    output wire          active,     // a frame is in progress
    output reg  [AW:0]   nwords,     // words in the last complete frame
    output reg           loaded      // at least one complete frame has been received
);
    reg sck_q1, sck_q2, sck_prev, mosi_q1, mosi_q2, cs_q1, cs_q2;
    reg [14:0] shift;                    // the 15 bits received so far in this word
    reg [3:0]  bitcnt;
    reg        any;                  // a word was written in the current frame
    reg [AW:0] wcount;               // words written so far in the current frame

    assign active = ~cs_q2;
    wire sck_rise = sck_q2 & ~sck_prev;

    always @(posedge clk) begin
        if (rst) begin
            sck_q1 <= 1'b0; sck_q2 <= 1'b0; sck_prev <= 1'b0;
            mosi_q1 <= 1'b0; mosi_q2 <= 1'b0;
            cs_q1 <= 1'b1; cs_q2 <= 1'b1;
            shift <= 15'd0; bitcnt <= 4'd0; any <= 1'b0;
            we <= 1'b0; waddr <= {AW{1'b0}}; wdata <= 16'd0; loaded <= 1'b0;
            wcount <= {(AW+1){1'b0}}; nwords <= {(AW+1){1'b0}};
        end else begin
            sck_q1 <= sck;   sck_q2 <= sck_q1;   sck_prev <= sck_q2;
            mosi_q1 <= mosi; mosi_q2 <= mosi_q1;
            cs_q1 <= cs_n;   cs_q2 <= cs_q1;

            we <= 1'b0;
            if (we) begin
                waddr <= waddr + 1'b1;
                any   <= 1'b1;
                if (wcount < MAX_WORDS) wcount <= wcount + 1'b1;
            end

            if (!active) begin                   // between frames
                bitcnt <= 4'd0;
                waddr  <= {AW{1'b0}};
                any    <= 1'b0;
                wcount <= {(AW+1){1'b0}};
                if (any || we) begin
                    loaded <= 1'b1;
                    nwords <= wcount + {{AW{1'b0}}, we};
                end
            end else if (sck_rise) begin
                shift <= {shift[13:0], mosi_q2};
                if (bitcnt == 4'd15) begin
                    if (wcount < MAX_WORDS) begin
                        we     <= 1'b1;
                        wdata  <= {shift, mosi_q2};
                    end
                    bitcnt <= 4'd0;
                end else begin
                    bitcnt <= bitcnt + 4'd1;
                end
            end
        end
    end
endmodule
