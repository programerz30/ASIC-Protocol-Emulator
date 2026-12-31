"""System-level check of the real Tiny Tapeout top level (tt_um_programerz30_pemu).

Programs are loaded through the SPI loader, exactly as the outside world would,
then run against an input stimulus. The pins and halted flag must match the
golden model cycle for cycle.

    python3 tools/test_top.py
"""
import os
import random
import subprocess
import sys
import tempfile

from asm import assemble
from isa import BANK_WORDS, HALT, NCORES
from lockstep import random_program, random_stimulus
from model import Model, System
from pack import pack
from slaves import I2cSlave, SpiMaster, SpiSlave, closed_loop_stimulus, ps2_stimulus

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)           # repository root
BUILD = os.environ.get("PEMU_BUILD", os.path.join(ROOT, "build"))
SRC_DIR = os.environ.get("PEMU_SRC", os.path.join(ROOT, "src"))
VVP = os.path.join(BUILD, "top.vvp")
SRCS = [os.path.join(SRC_DIR, f) for f in ("prog_mem.v", "spi_loader.v", "pemu_core.v", "tt_um_pemu.v")] + \
       [os.path.join(ROOT, "tb", "tb_top.v")]
MEM_WORDS = BANK_WORDS


def build():
    os.makedirs(BUILD, exist_ok=True)
    if os.path.exists(VVP) and os.path.getmtime(VVP) >= max(os.path.getmtime(s) for s in SRCS):
        return
    subprocess.run(["iverilog", "-Wall", "-Wno-timescale", "-o", VVP] + SRCS, check=True)


def rtl_rows(words, stim, cycles, reload=False, expected_nwords=None):
    build()
    with tempfile.TemporaryDirectory() as tmp:
        prog, inp, out = (os.path.join(tmp, n) for n in ("prog.hex", "in.hex", "trace.txt"))
        open(prog, "w").write("\n".join(f"{w:04x}" for w in words) + "\n")
        open(inp, "w").write("\n".join(f"{v:04x}" for v in stim[:cycles]) + "\n")
        args = ["vvp", VVP, f"+prog={prog}", f"+words={len(words)}", f"+in={inp}",
                f"+out={out}", f"+cycles={cycles}", f"+reload={int(reload)}"]
        if expected_nwords is not None:
            args.append(f"+expect_nwords={expected_nwords}")
        subprocess.run(args,
                       check=True, capture_output=True)
        return [(int(a, 16), int(b), int(c)) for a, b, c in (l.split() for l in open(out))]


def model_rows(words, stim, cycles):
    m = System(words, mem_words=MEM_WORDS)
    rows = []
    for c in range(cycles):
        m.tick(stim[c])
        rows.append((m.out, int(m.halted), m.aux_oe))
    return rows


def compare(name, words, stim, cycles, reload=False, expected_nwords=None):
    stim = list(stim) + [0] * max(0, cycles - len(stim))
    want = model_rows(words, stim, cycles)
    got = rtl_rows(words, stim, cycles, reload, expected_nwords)
    assert len(got) == len(want), f"{name}: got {len(got)} cycles, expected {len(want)}"
    for c, (w, g) in enumerate(zip(want, got)):
        if w != g:
            raise AssertionError(f"{name}: mismatch at cycle {c}: model (out,halted,aux_oe)="
                                 f"({w[0]:#x},{w[1]},{w[2]}) top-level=({g[0]:#x},{g[1]},{g[2]})")


def prog(name):
    return assemble(open(os.path.join(ROOT, "programs", name)).read())[0]


def main(fuzz_count=60, seed=3, multi_count=40):
    compare("uart_tx via SPI load", prog("uart_tx.asm"), [0] * 300, 300)
    compare("uart_tx after a reload", prog("uart_tx.asm"), [0] * 300, 300, reload=True)
    byte = 0xA5
    frame = [1 if c < 41 else ([0] + [(byte >> i) & 1 for i in range(8)] + [1])[min((c - 41) // 16, 9)]
             for c in range(400)]
    compare("uart_rx via SPI load", prog("uart_rx.asm"), frame, 400)
    pulse = [0 if 20 <= c < 44 else 1 for c in range(700)]
    compare("autobaud_tx via SPI load", prog("autobaud_tx.asm"), pulse, 700)
    spi = prog("spi_master.asm")
    compare("spi_master via SPI load", spi, closed_loop_stimulus(spi, SpiSlave(0xA5), 500, MEM_WORDS), 500)
    i2c = prog("i2c_master.asm")
    for addr in (0x50, 0x51):
        compare(f"i2c_master via SPI load (slave {addr:#x})", i2c, closed_loop_stimulus(i2c, I2cSlave(addr), 1200, MEM_WORDS), 1200)
    compare("ws2812 via SPI load", prog("ws2812.asm"), [0] * 4600, 4600)
    compare("ps2_host via SPI load", prog("ps2_host.asm"), ps2_stimulus([0x1C, 0xF0, 0x5A]) + [3] * 60, 1600)
    spi_s = prog("spi_slave.asm")
    compare("spi_slave via SPI load", spi_s, closed_loop_stimulus(spi_s, SpiMaster(0x3C), 400, MEM_WORDS), 400)
    def asm(text):
        return assemble(text)[0]

    # two cores claim the same pin and write the same mailbox slot in the same cycle: the lowest core must win
    race0 = asm("claim 0x01\nldi r0, 0x10\nmput 0, r0\nwait 10\nmget r1, 0\nout r1\nhalt")
    race1 = asm("claim 0x01\nldi r0, 0x21\nmput 0, r0\nouti 0xFF\nwait 30\nhalt")
    compare("claim and mailbox race, 2 cores", pack([race0, race1]), [0] * 200, 200)
    # all three cores write their own mailbox slot with their core number, core 0 reads each slot
    prints = "\n".join(f"mget r1, {k}\nout r1\nnop" for k in range(NCORES))
    cores = [asm("core r2\nldi r3, 0x50\nadd r3, r2\nmput 0, r3\nwait 20\n" + prints + "\nhalt")]
    for k in range(1, NCORES):
        cores.append(asm(f"core r2\nldi r3, 0x50\nadd r3, r2\nmput {k}, r3\nhalt"))
    compare("three cores, mailbox slots and core numbers", pack(cores), [0] * 200, 200)
    # open-drain pins owned and driven by cores other than core 0: the chip's uio_oe must follow the owner
    aux = [asm("wait 40\nhalt"),
           asm("claima 2\npull 1\nwait 30\nfree 1\nwait 5\nhalt"),
           asm("claima 4\npull 2\nwait 20\nhalt")]
    compare("aux pins owned by cores 1 and 2", pack(aux), [0] * 150, 150)
    # an image of exactly one bank must start core 0 only
    exact = prog("uart_tx.asm")
    compare("image of exactly one bank", exact + [HALT << 12] * (MEM_WORDS - len(exact)), [0] * 300, 300)

    two = pack([prog("multi_core0.asm"), prog("multi_core1.asm")])
    compare("two cores via SPI load", two, [0] * 800, 800)
    print("system level, directed: OK (uart_tx, uart_tx after reload, uart_rx, autobaud_tx, spi_master, i2c_master, ws2812, spi_slave, ps2_host, two cores)")

    rng = random.Random(seed)
    for i in range(fuzz_count):
        words = random_program(rng)
        assert len(words) <= MEM_WORDS
        compare(f"fuzz #{i} (seed {seed})", words, random_stimulus(rng, 300), 300, reload=(i % 4 == 0))
    print(f"system level, random: OK ({fuzz_count} programs, every 4th after a reload)")

    # several random programs at once, one per core: the cores interact through pin ownership and the mailbox
    for i in range(multi_count):
        cores = [random_program(rng) for _ in range(rng.randint(2, NCORES))]
        compare(f"multi-core fuzz #{i} ({len(cores)} cores, seed {seed})", pack(cores), random_stimulus(rng, 300), 300)
    print(f"system level, random multi-core: OK ({multi_count} images of 2 to {NCORES} cores, 300 cycles each)")

    # The loader accepts exactly the physical 384-word memory and ignores a longer frame.
    overlong = [HALT << 12] * (NCORES * MEM_WORDS) + [0x50FF, HALT << 12] * 8
    compare("loader caps a long frame at physical memory depth", overlong, [0] * 10, 10,
            expected_nwords=NCORES * MEM_WORDS)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        sys.exit(f"SYSTEM TEST FAILED: {e}")
    print("ALL SYSTEM-LEVEL CHECKS PASSED")
