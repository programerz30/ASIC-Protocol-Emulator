"""Lockstep verification: run the same program + input stimulus on the Verilog
core (via Icarus Verilog) and on the Python golden model, and compare the FULL
architectural state after every single clock cycle.

    python3 tools/lockstep.py               # directed programs + 100 random programs
    python3 lockstep.py --fuzz 500 --seed 7

Needs `iverilog` and `vvp` on the PATH (sudo apt install iverilog).
"""
import argparse
import os
import random
import subprocess
import sys
import tempfile

from asm import assemble
from isa import *
from model import Model
from testutil import crc_program, crc32_program
from slaves import I2cSlave, SpiMaster, SpiSlave, closed_loop_stimulus, ps2_stimulus

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)           # repository root
BUILD = os.environ.get("PEMU_BUILD", os.path.join(ROOT, "build"))
SRC_DIR = os.environ.get("PEMU_SRC", os.path.join(ROOT, "src"))
VVP = os.path.join(BUILD, "lockstep.vvp")
SRCS = [os.path.join(SRC_DIR, "pemu_core.v"), os.path.join(ROOT, "tb", "tb_lockstep.v")]
FIELDS = ["pc", "r0", "r1", "r2", "r3", "f", "out", "d", "halted", "aux_oe",
          "claim_pins", "claim_aux", "mbx_we", "mbx_idx", "mbx_data"]


def build():
    os.makedirs(BUILD, exist_ok=True)
    if os.path.exists(VVP) and os.path.getmtime(VVP) >= max(os.path.getmtime(s) for s in SRCS):
        return
    subprocess.run(["iverilog", "-Wall", "-Wno-timescale", "-o", VVP] + SRCS, check=True)


def rtl_states(words, stim, cycles):
    build()
    with tempfile.TemporaryDirectory() as tmp:
        prog, inp, out = (os.path.join(tmp, n) for n in ("prog.hex", "in.hex", "trace.txt"))
        open(prog, "w").write("\n".join(f"{w:04x}" for w in words) + "\n")
        open(inp, "w").write("\n".join(f"{v:04x}" for v in stim[:cycles]) + "\n")
        subprocess.run(["vvp", VVP, f"+prog={prog}", f"+in={inp}", f"+out={out}",
                        f"+cycles={cycles}"], check=True, capture_output=True)
        rows = []
        for line in open(out):
            pc, regs, f, o, d, h, aux, cp, ca, mw, mi, md = line.split()
            rows.append((int(pc, 16), int(regs[0:2], 16), int(regs[2:4], 16),
                         int(regs[4:6], 16), int(regs[6:8], 16), int(f), int(o, 16),
                         int(d, 16), int(h), int(aux), int(cp, 16), int(ca, 16), int(mw), int(mi), int(md, 16)))
        return rows


def model_states(words, stim, cycles):
    m = Model(words, mem_words=256)
    rows = []
    for c in range(cycles):
        m.tick(stim[c])
        rows.append((m.pc, *m.regs, m.f, m.out, m.d, int(m.halted), m.aux_oe,
                     m.claim_pins, m.claim_aux, m.mbx_we, m.mbx_idx, m.mbx_data))
    return rows


def compare(name, words, stim, cycles):
    stim = list(stim) + [0] * max(0, cycles - len(stim))
    want, got = model_states(words, stim, cycles), rtl_states(words, stim, cycles)
    if len(got) != len(want):
        raise AssertionError(f"{name}: RTL produced {len(got)} cycles, expected {len(want)}")
    for c, (w, g) in enumerate(zip(want, got)):
        if w != g:
            diff = ", ".join(f"{k}: model={a:#x} rtl={b:#x}"
                             for k, a, b in zip(FIELDS, w, g) if a != b)
            raise AssertionError(f"{name}: mismatch at cycle {c}: {diff}")
    return want


# ------------------------------------------------------------ random programs
def random_program(rng):
    n = rng.randint(4, 40)
    ops = [NOP, LDI, LDI, ALU, ALU, ADDI, OUT, OUTI, PIN, PIN, IN, SAMP, WAIT,
           JMP, BRF, BRNF, DJNZ, DJNZ, EXT, EXT]
    words = []
    for idx in range(n):
        op = rng.choice(ops)
        rd, rs, pin, imm = rng.randint(0, 3), rng.randint(0, 3), rng.randint(0, 7), rng.randint(0, 255)
        tgt = rng.randint(0, n)          # n is the HALT appended below
        if op == NOP:
            w = 0
        elif op in (LDI, ADDI):
            w = rd << 10 | imm
        elif op == ALU:
            w = rd << 10 | rs << 8 | rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 8, 2, 10, 10])
        elif op == OUT:
            w = rs << 8
        elif op == OUTI:
            w = imm
        elif op == PIN:
            w = pin << 8 | (1 << 7 | rs << 4 | rng.randint(0, 1) << 3 if rng.random() < 0.4 else rng.randint(0, 1) << 6)
        elif op == IN:
            w = rd << 10
        elif op == SAMP:
            w = (rng.randint(0, 2) << 8 | 1 << 7) if rng.random() < 0.3 else pin << 8   # SAMPA or SAMP
        elif op == WAIT:
            w = rng.choice([1, 2, 3, 5, 8, 13, 0]) if rng.random() < 0.97 else 0
        elif op in (JMP, BRF, BRNF):
            w = tgt
        elif op == DJNZ:
            w = rd << 10 | tgt
        else:  # EXT
            func = rng.randint(0, 15)
            if func == 0:
                w = pin << 8 | rng.randint(0, 2) << 4
            elif func == 1:
                w = rd << 10 | rng.randint(0, 1) << 4 | 1
            elif func == 2:
                w = rs << 8 | 2
            elif func in (3, 4):                      # PULL / FREE
                w = rng.randint(0, 2) << 8 | func
            elif func == 5:                           # ODH
                w = rng.randint(0, 2) << 8 | rs << 4 | 5
            elif func == 6:                           # CLAIM
                w = imm << 4 | 6
            elif func == 7:                           # CLAIMA
                w = rng.randint(0, 7) << 4 | 7
            elif func == 8:                           # MPUT
                w = rng.randint(0, 3) << 8 | rs << 4 | 8
            elif func == 9:                           # MGET
                w = rd << 10 | rng.randint(0, 3) << 8 | 9
            elif func == 10:                          # CORE
                w = rd << 10 | 10
            elif func in (11, 12):                    # BRZ / BRNZ (PC-relative, -32 .. +31)
                t = rng.randint(max(0, idx + 1 - 32), min(n, idx + 1 + 31))
                w = rd << 10 | ((t - (idx + 1)) & 0x3F) << 4 | func
            elif func == 13:                          # CRCW
                w = rng.randint(0, 7) << 8 | rs << 4 | 13
            elif func == 14:                          # CRCR
                w = rd << 10 | rng.randint(0, 3) << 8 | 14
            else:                                     # CRCB
                w = rs << 4 | 15
        words.append(op << 12 | w)
    words.append(HALT << 12)
    return words


def random_stimulus(rng, cycles):
    stim, v = [], rng.randrange(2048)          # bits 7:0 = ui_in, bits 10:8 = aux pins
    while len(stim) < cycles:
        stim += [v] * rng.randint(1, 40)
        v = v ^ (1 << rng.randint(0, 10)) if rng.random() < 0.8 else rng.randrange(2048)
    return stim[:cycles]


# ----------------------------------------------------------------------- main
def directed():
    def prog(name):
        return assemble(open(os.path.join(ROOT, "programs", name)).read())[0]

    compare("uart_tx", prog("uart_tx.asm"), [0] * 300, 300)
    for width in (24, 50):
        pulse = [0 if 20 <= c < 20 + width else 1 for c in range(700)]
        compare(f"autobaud_tx({width})", prog("autobaud_tx.asm"), pulse, 700)
    for byte in (0xA5, 0x41):
        frame = [1 if c < 41 else ([0] + [(byte >> i) & 1 for i in range(8)] + [1])[min((c - 41) // 16, 9)]
                 for c in range(400)]
        compare(f"uart_rx({byte:#x})", prog("uart_rx.asm"), frame, 400)
    spi = prog("spi_master.asm")
    for slave_byte in (0xA5, 0x3C):
        compare(f"spi_master({slave_byte:#x})", spi, closed_loop_stimulus(spi, SpiSlave(slave_byte), 500), 500)
    for k, (data, poly, init) in enumerate(((b"1234", 0xA001, 0xFFFF), (b"\x5a\xc3", 0x0014, 0x001F), (b"\xde\xad\xbe", 0x8408, 0x1234))):
        words = assemble(crc_program(data, poly, init))[0]
        compare(f"crc unit #{k}", words, [0] * 400, 400)
    compare("crc32 unit", assemble(crc32_program(b"123456789"))[0], [0] * 700, 700)
    i2c = prog("i2c_master.asm")
    for addr in (0x50, 0x51):
        compare(f"i2c_master(slave {addr:#x})", i2c, closed_loop_stimulus(i2c, I2cSlave(addr), 1200), 1200)
    compare("ws2812", prog("ws2812.asm"), [0] * 4600, 4600)
    ps2 = prog("ps2_host.asm")
    compare("ps2_host", ps2, ps2_stimulus([0x1C, 0xF0, 0x5A]) + [3] * 60, 1600)
    compare("ps2_host bad parity", ps2, ps2_stimulus([0x1C, 0x2D], bad=(1,)) + [3] * 60, 1100)
    spi_s = prog("spi_slave.asm")
    for sent in (0x3C, 0x81):
        compare(f"spi_slave(master sends {sent:#x})", spi_s, closed_loop_stimulus(spi_s, SpiMaster(sent), 400), 400)
    # long run: D must saturate at 0xFFFF after 65535+ cycles between two captures
    wave = [1 if (10 <= c < 100 or c >= 70010) else 0 for c in range(70100)]
    rows = compare("d_saturation", assemble("waite 0, rise\nwaite 0, rise\ngetd r0, lo\n"
                                            "getd r1, hi\nhalt")[0], wave, 70100)
    assert rows[-1][7] == 0xFFFF, "saturation test did not reach 0xFFFF"
    print("directed programs: OK (uart_tx, uart_rx, autobaud_tx at 2 rates, spi_master, i2c_master, ws2812, spi_slave, ps2_host, D saturation)")


def fuzz(count, seed, cycles=400):
    rng = random.Random(seed)
    for i in range(count):
        words, stim = random_program(rng), None
        stim = random_stimulus(rng, cycles)
        compare(f"fuzz #{i} (seed {seed})", words, stim, cycles)
    print(f"random programs: OK ({count} programs x {cycles} cycles, seed {seed})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuzz", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    try:
        directed()
        fuzz(args.fuzz, args.seed)
    except AssertionError as e:
        sys.exit(f"LOCKSTEP FAILED: {e}")
    print("ALL LOCKSTEP CHECKS PASSED")
