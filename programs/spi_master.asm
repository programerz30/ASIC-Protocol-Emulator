; SPI master, mode 0 (CPOL=0, CPHA=0), MSB first, 8 bits, full duplex.
;
;   uo[0] = SCK    uo[1] = MOSI    uo[2] = CS_N          ui[0] = MISO
;
; Sends one byte and receives one byte at the same time, then shows the
; received byte on the output pins. Every half clock period is exactly HALF
; cycles, so SCK is a clean clk/(2*HALF) square wave.
;
; Each half period must add up to HALF cycles:
;   low  phase : clrp(1) djnz(1) puth(1) shl(1) wait(HALF-4)      = HALF
;   high phase : setp(1) samp(1) shlf(1) wait(HALF-3)             = HALF

;@ deterministic
;@ loop bitloop 12
;@ pin 0 gap-multiple 6 from bitloop until done

.equ SCK   0
.equ MOSI  1
.equ CS    2
.equ MISO  0
.equ HALF  6             ; cycles per half period (SCK = clk/12); must be >= 5

        wait 3           ; let the input synchronizer flush after reset
        ldi  r0, 0x9F    ; byte to send
        ldi  r1, 8       ; bit counter
        ldi  r2, 0       ; received byte
        outi 0b00000100  ; idle: CS_N high, SCK low, MOSI low
        wait HALF
        clrp CS          ; select the slave
        wait HALF

bitloop:
        puth MOSI, r0    ; put bit 7 of r0 on MOSI
        shl  r0          ; bring the next bit up to bit 7
        wait HALF-4      ; data setup time before the clock rises
        setp SCK         ; rising edge: the slave samples MOSI
        samp MISO        ; F = the slave's bit
        shlf r2          ; shift it into the bottom of r2
        wait HALF-3
        clrp SCK         ; falling edge: the slave shifts out its next bit
        djnz r1, bitloop

        wait HALF
        setp CS          ; deselect
done:
        out  r2          ; show the received byte
        halt
