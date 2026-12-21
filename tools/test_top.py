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
from lockstep import random_program, random_stimulus
from model import Model
from slaves import I2cSlave, SpiSlave, closed_loop_stimulus

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)           # repository root
BUILD = os.path.join(ROOT, "build")
VVP = os.path.join(BUILD, "top.vvp")
SRCS = [os.path.join(ROOT, p) for p in
        ("src/prog_mem.v", "src/spi_loader.v", "src/pemu_core.v", "src/tt_um_pemu.v", "tb/tb_top.v")]
MEM_WORDS = 64


def build():
    os.makedirs(BUILD, exist_ok=True)
    if os.path.exists(VVP) and os.path.getmtime(VVP) >= max(os.path.getmtime(s) for s in SRCS):
        return
    subprocess.run(["iverilog", "-Wall", "-o", VVP] + SRCS, check=True)


def rtl_rows(words, stim, cycles, reload=False):
    build()
    with tempfile.TemporaryDirectory() as tmp:
        prog, inp, out = (os.path.join(tmp, n) for n in ("prog.hex", "in.hex", "trace.txt"))
        open(prog, "w").write("\n".join(f"{w:04x}" for w in words) + "\n")
        open(inp, "w").write("\n".join(f"{v:04x}" for v in stim[:cycles]) + "\n")
        subprocess.run(["vvp", VVP, f"+prog={prog}", f"+words={len(words)}", f"+in={inp}",
                        f"+out={out}", f"+cycles={cycles}", f"+reload={int(reload)}"],
                       check=True, capture_output=True)
        return [(int(a, 16), int(b), int(c)) for a, b, c in (l.split() for l in open(out))]


def model_rows(words, stim, cycles):
    m = Model(words, mem_words=MEM_WORDS)
    rows = []
    for c in range(cycles):
        m.tick(stim[c])
        rows.append((m.out, int(m.halted), m.aux_oe))
    return rows


def compare(name, words, stim, cycles, reload=False):
    stim = list(stim) + [0] * max(0, cycles - len(stim))
    want, got = model_rows(words, stim, cycles), rtl_rows(words, stim, cycles, reload)
    assert len(got) == len(want), f"{name}: got {len(got)} cycles, expected {len(want)}"
    for c, (w, g) in enumerate(zip(want, got)):
        if w != g:
            raise AssertionError(f"{name}: mismatch at cycle {c}: model (out,halted,aux_oe)="
                                 f"({w[0]:#x},{w[1]},{w[2]}) top-level=({g[0]:#x},{g[1]},{g[2]})")


def prog(name):
    return assemble(open(os.path.join(ROOT, "programs", name)).read())[0]


def main(fuzz_count=60, seed=3):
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
    print("system level, directed: OK (uart_tx, uart_tx after reload, uart_rx, autobaud_tx, spi_master, i2c_master)")

    rng = random.Random(seed)
    for i in range(fuzz_count):
        words = random_program(rng)
        assert len(words) <= MEM_WORDS
        compare(f"fuzz #{i} (seed {seed})", words, random_stimulus(rng, 300), 300, reload=(i % 4 == 0))
    print(f"system level, random: OK ({fuzz_count} programs, every 4th after a reload)")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        sys.exit(f"SYSTEM TEST FAILED: {e}")
    print("ALL SYSTEM-LEVEL CHECKS PASSED")
