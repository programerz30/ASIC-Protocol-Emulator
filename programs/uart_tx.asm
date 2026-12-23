; UART transmitter, 8N1, LSB first, on output pin 0.
; One bit lasts exactly BITW clock cycles.
;
; Timing budget: between two pin-changing instructions there must be exactly
; BITW cycles, counting the pin instruction itself and every cycle of WAIT.

;@ deterministic
;@ loop bitloop 16
;@ pin 0 gap-multiple 16 from startbit

.equ TX    0
.equ BITW  16            ; cycles per bit (small here so simulation is quick)

        setp TX          ; line idles high
        ldi  r0, 0x41    ; byte to send: 'A'
        ldi  r1, 8       ; 8 data bits
startbit:
        clrp TX          ; START bit begins on this cycle
        wait BITW-1      ; 1 (clrp) + BITW-1 = BITW cycles

bitloop:
        put  TX, r0      ; drive pin with r0[0]        (1 cycle)
        shr  r0          ; next bit into position      (1 cycle)
        wait BITW-3      ;                             (BITW-3 cycles)
        djnz r1, bitloop ; loop, taken branch is free  (1 cycle)
                         ; total = 1+1+(BITW-3)+1 = BITW

        setp TX          ; STOP bit
        wait BITW-1
        halt
