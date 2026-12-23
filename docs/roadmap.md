# How pemu answers the brief

The competition brief asks for a chip that can support new protocols *after* fabrication, within its timing and
I/O limits, and says to look at the RP2040 PIO state machines and TI's PRU cores and ask what you would do
differently. This page lists what we did differently, where each bullet of the brief stands, and what the
architecture leaves open. It is deliberately honest about what is demonstrated and what is not.

## Compared with the RP2040 PIO (from public descriptions; we have not used one)

| | PIO | pemu |
|---|---|---|
| Concurrency | 4 small state machines per block | 4 full cores that share pins by explicit ownership and a mailbox |
| Arithmetic | two scratch registers | four registers and an ALU, branch on any register |
| Measuring a signal | wait for a pin level | an edge timer (`WAITE`, `GETD`, `WAITR`): measure, then act at the measured rate |
| Timing guarantees | none built in | every instruction has a fixed length, and `tools/timing.py` proves timing claims for all inputs |
| Checksums | in software | programmable CRC unit |
| Shared buses | | open-drain pins with readback |
| Verification | | cycle-by-cycle comparison with a golden model, random multi-core images, 40+ injected bugs |
| Data buffering | FIFOs, autopush/pull | none (an obvious next step) |

## The brief, bullet by bullet

| Bullet | Status |
|---|---|
| UART, SPI, I2C | **Done as programs:** UART TX/RX (and autobaud), SPI master and slave, I2C master write |
| Low-speed USB (stretch) | **Not done.** The ingredients now exist (CRC unit, branch on zero, NRZI and bit stuffing are short loops), but a full packet exchange needs about 33 cycles per bit at 50 MHz and has not been written or verified |
| 10 Mbit Ethernet (stretch) | **Not attempted.** Manchester at 10 Mbit needs 2.5 cycles per half bit at 50 MHz, so it needs a different clock and dedicated Manchester and CRC-32 hardware |
| JTAG, SWD, PS/2, CAN | **Not done yet.** PS/2 and JTAG are short programs on the existing hardware; SWD and CAN need bit stuffing, turnaround handling and CRC and are larger |
| Test on an FPGA | **Not done.** Everything so far is simulation, gate-level simulation and the Tiny Tapeout flow |
| Something we hadn't thought of | The edge timer and measure-then-adapt programs (`autobaud_tx.asm`), provable timing, and running several protocols on separate cores at once |

## Area

The brief says winners occupy a full 8x4 slot and favours designs that make the most of it. The first single-core
revision used about 10% of the slot. The four-core revision is the response to that; its layout results are
reported in the README once the flow has run.

## Adding a protocol after the fact

A new protocol is a new `.asm` file, an assembler run and a load over the SPI pins. No hardware change is needed
unless the protocol needs an operation the instruction set lacks. For that case see "Extending the architecture"
in `docs/isa.md`.
