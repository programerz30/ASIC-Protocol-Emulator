# pemu: a cycle-exact protocol emulator

Entry for the Jane Street × Tiny Tapeout **Protocol Emulator ASIC** competition
(IHP SG13CMOS5L, 8x4 tiles, top module `tt_um_programerz30_pemu`).

pemu is a small programmable processor whose instructions are all about **reading pins, driving pins and
timing things to the clock cycle**. The chip contains no protocol: UART, SPI and I2C are *programs* loaded into
it after manufacture. The same silicon also has an **edge timer**, so a program can *measure* an unknown signal
and then act at the measured rate, and **open-drain pins**, so it can take part in shared-wire buses like I2C.

* Architecture and instruction set: [`docs/isa.md`](docs/isa.md)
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
| Reprogrammable | The program is loaded over a 3-pin SPI-style interface after reset; loading again replaces it. |

### Example programs (all in [`programs/`](programs))

| Program | What it shows |
|---|---|
| `uart_tx.asm` | 8N1 transmitter, exactly 16 cycles per bit (12 instructions) |
| `uart_rx.asm` | 8N1 receiver sampling in the middle of each bit |
| `autobaud_tx.asm` | **Measures** a calibration pulse with the edge timer, then transmits at the measured rate. The same binary runs at 24 and at 50 cycles per bit; no bit time is written in the program. |
| `spi_master.asm` | SPI master, mode 0, MSB first, full duplex |
| `i2c_master.asm` | I2C master write transaction on open-drain SDA/SCL: START, address, data, STOP, with clock stretching and NACK detection |

## Verification

The central idea: a **golden model** (`tools/model.py`, a cycle-accurate Python model of the ISA) and the
Verilog must agree on the *complete architectural state after every clock cycle*.

1. **Lockstep check** (`tools/lockstep.py`): runs the same program and input stimulus on the Verilog (Icarus
   Verilog) and on the model and compares pc, all registers, flag, output pins, edge-timer value, halted flag and
   open-drain output enables every cycle. Directed runs cover every example program (SPI and I2C with behavioural
   peripherals, in a closed loop); on top of that, 300 random constrained programs of 400 cycles each.
2. **System-level check** (`tools/test_top.py`): the same comparison through the real top level, with the program
   loaded over the SPI loader pins, including reloading a running chip and a frame ending in a stray partial word.
3. **cocotb tests** (`test/`, run by the Tiny Tapeout CI): six tests on the real pins: UART TX/RX, autobaud, SPI,
   I2C (with external pull-ups and a slave modelled around `uio_oe`), and reload. The CI also runs them on the
   **gate-level netlist** after layout (`gl_test`), and they pass.
4. **Bug injection** (`tools/mutation_check.py`): to check that the checks themselves work, 30 plausible bugs
   are inserted into the RTL one at a time (off-by-one waits, swapped edge polarity, missing saturation, wrong
   open-drain polarity, loader sampling the wrong clock edge, and so on). **All 30 are caught.**

This was useful in practice. The first run of the bug-injection check missed 2 of 15 bugs (a shift that ignored the
flag, and a timer that did not saturate) because the random programs rarely exercised them; adding a UART receiver
and a 70,000-cycle saturation test closed both gaps. A later round missed a loader bug (a partial word at the end of
a frame was not discarded) until a test ended a frame with stray clock bits.

Not done: formal proofs (for example equivalence of the RTL and the model with SymbiYosys) and a static
cycle-budget checker in the assembler. Both are natural next steps.

## Layout results (Tiny Tapeout CI, IHP SG13CMOS5L, 8x4 tiles)

| Item | Result |
|---|---|
| Hardening (`gds`) | passes |
| Precheck | passes, all 10 checks |
| Gate-level test (`gl_test`) | passes (the cocotb tests on the post-layout netlist) |
| Utilisation | about 10.5% of the 8x4 area |
| Cells | about 6,100 (excluding fill and tap cells), of which about 1,200 flip-flops |

The design is small: it uses roughly a tenth of the available area. That leaves room for a larger program memory
(currently 64 words) or more units if a use for them appears. The `clock_hz` in `info.yaml` is a 50 MHz target;
detailed timing reports have not been analysed yet.

## Limitations

* No silicon testing: everything so far is simulation, gate-level simulation and the Tiny Tapeout layout checks.
* 64 words of program memory, 8-bit data, 4 registers.
* The edge timer watches the 8 dedicated inputs, not the open-drain pins.
* I2C is a single-master write demo (no multi-master arbitration, no read transaction yet); SPI is mode 0 only.
* The program is lost whenever the design is deselected and must be reloaded.

## Using it

```bash
python3 tools/asm.py programs/uart_tx.asm -o uart_tx.hex     # assemble (one 16-bit word per line)
python3 tools/test_pemu.py        # model and assembler tests
python3 tools/lockstep.py         # Verilog vs golden model, every cycle
python3 tools/test_top.py         # real top level, program loaded over SPI
python3 tools/mutation_check.py   # prove the checks catch bugs (needs iverilog)
cd test && make                   # the cocotb tests used by CI
```

## Repository layout

```
src/        the chip: pemu_core.v, prog_mem.v, spi_loader.v, tt_um_pemu.v (top)
tools/      isa.py (encodings), asm.py (assembler), model.py (golden model), slaves.py (peripheral models), tests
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
