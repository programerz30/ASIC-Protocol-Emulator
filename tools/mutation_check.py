"""Do the checkers actually catch bugs?

Injects plausible bugs into the RTL one at a time and confirms the matching
checker fails for each one. The original RTL is always restored afterwards.

  * core bugs   -> lockstep.py  (Verilog core vs Python model, full state per cycle)
  * loader bugs -> test_top.py  (real top level, program loaded over SPI)

    python3 tools/mutation_check.py
"""
import os
import sys

import lockstep
import test_top

RTL_DIR = os.path.join(lockstep.ROOT, "src")
CORE, LOADER = "pemu_core.v", "spi_loader.v"

# (name, file, old text, new text)
CORE_MUTANTS = [
    ("WAIT off by one",             CORE, "wait_left <= imm - 8'd1;", "wait_left <= imm;"),
    ("WAITR off by one",            CORE, "wait_left <= b - 8'd1;", "wait_left <= b;"),
    ("DJNZ tests old value",        CORE, "if (dec_new != 8'd0) pc <= imm[AW-1:0];", "if (a != 8'd0) pc <= imm[AW-1:0];"),
    ("SHRF ignores flag",           CORE, "4'd9:    alu_y = {f, a[7:1]};", "4'd9:    alu_y = {1'b0, a[7:1]};"),
    ("SUB operands swapped",        CORE, "4'd2:    alu_y = a - b;", "4'd2:    alu_y = b - a;"),
    ("rise/fall swapped",           CORE, "2'd0:    edge_hit = ~prv &  cur;", "2'd0:    edge_hit =  prv & ~cur;"),
    ("D does not saturate",         CORE, "d     <= (since == 16'hFFFF) ? 16'hFFFF : since + 16'd1;", "d     <= since + 16'd1;"),
    ("D off by one",                CORE, "since + 16'd1;\n                since <= 16'd0;", "since;\n                since <= 16'd0;"),
    ("only 1 synchronizer stage",   CORE, "sync1     <= sync0;", "sync1     <= pins_in;"),
    ("BRNF branches when F=1",      CORE, "OP_BRNF: if (!f) pc <= imm[AW-1:0];", "OP_BRNF: if (f) pc <= imm[AW-1:0];"),
    ("PUT uses wrong register bit", CORE, ": regs[imem_data[5:4]][0];", ": regs[imem_data[5:4]][1];"),
    ("GETD hi/lo swapped",          CORE, "imem_data[4] ? d[15:8] : d[7:0]", "imem_data[4] ? d[7:0] : d[15:8]"),
    ("WAITE does not stall",        CORE, "EXT_WAITE: if (!edge_hit) pc <= pc;", "EXT_WAITE: ;"),
    ("HALT does not hold pc",       CORE, "halted <= 1'b1;\n                        pc <= pc;", "halted <= 1'b1;"),
    ("PUTH reads bit 6 not bit 7", CORE, "imem_data[3] ? regs[imem_data[5:4]][7]", "imem_data[3] ? regs[imem_data[5:4]][6]"),
    ("SHLF ignores flag",          CORE, "4'd10:   alu_y = {a[6:0], f};", "4'd10:   alu_y = {a[6:0], 1'b0};"),
    ("ODH polarity inverted",      CORE, "aux_oe <= odh_bit ? (aux_oe & ~aux_mask) : (aux_oe | aux_mask);", "aux_oe <= odh_bit ? (aux_oe | aux_mask) : (aux_oe & ~aux_mask);"),
    ("PULL does nothing",          CORE, "EXT_PULL:  aux_oe <= aux_oe |  aux_mask;", "EXT_PULL:  aux_oe <= aux_oe;"),
    ("FREE does nothing",          CORE, "EXT_FREE:  aux_oe <= aux_oe & ~aux_mask;", "EXT_FREE:  aux_oe <= aux_oe;"),
    ("SAMPA reads the wrong bank",  CORE, "f <= imem_data[7] ? aux_bit : seen[pin_n];", "f <= seen[pin_n];"),
    ("aux input has 1 sync stage",  CORE, "aux1      <= aux0;", "aux1      <= aux_in;"),
    ("ADDI adds a register",        CORE, "OP_ADDI: regs[rd] <= a + imm;", "OP_ADDI: regs[rd] <= a + b;"),
]

LOADER_MUTANTS = [
    ("loader samples on falling SCK", LOADER, "wire sck_rise = sck_q2 & ~sck_prev;", "wire sck_rise = ~sck_q2 & sck_prev;"),
    ("loader reads LSB first",        LOADER, "shift <= {shift[13:0], mosi_q2};", "shift <= {mosi_q2, shift[14:1]};"),
    ("address not reset per frame",   LOADER, "                waddr  <= {AW{1'b0}};\n                any    <= 1'b0;", "                any    <= 1'b0;"),
    ("word written one bit early",    LOADER, "if (bitcnt == 4'd15) begin", "if (bitcnt == 4'd14) begin"),
    ("partial word kept (bitcnt kept)", LOADER, "                bitcnt <= 4'd0;\n                waddr", "                waddr"),
    ("uio_oe ignores aux pin 0",
        "tt_um_pemu.v", "assign uio_oe  = {aux_oe[2], aux_oe[1], 2'b11, aux_oe[0], 3'b000};", "assign uio_oe  = {aux_oe[2], aux_oe[1], 2'b11, 1'b0, 3'b000};"),
    ("SDA and SCL inputs swapped",
        "tt_um_pemu.v", ".aux_in({uio_in[7], uio_in[6], uio_in[3]})", ".aux_in({uio_in[7], uio_in[3], uio_in[6]})"),
    ("core not held in reset while loading",
        "tt_um_pemu.v", "wire          core_rst = rst | loading | ~loaded;", "wire          core_rst = rst | ~loaded;"),
]


def run_group(title, mutants, suite):
    missed = []
    print(f"-- {title}")
    for name, fname, old, new in mutants:
        path = os.path.join(RTL_DIR, fname)
        original = open(path).read()
        assert old in original, f"mutation target not found: {name}"
        open(path, "w").write(original.replace(old, new, 1))
        for built in (lockstep.VVP, test_top.VVP):
            if os.path.exists(built):
                os.remove(built)
        try:
            suite()
            missed.append(name)
            print(f"   MISSED  {name}")
        except (AssertionError, Exception) as e:  # a crash or timeout also counts as 'caught'
            msg = str(e).split(": ", 1)[-1][:58]
            print(f"   caught  {name:38s} {msg}")
        finally:
            open(path, "w").write(original)
    return missed


def quiet(fn, *a, **k):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        fn(*a, **k)


if __name__ == "__main__":
    missed = []
    try:
        missed += run_group("core bugs (lockstep.py)", CORE_MUTANTS,
                            lambda: (quiet(lockstep.directed), quiet(lockstep.fuzz, 300, 1)))
        missed += run_group("loader / top-level bugs (test_top.py)", LOADER_MUTANTS,
                            lambda: quiet(test_top.main))
    finally:
        for built in (lockstep.VVP, test_top.VVP):
            if os.path.exists(built):
                os.remove(built)
    total = len(CORE_MUTANTS) + len(LOADER_MUTANTS)
    print(f"\n{total - len(missed)}/{total} injected bugs caught")
    sys.exit(1 if missed else 0)
