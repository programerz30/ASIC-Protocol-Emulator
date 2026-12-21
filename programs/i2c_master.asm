; I2C master, write transaction: START, address 0x50 + W, data byte 0x3C, STOP.
;
;   SDA = aux pin 0 (uio[3])     SCL = aux pin 1 (uio[6])
;
; Both lines are OPEN-DRAIN: the chip only pulls a line low (PULL) or lets go of
; it (FREE); an external pull-up brings a released line high. ODH does the same
; from bit 7 of a register: bit 0 pulls the line low, bit 1 releases it.
; The program waits while a slave stretches the clock (SAMPA SCL), and stops
; with a marker on the output pins: 0xAA = both bytes acknowledged, 0xEE = NACK.
;
; Timing here is not cycle-critical; Q is one quarter of the SCL period.

.equ SDA  0
.equ SCL  1
.equ Q    12

        wait 3           ; let the input synchronizers flush after reset
        free SDA         ; idle: both lines released (high)
        free SCL
        wait Q
        pull SDA         ; START: SDA falls while SCL is high
        wait Q
        pull SCL
        wait Q
        ldi  r3, 2       ; two bytes to send
        ldi  r0, 0xA0    ; first byte: address 0x50 plus write bit 0
        ldi  r2, 0x3C    ; second byte: the data

sendbyte:
        ldi  r1, 8
bitloop:
        odh  SDA, r0     ; SDA follows bit 7 (0 = pull low, 1 = release)
        shl  r0
        wait Q
        free SCL         ; SCL rises
hi1:    sampa SCL        ; wait until it really is high (clock stretching)
        brnf hi1
        wait Q
        pull SCL         ; SCL falls
        wait Q
        djnz r1, bitloop

        free SDA         ; ACK slot: let the slave pull SDA
        wait Q
        free SCL
hi2:    sampa SCL
        brnf hi2
        sampa SDA        ; F = SDA: 0 means ACK, 1 means NACK
        brf  nack
        wait Q
        pull SCL
        wait Q
        mov  r0, r2      ; next byte
        djnz r3, sendbyte

        pull SDA         ; STOP: SDA rises while SCL is high
        wait Q
        free SCL
hi3:    sampa SCL
        brnf hi3
        wait Q
        free SDA
        wait Q
        outi 0xAA        ; success marker
        halt

nack:
        outi 0xEE        ; failure marker
        halt
