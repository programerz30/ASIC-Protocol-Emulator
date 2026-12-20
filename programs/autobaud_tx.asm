; Autobaud UART transmitter: the chip MEASURES the bit time, then speaks at it.
;
; A peer holds input pin 0 low for exactly one bit time (a calibration pulse).
; The edge timer measures that pulse (D = cycles between the falling and rising
; edge), and the program then sends 'A' on output pin 0 using that bit time.
; No bit time is written into this program: it works for any rate up to 255 cycles.

.equ PIN  0

        setp PIN         ; TX idles high
        waite PIN, fall  ; capture #1: starts the measurement interval
        waite PIN, rise  ; capture #2: D = width of the low pulse = one bit time
        getd r2, lo      ; r2 = D (bit time in cycles)
        mov  r3, r2
        addi r3, -1      ; r3 = D-1   (start/stop bit wait)
        addi r2, -3      ; r2 = D-3   (data loop wait)
        ldi  r0, 0x41    ; byte to send: 'A'
        ldi  r1, 8

        clrp PIN         ; START bit
        waitr r3         ; 1 + (D-1) = D cycles

bitloop:
        put  PIN, r0     ; 1 cycle
        shr  r0          ; 1 cycle
        waitr r2         ; D-3 cycles
        djnz r1, bitloop ; 1 cycle      -> D cycles per data bit

        setp PIN         ; STOP bit
        waitr r3
        halt
