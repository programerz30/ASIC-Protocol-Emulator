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

**Architecture.** 16-bit instructions, four 8-bit registers (R0-R3), a 1-bit flag, 64 words of program
memory, an 8-bit output register driving `uo_out`, and the 8 inputs `ui_in` read through a 2-flop
synchronizer (a value applied in cycle *c* is first visible to an instruction in cycle *c+2*).

**Edge timer (the distinctive feature).** Most pin-bashing cores can only emit on a schedule. pemu can also
measure: `WAITE n, rise|fall|any` stalls until an edge appears on input pin *n* and captures the number of
cycles since the previous capture in a 16-bit register D (saturating at 0xFFFF). `GETD` reads D a byte at a
time and `WAITR` waits for a register-defined time, so a program can measure an unknown signal and then act at
the measured rate. The example `autobaud_tx.asm` measures a calibration pulse and then transmits a UART byte
at exactly that rate, with no bit time written into the program.

**Instructions** (full table and encodings in `docs/isa.md`): `LDI ADDI MOV ADD SUB AND OR XOR NOT SHL SHR SHRF`,
`OUT OUTI SETP CLRP PUT`, `IN SAMP`, `WAIT WAITR WAITE GETD`, `JMP BRF BRNF DJNZ`, `NOP HALT`.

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
| `uio[4]` | out | running |
| `uio[5]` | out | halted (program reached `HALT`) |

## How to test

1. Assemble a program: `python3 tools/asm.py programs/uart_tx.asm -o uart_tx.hex` (one 16-bit word per line).
2. After reset, load it: CS_N low, send each word MSB first on MOSI with SCK, CS_N high.
3. `uio[4]` goes high while it runs. `uart_tx.asm` sends the byte 0x41 on `uo_out[0]`, 16 clock cycles per bit
   (8N1, LSB first); change `BITW` in the program for another baud rate. `uio[5]` goes high at `HALT`.
4. `uart_rx.asm` receives a byte on `ui_in[0]` and shows it on `uo_out` when the frame is complete.
   `autobaud_tx.asm` holds `ui_in[0]` low for exactly one bit time, then sends 0x41 at that rate.

Verification: `tools/lockstep.py` runs programs on the Verilog and on a cycle-accurate Python model and compares
the full state every cycle (including 300 random programs); `tools/test_top.py` does the same through the real
top level with SPI loading; `tools/mutation_check.py` injects 21 bugs to show the checkers catch them.

## External hardware

None required. On the Tiny Tapeout demo board the RP2350 supplies the clock and can drive the loader pins and
protocol inputs. I/O is 3.3 V digital only, so real buses (I2C pull-ups, RS-232/USB levels) need a Pmod.
