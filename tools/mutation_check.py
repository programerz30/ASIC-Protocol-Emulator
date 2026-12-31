"""Do the checkers actually catch bugs?

Injects plausible bugs into the RTL one at a time and confirms the checks fail for each one.
Every mutant is built in a TEMPORARY COPY of src/, so the real source files are never touched,
even if this script is interrupted.

  * core bugs   -> lockstep.py  (Verilog core vs Python model, full state per cycle)
  * system bugs -> test_top.py  (real top level, programs loaded over SPI, multi-core images)

    python3 tools/mutation_check.py              # all mutants
    python3 tools/mutation_check.py --only CRC   # only mutants whose name contains the text
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")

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
    ("BRZ branches when nonzero",  CORE, "EXT_BRZ:   if (a == 8'd0) pc <= pc + 1'b1 + br_off[AW-1:0];", "EXT_BRZ:   if (a != 8'd0) pc <= pc + 1'b1 + br_off[AW-1:0];"),
    ("BRNZ branches when zero",    CORE, "EXT_BRNZ:  if (a != 8'd0) pc <= pc + 1'b1 + br_off[AW-1:0];", "EXT_BRNZ:  if (a == 8'd0) pc <= pc + 1'b1 + br_off[AW-1:0];"),
    ("CRC ignores the data bit",   CORE, "wire       crc_fb   = crc[0] ^ reg54[0];", "wire       crc_fb   = crc[0];"),
    ("CRC polynomial inverted",    CORE, "(crc_fb ? poly : 32'd0)", "(crc_fb ? 32'd0 : poly)"),
    ("CRCW high poly byte wrong",  CORE, "default: poly[31:24] <= reg54;", "default: poly[7:0]   <= reg54;"),
    ("CRCR hi/lo swapped",         CORE, "2'd1:    crc_byte = crc[15:8];", "2'd1:    crc_byte = crc[7:0];"),
    ("MGET slot 1 reads slot 0",   CORE, "2'd1:    mbx_sel = mbx_rdata[15:8];", "2'd1:    mbx_sel = mbx_rdata[7:0];"),
    ("CORE returns 0",             CORE, "EXT_CORE:  regs[rd] <= core_num;", "EXT_CORE:  regs[rd] <= 8'd0;"),
    ("MPUT always uses slot 0",    CORE, "mbx_idx <= imem_data[9:8];", "mbx_idx <= 2'd0;"),
    ("CLAIM mask mis-decoded",     CORE, "claim_pins <= imem_data[11:4];", "claim_pins <= imem_data[10:3];"),
    ("branch offset not sign-extended", CORE, "wire [7:0] br_off = {{2{imem_data[9]}}, imem_data[9:4]};", "wire [7:0] br_off = {2'b00, imem_data[9:4]};"),
    ("CRC top byte written to byte 2", CORE, "3'd3:    crc[31:24]  <= reg54;", "3'd3:    crc[23:16]  <= reg54;"),
    ("CRC upper half never shifted", CORE, "wire [31:0] crc_next = {1'b0, crc[31:1]} ^", "wire [31:0] crc_next = {17'd0, crc[15:1]} ^"),
    ("CRCR byte 2 reads byte 3",    CORE, "2'd2:    crc_byte = crc[23:16];", "2'd2:    crc_byte = crc[31:24];"),
    ("poly byte 2 goes to byte 1",  CORE, "3'd6:    poly[23:16] <= reg54;", "3'd6:    poly[15:8]  <= reg54;"),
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
        "tt_um_pemu.v", "wire core_rst = rst | loading | ~loaded;", "wire core_rst = rst | ~loaded;"),
    ("highest core wins a claim tie",
        "tt_um_pemu.v", "for (i = NC - 1; i >= 0; i = i - 1) begin", "for (i = 0; i < NC; i = i + 1) begin"),
    ("output pins always core 0",
        "tt_um_pemu.v", "assign uo_out[g] = cand[own_pin_r[2*g +: 2]];", "assign uo_out[g] = cand[0];"),
    ("aux pins always core 0",
        "tt_um_pemu.v", "assign aux_oe[g] = cand[own_aux_r[2*g +: 2]];", "assign aux_oe[g] = cand[0];"),
    ("core 1 starts on an incomplete 128-word image",
        "tt_um_pemu.v", "assign active[g] = (nwords > (g << BAW));", "assign active[g] = (nwords >= (g << BAW));"),
    ("mailbox write ignores the slot",
        "tt_um_pemu.v", "mbx_r[8*mbx_idx_v[2*i +: 2] +: 8] <= mbx_data_v[8*i +: 8];", "mbx_r[0 +: 8] <= mbx_data_v[8*i +: 8];"),
    ("halted status ignores idle cores",
        "tt_um_pemu.v", "wire all_halted = &(halted_v | ~active);", "wire all_halted = &halted_v;"),
    ("core banks overlap",
        "prog_mem.v", "assign rdata[16*g +: 16] = mem[(g << BAW) + a];", "assign rdata[16*g +: 16] = mem[(g << (BAW-1)) + a];"),
]


ALL_MUTANTS = [("core", m) for m in CORE_MUTANTS] + [("system", m) for m in LOADER_MUTANTS]


def worker(index):
    """Run in a fresh process: build mutant `index` in a temp copy and try to catch it."""
    kind, (name, fname, old, new) = ALL_MUTANTS[index]
    tmp = tempfile.mkdtemp(prefix="pemu_mutant_")
    try:
        shutil.copytree(SRC, os.path.join(tmp, "src"))
        path = os.path.join(tmp, "src", fname)
        text = open(path).read()
        assert old in text, f"mutation target not found: {name}"
        open(path, "w").write(text.replace(old, new, 1))
        os.environ["PEMU_SRC"] = os.path.join(tmp, "src")      # the suites read these at import time
        os.environ["PEMU_BUILD"] = os.path.join(tmp, "build")
        sys.path.insert(0, HERE)
        import contextlib
        import io
        import lockstep
        import test_top
        steps = [("lockstep directed", lockstep.directed),
                 ("system level", lambda: test_top.main(fuzz_count=20, multi_count=25)),
                 ("lockstep random", lambda: lockstep.fuzz(150, 1))]
        for label, step in steps:
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    step()
            except (AssertionError, subprocess.CalledProcessError, Exception) as e:   # a crash also counts as caught
                print(f"caught  {name:38s} [{label}] {str(e).split(': ', 1)[-1][:50]}")
                return 0
        print(f"MISSED  {name}")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        sys.exit(worker(int(sys.argv[sys.argv.index("--worker") + 1])))
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
    log = sys.argv[sys.argv.index("--log") + 1] if "--log" in sys.argv else None
    done = {}
    if log and "--resume" in sys.argv and os.path.exists(log):      # results of an earlier, interrupted run
        for line in open(log):
            if line.startswith(("caught", "MISSED")):
                done[line[8:46].strip()] = line.rstrip("\n")
    jobs = [i for i, (_, m) in enumerate(ALL_MUTANTS) if only.lower() in m[0].lower()]
    results = {}
    for i in jobs:
        name = ALL_MUTANTS[i][1][0]
        if name in done:
            results[name] = done[name]
            continue
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--worker", str(i)],
                           capture_output=True, text=True)
        lines = [l for l in (r.stdout + r.stderr).splitlines() if l.startswith(("caught", "MISSED"))]
        results[name] = lines[-1] if lines else f"?? no result for '{name}': " + (r.stderr.strip().splitlines() or ["no output"])[-1][:80]
        print(results[name], flush=True)
        if log:
            with open(log, "a") as f:
                f.write(results[name] + "\n")
    missed = [n for n, line in results.items() if not line.startswith("caught")]
    print(f"\n{len(jobs) - len(missed)}/{len(jobs)} injected bugs caught" + (f"; NOT caught: {missed}" if missed else ""))
    sys.exit(1 if missed else 0)
