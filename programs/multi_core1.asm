; MULTI-CORE demo, core 1 of 2: UART transmitter on output pin 1, 24 cycles per bit (a different baud rate).
; It takes pin 1 from core 0, then waits for core 0's go signal in mailbox slot 0 before sending 'Z' (0x5A).
; Both cores are transmitting at the same time on different pins at different speeds.

.equ TX    1
.equ BITW  24

        claim 0x02       ; take pin 1 away from core 0
        setp TX          ; line idles high
waitgo: mget r2, 0       ; read the mailbox
        brz  r2, waitgo  ; wait until core 0 has written a nonzero value
        ldi  r0, 0x5A    ; 'Z'
        ldi  r1, 8
        clrp TX          ; start bit
        wait BITW-1
bitloop:
        put  TX, r0
        shr  r0
        wait BITW-3
        djnz r1, bitloop
        setp TX          ; stop bit
        wait BITW-1
        halt
