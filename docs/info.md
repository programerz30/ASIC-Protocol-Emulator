<!---
This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections. You can also include images in this folder and reference them in the markdown.
--->

## How it works

**pemu** is a protocol emulator: a small programmable processor whose instructions are all about reading
pins, driving pins and timing things to the clock cycle. The protocol (UART, SPI, I2C, ...) lives in the
program you load, not in the silicon.

**Cycle-exact timing.** Every instruction takes exactly one clock cycle, except `WAIT k` / `WAITR r`,
which take exactly *k* cycles. There are no pipelines, caches or interrupts, so the time between two pin
changes is just the number of instructions between them plus the `WAIT` counts.

**Architecture.** 16-bit instructions, four 8-bit registers (R0-R3), a 1-bit flag, 128 words of program
memory, an 8-bit output register driving `uo_out`, and the 8 inputs `ui_in` read through a 2-flop
synchronizer (a value applied in cycle *c* is first visible to an instruction in cycle *c+2*).

**Edge timer (the distinctive feature).** Most pin-bashing cores can only emit on a schedule. pemu can also
measure: `WAITE n, rise|fall|any` stalls until an edge appears on input pin *n* and captures the number of
cycles since the previous capture in a 16-bit register D (saturating at 0xFFFF). `GETD` reads D a byte at a
time and `WAITR` waits for a register-defined time, so a program can measure an unknown signal and then act at
the measured rate. The example `autobaud_tx.asm` measures a calibration pulse and then transmits a UART byte
at exactly that rate, with no bit time written into the program.

**Instructions** (full table and encodings in `docs/isa.md`): `LDI ADDI MOV ADD SUB AND OR XOR NOT SHL SHR SHRF SHLF`,
`OUT OUTI SETP CLRP PUT PUTH`, `IN SAMP SAMPA`, `WAIT WAITR WAITE GETD`, `PULL FREE ODH`, `JMP BRF BRNF DJNZ`,
`CLAIM CLAIMA MPUT MGET CORE`, `BRZ BRNZ`, `CRCW CRCR CRCB`, `NOP HALT`.

**Three cores.** The chip contains three identical cores sharing the pins, a 4-byte mailbox and 384 words of program memory
(split into one 128-word bank per core). A core starts only if the loaded image reaches its bank, so a program of up
to 128 words runs on core 0 alone. After reset core 0 owns every pin; a core takes pins with `CLAIM` (output pins) and
`CLAIMA` (aux pins), and cores pass data with `MPUT` / `MGET`. Several protocols can therefore run at the same time,
for example a UART at one speed on pin 0 and another at a different speed on pin 1. `tools/pack.py` builds a loader
image from one program per core. Claims and mailbox writes take effect one cycle after the instruction.

**Branch on zero and a CRC unit.** `BRZ` / `BRNZ` branch on any register, and a programmable CRC unit (`CRCW`, `CRCB`,
`CRCR`: reflected, LSB first, 32-bit register and polynomial) covers Ethernet's CRC-32, USB's CRC-5 and CRC-16 and other CRCs.
`BRZ` / `BRNZ` reach -32 .. +31 words from the next instruction.

**Open-drain pins.** Three bidirectional pins (`uio[3]`, `uio[6]`, `uio[7]`) can be pulled low or released
by the program (`PULL`, `FREE`, `ODH`) and read back (`SAMPA`), which is what shared-wire protocols such as I2C
need. With an external pull-up, a released line floats high.

**Loading a program.** The chip forgets its program whenever it is deselected, so the host loads it over a
write-only SPI-style interface on `uio[2:0]`: hold CS_N low, clock in 16-bit words MSB first (word 0 first,
SPI mode 0, SCK at most clk/4), then raise CS_N. The core is held in reset while loading and starts at address 0
when CS_N goes high. An incomplete last word is discarded; loading again replaces the program.

### Pinout

| Pin | Direction | Function |
|---|---|---|
| `ui_in[7:0]` | in | protocol inputs |
| `uo_out[7:0]` | out | protocol outputs |
| `uio[0]` | in | loader SCK |
| `uio[1]` | in | loader MOSI |
| `uio[2]` | in | loader CS_N |
| `uio[3]` | open-drain | aux pin 0 (I2C SDA); owned by one core at a time |
| `uio[6]` | open-drain | aux pin 1 (I2C SCL) |
| `uio[7]` | open-drain | aux pin 2 |
| `uio[4]` | out | running |
| `uio[5]` | out | halted (program reached `HALT`) |

## How to test

1. Assemble a program: `python3 tools/asm.py programs/uart_tx.asm -o uart_tx.hex` (one 16-bit word per line).
2. After reset, load it: CS_N low, send each word MSB first on MOSI with SCK, CS_N high.
3. `uio[4]` goes high while it runs. `uart_tx.asm` sends the byte 0x41 on `uo_out[0]`, 16 clock cycles per bit
   (8N1, LSB first); change `BITW` in the program for another baud rate. `uio[5]` goes high at `HALT`.
4. `uart_rx.asm` receives a byte on `ui_in[0]` and shows it on `uo_out` when the frame is complete.
   `autobaud_tx.asm` holds `ui_in[0]` low for exactly one bit time, then sends 0x41 at that rate.
5. `spi_master.asm` is an SPI master (mode 0, MSB first, full duplex): SCK on `uo_out[0]`, MOSI on `uo_out[1]`,
   CS_N on `uo_out[2]`, MISO on `ui_in[0]`, SCK = clk/12. It sends 0x9F, receives a byte, and shows it on `uo_out`.
6. `i2c_master.asm` is an I2C master (write transaction) with SDA on `uio[3]` and SCL on `uio[6]`: START, address
   0x50 + write, data byte 0x3C, STOP, honouring clock stretching. `uo_out` shows 0xAA when both bytes were
   acknowledged and 0xEE on a NACK. SDA and SCL need external pull-up resistors to 3.3 V.
7. `spi_slave.asm` makes the chip an SPI slave (mode 0): SCK on `ui_in[0]`, MOSI on `ui_in[1]`, CS_N on `ui_in[2]`,
   MISO on `uo_out[0]`. It returns 0xA5 and shows the byte it received on `uo_out` when the transaction ends.
8. `ws2812.asm` drives one WS2812 LED from `uo_out[0]` at a 50 MHz clock: green 0xA5, red 0x3C, blue 0x81.
9. `multi_core0.asm` + `multi_core1.asm` run on two cores at once: core 0 sends 'A' on `uo_out[0]` at 16 cycles per bit,
   core 1 sends 'Z' on `uo_out[1]` at 24 cycles per bit, started by a mailbox message from core 0. A third core can run
   an independent program from the third 128-word bank.
   Build the image with `python3 tools/pack.py programs/multi_core0.asm programs/multi_core1.asm -o image.hex`.
10. `ps2_host.asm` is a PS/2 keyboard host: CLK on `ui_in[0]`, DATA on `ui_in[1]`. It shows each received scan code on `uo_out`
    and shows 0xFF (and stops) on a framing or parity error. It only follows the keyboard's clock, so the speed does not matter.

Verification: `tools/lockstep.py` runs programs on the Verilog and on a cycle-accurate Python model and compares
the full state every cycle (including 300 random programs); `tools/test_top.py` does the same through the real
top level with SPI loading; `tools/timing.py` proves the exact timing of the transmitter-type programs for all inputs;
`tools/run_formal.py` proves the core's timing and safety rules for all inputs (24 assertions);
`tools/mutation_check.py` injects 52 bugs to show the checkers catch them.

## External hardware

Only for I2C: pull-up resistors from SDA (`uio[3]`) and SCL (`uio[6]`) to 3.3 V. On the Tiny Tapeout demo board the RP2350 supplies the clock and can drive the loader pins and
protocol inputs. I/O is 3.3 V digital only, so real buses (I2C pull-ups, RS-232/USB levels) need a Pmod.
