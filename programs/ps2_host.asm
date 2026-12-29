; PS/2 HOST: receives keyboard frames.   inputs: ui[0] = CLK, ui[1] = DATA
;
; A PS/2 device drives both lines and sends 11-bit frames at 10 to 17 kHz: a start bit (0), 8 data bits LSB first,
; an ODD parity bit, and a stop bit (1). The data is valid on each FALLING edge of the clock, so the host does
; not need to know the speed at all: it waits for each falling edge with the edge timer and samples DATA.
;
; Every good byte is shown on the output pins. On a framing or parity error the output pins show 0xFF and the
; program stops, so avoid 0xFF as a scan code in tests.

.equ CLK   0
.equ DATA  1

again:
        waite CLK, fall      ; start bit: DATA must be 0
        samp  DATA
        brf   bad
        ldi   r0, 0
        ldi   r1, 8
bits:   waite CLK, fall      ; eight data bits, LSB first
        samp  DATA
        shrf  r0             ; shift the bit in at the top: after 8 bits the first one is bit 0
        djnz  r1, bits

        waite CLK, fall      ; parity bit
        samp  DATA
        ldi   r2, 0
        shlf  r2             ; r2 = the received parity bit

        mov   r3, r0         ; fold the data byte down to its parity in bit 0 of r3
        mov   r1, r3
        shr   r1
        shr   r1
        shr   r1
        shr   r1
        xor   r3, r1
        mov   r1, r3
        shr   r1
        shr   r1
        xor   r3, r1
        mov   r1, r3
        shr   r1
        xor   r3, r1
        xor   r3, r2         ; odd parity: data parity xor received parity must be 1
        ldi   r1, 1
        and   r3, r1
        brz   r3, bad

        waite CLK, fall      ; stop bit must be 1
        samp  DATA
        brnf  bad
        out   r0             ; a good byte
        jmp   again

bad:    outi  0xFF
        halt
