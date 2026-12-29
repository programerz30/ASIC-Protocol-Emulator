; SPI SLAVE, mode 0 (CPOL=0, CPHA=0), MSB first, 8 bits: the chip acts as the DEVICE.
;
;   inputs:  ui[0] = SCK    ui[1] = MOSI    ui[2] = CS_N        output: uo[0] = MISO
;
; Waits for the master to select it, then exchanges one byte: it returns 0xA5 on MISO and
; shows the byte it received on the output pins when the transaction is over.
; It follows the master's clock with the edge timer (WAITE), so it works at any SPI clock
; speed that gives it a few cycles between edges (here tested at one clock edge per 6 cycles).

.equ SCK   0
.equ MOSI  1
.equ CS    2
.equ MISO  0

        ldi  r0, 0xA5    ; the byte to send back
        ldi  r1, 8       ; bit counter
        ldi  r2, 0       ; received byte
        waite CS, fall   ; the master selects us
        puth MISO, r0    ; the first bit must be on MISO before the first clock edge
        shl  r0

bitloop:
        waite SCK, rise  ; clock rises: the master has put a bit on MOSI
        samp MOSI
        shlf r2          ; shift it into the bottom of r2 (MSB first)
        waite SCK, fall  ; clock falls: put the next bit on MISO
        puth MISO, r0
        shl  r0
        djnz r1, bitloop

        out  r2          ; show the received byte
        halt
