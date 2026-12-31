# pemu: a pin-and-timing protocol emulator (ISA v0.7, draft)

A tiny cycle-exact CPU whose instructions are about pins and time. The protocol
(UART, SPI, I2C...) lives in the program, not in the silicon.

## Architecture state

| Item | Size | Notes |
|---|---|---|
| R0-R3 | 4 x 8 bit | general registers |
| F | 1 bit | flag, set only by `SAMP`, used by `BRF`/`BRNF`/`SHRF` |
| PC | 7 bits per core in the full system (128-word banks); the core takes the width as a parameter | |
| OUT | 8 bit | drives `uo_out[7:0]` |
| Input | 8 bit | `ui_in[7:0]`, through a 2-flop synchronizer |
| D | 16 bit | last captured interval (edge timer), saturates at 0xFFFF |
| Program memory | 3 banks x 128 x 16 bit | one bank per core; 384 words in all |

## Timing rules (the whole point of the design)

1. Every instruction takes exactly **1 cycle**, except `WAIT k`, which takes exactly **k** cycles.
2. Taken branches cost nothing extra. No stalls, no interrupts, no pipeline hazards.
3. A pin write takes effect at the end of the cycle in which the instruction executes.
4. Inputs pass through a 2-flop synchronizer: a value applied during cycle *c* is first visible to an instruction in cycle *c+2*.

So the time between two events is the number of instructions between them plus the `WAIT` counts. No guessing.

## Encoding

`[15:12]` opcode, `[11:0]` operands. `rd` = bits 11:10, `rs` = bits 9:8, `imm8` = bits 7:0.

| Op | Mnemonic | Operands | Effect |
|---|---|---|---|
| 0 | `NOP` | | |
| 1 | `LDI rd, imm8` | | rd = imm |
| 2 | ALU ops | `rd, rs` or `rd` | func in bits 3:0, see below |
| 3 | `ADDI rd, imm8` | | rd = rd + imm (imm may be negative) |
| 4 | `OUT rs` | | all 8 output pins = rs |
| 5 | `OUTI imm8` | | all 8 output pins = imm |
| 6 | `SETP n` / `CLRP n` | n = 0..7 | pin n = 1 / 0 (bits: 10:8 = n, 7 = 0, 6 = value) |
| 6 | `PUT n, rs` | | pin n = rs[0] (bits: 10:8 = n, 7 = 1, 5:4 = rs, 3 = 0) |
| 6 | `PUTH n, rs` | | pin n = rs[7], same encoding with bit 3 = 1 (MSB-first protocols such as SPI) |
| 7 | `IN rd` | | rd = all 8 input pins |
| 8 | `SAMP n` | n = 0..7 | F = input pin n |
| 8 | `SAMPA n` | n = 0..2 | F = aux pin n, the actual level of an open-drain line (bit 7 = 1) |
| 9 | `WAIT k` | k = 1..256 | burn exactly k cycles (256 is encoded as 0) |
| A | `JMP addr` | | pc = addr |
| B | `BRF addr` | | if F = 1: pc = addr |
| C | `BRNF addr` | | if F = 0: pc = addr |
| D | `DJNZ rd, addr` | | rd = rd - 1; if rd != 0: pc = addr |
| E | `WAITE n, rise\|fall\|any` | n = 0..7 | stall until that edge is visible on input pin n; then capture D (func 0) |
| E | `GETD rd, lo\|hi` | | rd = low or high byte of D (func 1) |
| E | `WAITR rs` | | wait exactly R[rs] cycles, 0 means 256 (func 2) |
| E | `PULL n` | n = 0..2 | pull aux pin n low (func 3) |
| E | `FREE n` | n = 0..2 | release aux pin n: high-impedance, an external pull-up makes it high (func 4) |
| E | `ODH n, rs` | n = 0..2 | pull aux pin n low if rs[7] = 0, release it if rs[7] = 1 (func 5) |
| E | `CLAIM imm8` | | this core takes over the output pins set in the mask (func 6; mask in bits 11:4) |
| E | `CLAIMA imm3` | | ... and the aux pins set in the mask (func 7; mask in bits 6:4) |
| E | `MPUT slot, rs` | slot = 0..3 | mailbox slot = rs (func 8; slot bits 9:8, rs bits 5:4) |
| E | `MGET rd, slot` | slot = 0..3 | rd = mailbox slot (func 9) |
| E | `CORE rd` | | rd = this core's number 0..2 (func 10) |
| E | `BRZ rs, label` | -32 .. +31 | branch if rs = 0; the offset is relative to the next instruction (func 11; rs bits 11:10, signed offset bits 9:4) |
| E | `BRNZ rs, label` | -32 .. +31 | branch if rs != 0, same relative reach (func 12) |
| E | `CRCW part, rs` | part = clo, chi, c2, c3 (CRC register bytes 0..3), plo, phi, p2, p3 (polynomial bytes 0..3) | write one byte of the 32-bit CRC register or polynomial (func 13; part in bits 10:8) |
| E | `CRCR rd, lo\|hi\|b2\|b3` | | rd = one byte of the CRC register (func 14) |
| E | `CRCB rs` | | shift bit 0 of rs into the CRC (func 15) |
| F | `HALT` | | stop. Opcode F is the *only* encoding the hardware decodes as HALT regardless of bits 11:0, so those bits are
|   |   |   | reserved: a future revision may use F with non-zero bits 11:8 as a second extension page. Programs must not rely on them. |

ALU functions: `MOV`(0) `ADD`(1) `SUB`(2) `AND`(3) `OR`(4) `XOR`(5), all `rd, rs`;
`NOT`(6) `SHL`(7) `SHR`(8) `SHRF`(9) `SHLF`(10), all `rd` only. `SHRF rd` shifts F into the top bit and
`SHLF rd` shifts it into the bottom bit: that is how a receiver builds up a byte, `SAMP pin` then
`SHRF r0` for LSB-first (UART) or `SHLF r2` for MSB-first (SPI).

## Several cores (the PIO-style answer)

The chip has **three identical cores**. Program memory is split into three banks of 128 words (384 words total) and core *i* runs from bank
*i*. A core only exists if the loaded image reaches its bank, so a program of up to 128 words runs on core 0 alone,
exactly as before. `python3 tools/pack.py core0.asm core1.asm -o image.hex` builds an image (each program is padded
with HALT to a whole bank).

Cores share three things, with simple rules:

* **Pins.** Every core has its own output register, but pin *n* shows the register of the core that *owns* it. After
  reset core 0 owns every pin; `CLAIM mask` (output pins) and `CLAIMA mask` (aux pins) take pins over. All cores see the
  same inputs. This lets, say, a UART and an I2C slave run side by side without interfering.
* **Mailbox.** Four byte slots, written with `MPUT`, read with `MGET`, visible to every core.
* **Timing of shared writes.** Claims and mailbox writes take effect **one cycle later** than core-private state: a value
  written by `MPUT` can first be read by `MGET` two cycles after the `MPUT`. If several cores write the same thing in the
  same cycle, the lowest core number wins. `CORE rd` returns the core's own number, so one image can serve several cores.

## Branch on zero and the CRC unit (for data-dependent protocols)

The first instruction sets could only branch on a sampled input or a counter. `BRZ` / `BRNZ` branch on any register, which
makes bit stuffing, packet parsing and checksum tests possible. Their reach is a signed 6-bit offset (-32 .. +31 words
from the next instruction), so they suit loops and short skips; `JMP` and `DJNZ` still carry a full address. The **CRC unit** is a
32-bit register with a programmable 32-bit polynomial (reflected, LSB first): `CRCW` loads the start value and the polynomial a byte at a time, `CRCB r`
shifts one data bit through it (feedback = crc[0] xor bit; crc = crc >> 1, xor poly when the feedback is 1) and `CRCR`
reads the result a byte at a time. It covers Ethernet's CRC-32 (poly 0xEDB88320, start 0xFFFFFFFF, final XOR 0xFFFFFFFF), USB's CRC-5
(poly 0x14, start 0x1F) and CRC-16 (poly 0xA001, start 0xFFFF), and other CRCs up to 32 bits; leave the upper bytes zero for a
shorter CRC. The model is checked against Python's `zlib.crc32` (the CRC-32 check value of "123456789" is 0xCBF43926)
and the published CRC-16/USB check value 0xB4C8.

## Extending the architecture

Everything is built so it can be grown after the fact:

* **Width of the system** is two parameters: `NC` (cores) and `BAW` (bank size) in `src/tt_um_pemu.v`; the core takes
  `AW` and `CORE_ID`.
* **A new instruction** touches four places and their tests: the tables in `tools/isa.py`, the encoder in
  `tools/asm.py`, the semantics in `tools/model.py`, and the decode in `src/pemu_core.v`; then add the fuzzer's generator
  line in `tools/lockstep.py` and a bug-injection entry in `tools/mutation_check.py`. The Verilog is correct when the
  lockstep check agrees with the model.
* **Free encoding space:** the EXT page (opcode E) has 16 functions and all 16 are used; the reserved HALT bits (above) are
  the planned second page. Opcode 0xE with its operand bits is the natural place for a 32-bit CRC unit, a FIFO or a
  second timer.

## Open-drain pins (for I2C and other shared lines)

Shared-wire protocols such as I2C need a pin that is only ever pulled low or let go of, never driven
high. The three aux pins `uio[3]`, `uio[6]`, `uio[7]` work that way: `PULL` / `ODH` turn the pin's output
enable on (the output value is always 0, so the pin is pulled low), `FREE` turns it off (high-impedance), and an
external pull-up makes a released line high. `SAMPA n` reads the real level of the line, so a program can wait
for a slave to stop stretching the clock or read an acknowledge bit. The aux inputs go through the same 2-flop
synchronizer as the other inputs.

## Edge timer (the distinctive feature)

Most pin-bashing cores can only *emit* on a schedule. This one can also *measure*.

- `WAITE n, mode` stalls until an edge on input pin *n* is visible (after the synchronizer).
  On that cycle the timer captures **D = cycles since the previous capture** and restarts.
- Reset counts as a capture in cycle -1, so the first interval is the time since reset plus 1.
- An edge that happened *before* `WAITE` started executing is missed. Only edges seen while waiting count.
- D saturates at 0xFFFF; `GETD` reads it a byte at a time; `WAITR` lets a program wait for a *measured* time.

Together these let a program calibrate itself: `programs/autobaud_tx.asm` measures a peer's
pulse and then transmits at exactly that rate, with no bit time written into the program.
The same binary runs at 24 and at 50 cycles per bit (see `test_autobaud_tx`).

Timing note: `WAITE` is the one instruction whose duration depends on the outside world.
Everything else stays cycle-exact.

## Chip pins and loading a program (tt_um_programerz30_pemu)

| Pin | Direction | Meaning |
|---|---|---|
| `ui_in[7:0]` | in | protocol inputs (through the 2-flop synchronizer) |
| `uo_out[7:0]` | out | protocol outputs, driven by the program |
| `uio[0]` | in | SCK of the program loader |
| `uio[1]` | in | MOSI of the program loader |
| `uio[2]` | in | CS_N of the program loader |
| `uio[3]` | open-drain | aux pin 0 (I2C SDA) |
| `uio[6]` | open-drain | aux pin 1 (I2C SCL) |
| `uio[7]` | open-drain | aux pin 2 |
| `uio[4]` | out | running |
| `uio[5]` | out | halted |

Loading: hold CS_N low, clock in 16-bit words MSB first (SPI mode 0, word 0 first), raise CS_N.
SCK must be at most clk/4. The core is held in reset while CS_N is low and starts at address 0
when it goes high. Loading again replaces the program. An incomplete last word is discarded.
Program memory is 128 words per core (384 in all). The loader ignores words beyond this physical memory depth. The chip forgets its program whenever the design is deselected, so
the host reloads it each time.

## Repository layout

- `src/` : the chip. `pemu_core.v` (CPU), `prog_mem.v`, `spi_loader.v`, `tt_um_pemu.v` (Tiny Tapeout top level)
- `tools/isa.py` : instruction encodings, shared by the assembler and the model
- `tools/asm.py` : assembler (`python3 tools/asm.py programs/uart_tx.asm -o uart_tx.hex`)
- `tools/model.py` : cycle-accurate golden model; the Verilog must match it cycle for cycle
- `programs/` : demo programs (`uart_tx.asm`, `uart_rx.asm`, `autobaud_tx.asm`, `spi_master.asm`, `spi_slave.asm`, `i2c_master.asm`, `ws2812.asm`, `ps2_host.asm`, `multi_core0.asm` + `multi_core1.asm`)
- `tb/` : Verilog harnesses (`tb_lockstep.v` for the core, `tb_top.v` for the real top level with SPI loading)
- `tools/test_pemu.py` : model + assembler tests
- `tools/lockstep.py` : runs programs on Verilog AND model, compares full state every cycle
- `tools/test_top.py` : system-level check of the top level, programs loaded over SPI
- `formal/prove_core.ys`, `tools/run_formal.py` : unbounded formal proofs of the core's timing and safety rules (`--selftest` checks they reject injected bugs)
- `tools/pack.py` : packs one program per core into a single loader image
- `tools/timing.py` : static cycle-budget checker; programs carry `;@` timing claims that it proves for all inputs
- `tools/mutation_check.py` : injects 52 bugs (36 core, 16 system level) to prove the checkers catch them

Run everything from the repository root: `python3 tools/test_pemu.py`, `python3 tools/lockstep.py`,
`python3 tools/test_top.py`, `python3 tools/mutation_check.py` (needs `iverilog`).

## Open decisions

- The input synchronizer flops reset to 0, so an idle-high line looks low for the first 2 cycles
  after reset. Programs start with `wait 3` to flush it. Alternative: reset them to 1.
- Program memory depth and how the program is loaded (SPI at startup vs. external memory).
- Whether 8-bit addresses and 256-cycle `WAIT` are enough; long delays are built with `DJNZ` loops.
- Reset behavior and what the output pins do before a program is loaded.
- Extra instructions (a second flag, a zero test), only if the demo programs turn out to need them.
