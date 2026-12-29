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
| Verification | | cycle-by-cycle comparison with a golden model, random multi-core images, 46 injected bugs, unbounded formal proofs of the core's timing rules |
| Data buffering | FIFOs, autopush/pull | none (an obvious next step) |

## The brief, bullet by bullet

| Bullet | Status |
|---|---|
| UART, SPI, I2C | **Done as programs:** UART TX/RX (and autobaud), SPI master and slave, I2C master write |
| Low-speed USB (stretch) | **Not done.** The ingredients now exist (CRC unit, branch on zero, NRZI and bit stuffing are short loops), but a full packet exchange needs about 33 cycles per bit at 50 MHz and has not been written or verified |
| 10 Mbit Ethernet (stretch) | **Not done; transmit-only looks feasible in principle, receive does not.** Manchester at 10 Mbit/s has 50 ns half-bits: 2.5 cycles at 50 MHz (impossible), but a whole number at 40 MHz (2) or 60 MHz (3) because the clock is supplied from outside. At 60 MHz a bit cell is 6 cycles, which fits six instructions (two `PUT`s, two shifts, a loop counter, one spare); at 40 MHz it is only 4 cycles and we found no way to do it. The byte supply would need a second core feeding the mailbox so no bit is stretched, and the frame check sequence (CRC-32) would be precomputed by a tool because the on-chip CRC unit is 16 bits. None of this is built or tested, and it depends on the layout reaching 60 MHz, which is not yet known. Receiving is not feasible without new hardware (an edge FIFO): edges can arrive every 3 cycles, faster than one `WAITE`/`GETD`/decode sequence. The electrical interface (a transformer or PHY) and link pulses are outside what the chip's pins provide. |
| PS/2 | **Done** as a program (`ps2_host.asm`): a keyboard host that follows the device's clock with the edge timer and checks parity |
| JTAG, SWD, CAN | **Not done yet.** JTAG is a longer program on the existing hardware (a 32-bit shift needs more registers than one core has, so it is best split over two cores); SWD and CAN need bit stuffing, turnaround handling and CRC and are larger |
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
