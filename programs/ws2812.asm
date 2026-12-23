; WS2812 ("NeoPixel") LED driver on output pin 0, for a 50 MHz clock (1 cycle = 20 ns).
;
; The LED wants one 1.25 us slot per bit on a single wire, high for a short time for 0 and
; a long time for 1, most significant bit first, colour order green, red, blue:
;
;     bit 0:  high 20 cycles (0.40 us), low 42       bit 1:  high 40 cycles (0.80 us), low 22
;     every bit slot is exactly 62 cycles (1.24 us); after the last bit the line stays low
;     for more than 50 us (2500 cycles) so the LED latches its colour.
;
; Trick: the pin is raised at the start of every slot, then at +20 cycles it is set to the DATA BIT
; (a 1 stays high, a 0 falls), and at +40 it is cleared. The timing is identical for every bit,
; so no branch depends on the data, and the timing checker can prove all of it.
;
; Between bytes the two extra instructions (mov, ldi) make that one slot 64 cycles (1.28 us) instead
; of 62. The WS2812 allows far more than that on the slot length; what matters is the high time.

;@ deterministic
;@ loop gbit 62
;@ loop rbit 62
;@ loop bbit 62
;@ pin 0 high-width 20 40

.equ LED 0

        ldi  r0, 0xA5    ; green
        ldi  r2, 0x3C    ; red
        ldi  r3, 0x81    ; blue

        ldi  r1, 8
gbit:   setp LED         ; t+0   rising edge
        wait 19          ;       setp(1) + wait(19) = 20 cycles
        puth LED, r0     ; t+20  stays high for a 1, falls for a 0
        shl  r0
        wait 18          ;       puth(1) + shl(1) + wait(18) = 20 cycles
        clrp LED         ; t+40  a 1 bit ends here (a 0 bit is already low)
        wait 20          ;       clrp(1) + wait(20) + djnz(1) = 22 cycles -> next slot at t+62
        djnz r1, gbit

        mov  r0, r2      ; red
        ldi  r1, 8
rbit:   setp LED
        wait 19
        puth LED, r0
        shl  r0
        wait 18
        clrp LED
        wait 20
        djnz r1, rbit

        mov  r0, r3      ; blue
        ldi  r1, 8
bbit:   setp LED
        wait 19
        puth LED, r0
        shl  r0
        wait 18
        clrp LED
        wait 20
        djnz r1, bbit

        ldi  r1, 12      ; latch: line low for 12 * 251 = 3012 cycles (> 2500 = 50 us)
latch:  wait 250
        djnz r1, latch
        halt
