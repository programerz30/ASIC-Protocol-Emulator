; MULTI-CORE demo, core 0 of 2: UART transmitter on output pin 0, 16 cycles per bit.
; Run together with multi_core1.asm (pack them: python3 tools/pack.py multi_core0.asm multi_core1.asm).
;
; Core 0 owns every pin after reset; CLAIM states which pin it keeps. It then sets mailbox slot 0
; to 1, which is core 1's "go" signal, and sends 'A' (0x41).

;@ deterministic
;@ loop bitloop 16
;@ pin 0 gap-multiple 16 from startbit

.equ TX    0
.equ BITW  16

        claim 0x01       ; keep pin 0
        ldi  r2, 1
        mput 0, r2       ; mailbox slot 0 = 1: core 1 may start
        setp TX          ; line idles high
        ldi  r0, 0x41    ; 'A'
        ldi  r1, 8
startbit:
        clrp TX
        wait BITW-1
bitloop:
        put  TX, r0
        shr  r0
        wait BITW-3
        djnz r1, bitloop
        setp TX          ; stop bit
        wait BITW-1
        halt
