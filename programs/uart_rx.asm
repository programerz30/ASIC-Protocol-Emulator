; UART receiver, 8N1, LSB first, input pin 0. One bit lasts BITW cycles.
; The received byte is shown on the 8 output pins when the frame is done.
;
; Sampling plan: poll the line every 2 cycles (SAMP + BRF) until the start bit
; (low) is seen. Then wait until the MIDDLE of data bit 0 and sample once per
; bit time. Polling jitter is at most 1 cycle, far less than the bit time.

.equ RX    0
.equ BITW  16
.equ HALF  8             ; BITW/2 (the assembler only does + and -)

        wait 3           ; let the 2-flop input synchronizer flush after reset

idle:
        samp RX          ; F = input pin 0
        brf  idle        ; line still high -> keep polling

        ldi  r1, 8       ; 8 data bits
        ldi  r0, 0
        wait BITW+HALF-3     ; land in the middle of data bit 0

rxloop:
        samp RX          ; 1 cycle   sample the bit
        shrf r0          ; 1 cycle   shift it in at the top (LSB first overall)
        wait BITW-3      ; BITW-3
        djnz r1, rxloop  ; 1 cycle   -> exactly BITW cycles per bit

        out  r0          ; present the byte on the output pins
        halt
