# pemu: a cycle-exact protocol emulator

Entry for the Jane Street × Tiny Tapeout **Protocol Emulator ASIC** competition
(IHP SG13CMOS5L, 8x4 tiles, top module `tt_um_programerz30_pemu`).

pemu is a small programmable processor whose instructions are all about **reading pins, driving pins and
timing things to the clock cycle**. The chip contains no protocol: UART, SPI, I2C and the rest are *programs* loaded
into it after manufacture. The silicon has **four cores** that share the pins and a mailbox (so several protocols can
run at once), an **edge timer** (a program can *measure* an unknown signal and then act at the measured rate), a
programmable **CRC unit**, **branch on zero**, and **open-drain pins** for shared-wire buses like I2C.

* Architecture and instruction set: [`docs/isa.md`](docs/isa.md)
* How the design answers the brief, and what is and is not done: [`docs/roadmap.md`](docs/roadmap.md)
* Pin-out, how to load and run programs: [`docs/info.md`](docs/info.md)

> **Please read the "How this was made" section.** Most of the code in this repository was written with an AI
> assistant, and this document says exactly where.

## What it can do

| Capability | How |
|---|---|
| Exact timing | Every instruction takes exactly 1 clock cycle, except `WAIT k` / `WAITR r` (exactly *k* cycles). No pipeline, cache or interrupts, so the time between two pin events is just the instruction count plus the waits. |
| Drive and read pins | 8 inputs (through a 2-flop synchronizer), 8 outputs, single-bit `SETP`/`CLRP`/`PUT`/`PUTH`, whole-bus `OUT`/`OUTI`, flag sampling with `SAMP`. |
| Measure | `WAITE pin, rise\|fall\|any` waits for an edge and captures the cycles since the previous edge in a 16-bit register (saturating). `WAITR` can then wait for that *measured* time. |
| Shared-wire buses | Three open-drain pins (`PULL`, `FREE`, `ODH`, read back with `SAMPA`): the chip only pulls a line low or releases it. |
| Run protocols side by side | Four cores, one 128-word program bank each. Pins have an owner (`CLAIM`), cores talk through a 4-byte mailbox (`MPUT`/`MGET`). |
| Data-dependent protocols | `BRZ`/`BRNZ` branch on any register; a programmable 32-bit CRC unit (`CRCW`/`CRCB`/`CRCR`) handles Ethernet CRC-32, USB CRC-5 and CRC-16. |
| Reprogrammable | The program is loaded over a 3-pin SPI-style interface after reset; loading again replaces it. |

### Example programs (all in [`programs/`](programs))

| Program | What it shows |
|---|---|
| `uart_tx.asm` | 8N1 transmitter, exactly 16 cycles per bit (12 instructions) |
| `uart_rx.asm` | 8N1 receiver sampling in the middle of each bit |
| `autobaud_tx.asm` | **Measures** a calibration pulse with the edge timer, then transmits at the measured rate. The same binary runs at 24 and at 50 cycles per bit; no bit time is written in the program. |
| `spi_master.asm` | SPI master, mode 0, MSB first, full duplex |
| `i2c_master.asm` | I2C master write transaction on open-drain SDA/SCL: START, address, data, STOP, with clock stretching and NACK detection |
| `spi_slave.asm` | SPI **slave** (mode 0): the chip acts as the *device*, following the master's clock with the edge timer |
| `ps2_host.asm` | PS/2 **host**: receives keyboard frames (start, 8 data bits, odd parity, stop) by following the keyboard's clock with the edge timer, rejects bad parity |
| `ws2812.asm` | WS2812 ("NeoPixel") LED driver: one LED, 0.4 / 0.8 us pulses on a 1.24 us slot at 50 MHz, then the 50 us latch |
| `multi_core0.asm`, `multi_core1.asm` | **Two cores at once**: a UART at 16 cycles/bit on pin 0 and another at 24 cycles/bit on pin 1, started by a mailbox message |

## Verification

The central idea: a **golden model** (`tools/model.py`, a cycle-accurate Python model of the ISA) and the
Verilog must agree on the *complete architectural state after every clock cycle*.

1. **Lockstep check** (`tools/lockstep.py`): runs the same program and input stimulus on the Verilog core (Icarus
   Verilog) and on the model and compares pc, all registers, flag, output pins, edge-timer value, halted flag,
   open-drain output enables and the strobes to the shared resources, every cycle. Directed runs cover every example
   program (SPI and I2C with behavioural peripherals, in a closed loop) and the CRC unit with three polynomials; on
   top of that, 300 random constrained programs of 400 cycles each that use every instruction.
2. **System-level check** (`tools/test_top.py`): the same comparison through the real four-core top level, with the
   program loaded over the SPI loader pins: reloading a running chip, a frame ending in a stray partial word, two
   cores claiming the same pin and writing the same mailbox slot in the same cycle, all four cores using their own
   core number and mailbox slot, an image of exactly one bank, and 40 random images in which 2 to 4 cores run random
   programs that interact through pin ownership and the mailbox.
3. **cocotb tests** (`test/`, run by the Tiny Tapeout CI): ten tests on the real pins: UART TX/RX, autobaud,
   SPI master and slave, I2C (with external pull-ups and a slave modelled around `uio_oe`), WS2812, PS/2, two cores at
   once and reload. The CI also runs them on the **gate-level netlist** after layout (`gl_test`).
4. **Bug injection** (`tools/mutation_check.py`): to check that the checks themselves work, 52 plausible bugs are
   inserted into the RTL one at a time, in a temporary copy (off-by-one waits, swapped edge polarity, missing
   saturation, wrong open-drain polarity, a CRC that ignores the data bit, a mailbox that ignores the slot, the wrong
   core winning a tie, the loader sampling the wrong clock edge, and so on). **All 52 are caught.**

Bug injection kept finding holes in our own tests, which is what it is for. The first run missed 2 of 15 bugs
(a shift that ignored the flag, and a timer that did not saturate) because the random programs rarely exercised
them; a later round missed a loader bug (a partial word at the end of a frame was not discarded); and the first
round on the multi-core hardware missed 8 of 46 at the time (the CRC unit, mailbox slots, core numbers, tie-breaking between
cores, and an image of exactly one bank). Each was fixed with a directed test, then re-checked.

5. **Static timing checker** (`tools/timing.py`): because every instruction has a known length, the exact timing of
   a program that makes no input-dependent decisions can be proved for *all* possible inputs. Programs carry their
   own timing claims as comments (`;@ loop bitloop 16`, `;@ pin 0 high-width 20 40`, `;@ deterministic`) and the
   tool checks them. It follows which values depend on inputs and stops, with the exact address and reason, at the
   first decision that does (a branch on a sampled flag, a wait for an edge): after that the program is
   event-driven and its timing is relative to the outside world. It proves the UART transmitter, SPI master and
   WS2812 driver, and a deliberately broken variant fails.

6. **Formal proofs** (`formal/prove_core.ys`, `tools/run_formal.py`): 24 assertions about one core are proved for
   *every* instruction sequence and *every* input value, forever (temporal induction on Yosys's SAT engine, not a
   bounded search). They say: reset leaves all state in its reset value and releases the open-drain pins; HALT is final;
   a stall counts down by exactly one per cycle; every instruction except `WAIT`/`WAITR` takes exactly one cycle;
   `WAIT k` takes exactly k cycles; ordinary instructions advance the pc by exactly one; output pins and open-drain
   enables change only through the instructions that write them; shared-resource strobes appear only the cycle after
   `CLAIM`/`CLAIMA`/`MPUT`. To check the proofs are not empty, `run_formal.py --selftest` inserts 10 timing and safety
   bugs and each one makes the proof fail.

   What the proofs do **not** cover: the instruction *results* (that `ADD` adds, that `CRCB` computes the right CRC;
   those are checked by the lockstep comparison with the model, not proved), the multi-core top level (ownership,
   mailbox) and the SPI loader. Formal equivalence of the Verilog to the Python model is not done.

## Layout results (Tiny Tapeout CI, IHP SG13CMOS5L, 8x4 tiles)

**Single-core revision** (before the multi-core hardware; this is the only revision that has been through the flow):

| Item | Result |
|---|---|
| Hardening (`gds`) | passes |
| Precheck | passes, all 10 checks |
| Gate-level test (`gl_test`) | passes (the cocotb tests on the post-layout netlist) |
| Utilisation | about 10.5% of the 8x4 area |
| Cells | about 6,100 (excluding fill and tap cells), of which about 1,200 flip-flops |

**Four-core revision with 64-word banks** (the previous revision, run through the flow):

| Item | Result |
|---|---|
| Hardening (`gds`) | passes |
| Precheck | passes, all 10 checks |
| Gate-level test (`gl_test`) | passes: all 10 cocotb tests on the post-layout netlist |
| Linter | clean (the earlier 106 warnings came from a `timescale` directive in our sources and are gone) |
| Utilisation | 43.3% of the 8x4 area |
| Cells | 26,156 (excluding fill and tap cells), of which 4,927 flip-flops |
| Wire length | about 1.46 m |

Timing from that run (clock period 20 ns): **worst setup slack +6.44 ns** at the slowest corner (1.08 V, 125 C) and
+9.47 / +10.25 ns at the typical and fast corners, **worst hold slack +0.088 ns** at the fast corner, with zero setup and
hold violations. The setup slack suggests the logic could run noticeably faster than 50 MHz, but that has not been tried:
the flow optimises to the clock it is given, so only a run at a higher clock would show the real limit.

About 4,100 of the flip-flops are the 4 x 64-word program memory; the four cores themselves are small. Before the
run, a synthesis estimate with generic cells gave about 14,400 cells and 4,900 flip-flops, which we scaled to expect
roughly 40 to 45% utilisation; the flow's 43.3% and 26,156 cells agree with that. The flow also inserts about 5,000
delay cells (about one per flip-flop, the same ratio as in the single-core run), most likely to fix hold timing; we
have not examined this.

**Current source: 128-word banks, 32-bit CRC unit, PC-relative branch-on-zero.** This revision has **not** been through the
flow yet; the results above are for the previous one. Its synthesis estimate with generic cells is about 23,600 cells and
9,200 flip-flops (against 14,400 and 4,900 for the revision above); scaling by the ratio the flow showed last time
(26,156 real cells for 14,400 estimated) predicts roughly 43,000 cells and about 70% utilisation. That is a prediction, not a
result; this section is updated with the flow's numbers once it has run.

The brief says winners take a full 8x4 slot and favours designs that make the most of it. The single-core design used
about a tenth and the four-core design with 64-word banks about 43%. Bigger banks are the way the rest of the area is used:
program memory is what limits which protocols fit (the I2C master already takes 46 words), so more of it is what makes
the larger programs from the brief possible, rather than adding circuits for any one protocol.

## Limitations

* No silicon testing: everything so far is simulation, gate-level simulation and the Tiny Tapeout layout checks.
* 128 words of program memory per core (512 in all), 8-bit data, 4 registers per core. No FIFOs: data buffering is in registers.
* The edge timer watches the 8 dedicated inputs, not the open-drain pins. Cores see the same inputs and share pins by ownership, so two cores cannot drive one pin at once.
* The low-speed USB, 10 Mbit Ethernet, CAN, SWD and JTAG protocols from the brief are not implemented; see `docs/roadmap.md` for what exists and what is missing.
* I2C is a single-master write demo (no multi-master arbitration, no read transaction yet); SPI is mode 0 only.
* The program is lost whenever the design is deselected and must be reloaded.

## Using it

```bash
python3 tools/asm.py programs/uart_tx.asm -o uart_tx.hex     # assemble (one 16-bit word per line)
python3 tools/test_pemu.py        # model and assembler tests
python3 tools/lockstep.py         # Verilog vs golden model, every cycle
python3 tools/test_top.py         # real top level, program loaded over SPI
python3 tools/mutation_check.py   # prove the checks catch bugs (needs iverilog)
python3 tools/run_formal.py --selftest   # formal proofs of the core, and that they reject injected bugs (needs yosys)
cd test && make                   # the cocotb tests used by CI
```

## Repository layout

```
src/        the chip: pemu_core.v (one core), prog_mem.v (banked memory), spi_loader.v, tt_um_pemu.v (top: four cores, pin ownership, mailbox)
formal/     prove_core.ys: unbounded proofs of the core's timing and safety properties
tools/      isa.py (encodings), asm.py (assembler), pack.py (multi-core images), model.py (golden model), timing.py (static timing checker), slaves.py (peripheral models), tests
programs/   example programs
tb/         Verilog harnesses used by the Python checks
test/       cocotb tests and Makefile for the Tiny Tapeout CI
docs/       info.md (datasheet), isa.md (instruction set)
```

## How this was made

**[AUTHOR: please review and edit this section so it is accurate and in your own words.]**

This project was developed with a substantial amount of help from an AI assistant (Claude, from Anthropic),
working through chat. Roughly:

* **The AI wrote** most of the code and text in this repository: the Verilog, the assembler, the golden
  model, the peripheral models, the tests and the bug-injection script, the example programs and the first drafts
  of the documentation. It also ran the simulations, linting and synthesis estimates while developing, and fixed the
  failures they showed.
* **The author** [describe your part, for example: decided to enter solo, chose the direction (programmable
  pin-timing CPU with an edge timer), asked for SPI and I2C to be added, created the repository, ran the Tiny Tapeout
  build, reported what the CI showed, and reviewed the result].
* The design was checked by the methods in the Verification section, not by trusting either party; the cocotb
  tests and the layout checks were run by the Tiny Tapeout CI, outside the AI's environment.

The ideas behind the design (a programmable pin-and-timing core in the family of the RP2040 PIO and TI PRU units)
are not new. Other entrants have published related designs, and this one makes no claim to be the only possible
approach.

## License

Apache-2.0, see `LICENSE`.
