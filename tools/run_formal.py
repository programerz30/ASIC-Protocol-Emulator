"""Run the formal proofs of the core, and check that the proofs are not vacuous.

    python3 tools/run_formal.py              # prove the real core
    python3 tools/run_formal.py --selftest   # also inject bugs: every one must make the proof FAIL

The properties live in the `ifdef FORMAL block at the end of src/pemu_core.v. They say, for every instruction
sequence and every input, forever: reset leaves everything in its reset state and releases the open-drain pins;
HALT is final; a stall counts down by exactly one per cycle; every instruction except WAIT / WAITR takes exactly one
cycle; WAIT k takes exactly k cycles; ordinary instructions advance the pc by exactly one; output pins and
open-drain enables change only through the instructions that write them; and shared-resource strobes appear only
the cycle after CLAIM / CLAIMA / MPUT.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src", "pemu_core.v")

SCRIPT = """read_verilog -formal -D FORMAL {src}
chparam -set AW 6 pemu_core
prep -top pemu_core
memory_map
async2sync
dffunmap
sat -tempinduct -prove-asserts -set-init-zero -maxsteps 10 -verify
"""

# (name, old text, new text): each is a plausible bug that the proofs must reject
BUGS = [
    ("WAIT lasts one cycle too long",      "OP_WAIT: wait_left <= imm - 8'd1;", "OP_WAIT: wait_left <= imm;"),
    ("WAIT lasts one cycle too short",     "OP_WAIT: wait_left <= imm - 8'd1;", "OP_WAIT: wait_left <= imm - 8'd2;"),
    ("NOP takes two cycles",               "OP_NOP:  ;", "OP_NOP:  wait_left <= 8'd1;"),
    ("HALT does not freeze the pc",        "halted <= 1'b1;\n                        pc <= pc;", "halted <= 1'b1;"),
    ("CRCB also clears the output pins",   "EXT_CRCB:  crc <= crc_next;", "EXT_CRCB:  begin crc <= crc_next; pins_out <= 8'd0; end"),
    ("PULL also changes the output pins",  "EXT_PULL:  aux_oe <= aux_oe |  aux_mask;", "EXT_PULL:  begin aux_oe <= aux_oe | aux_mask; pins_out <= 8'd1; end"),
    ("reset leaves an open-drain pin pulled", "aux0 <= 3'd0; aux1 <= 3'd0; aux_oe <= 3'd0;", "aux0 <= 3'd0; aux1 <= 3'd0; aux_oe <= 3'd1;"),
    ("a stall does not count down",        "wait_left <= wait_left - 8'd1;", "wait_left <= wait_left;"),
    ("ADDI also jumps",                    "OP_ADDI: regs[rd] <= a + imm;", "OP_ADDI: begin regs[rd] <= a + imm; pc <= pc + 8'd2; end"),
    ("CLAIM strobe fires for MPUT",        "EXT_MPUT:  begin mbx_we <= 1'b1;", "EXT_MPUT:  begin claim_aux <= 3'd1; mbx_we <= 1'b1;"),
]


def prove(src_path):
    with tempfile.TemporaryDirectory() as tmp:
        ys = os.path.join(tmp, "p.ys")
        open(ys, "w").write(SCRIPT.format(src=src_path))
        r = subprocess.run(["yosys", "-q", "-l", os.path.join(tmp, "log"), ys], capture_output=True, text=True)
        log = open(os.path.join(tmp, "log")).read()
    return "Induction step proven: SUCCESS!" in log and r.returncode == 0, log


if __name__ == "__main__":
    ok, log = prove(SRC)
    n = [l for l in log.splitlines() if "$assert" in l]
    print(("PROVED   " if ok else "FAILED   ") + "all properties of src/pemu_core.v, for every instruction sequence and input"
          + (f" ({n[-1].split()[-1]} assertions)" if n and ok else ""))
    status = 0 if ok else 1
    if "--selftest" in sys.argv:
        original = open(SRC).read()
        for name, old, new in BUGS:
            assert old in original, f"bug target not found: {name}"
            with tempfile.NamedTemporaryFile("w", suffix=".v", delete=False) as f:
                f.write(original.replace(old, new, 1))
            try:
                proved, _ = prove(f.name)
            finally:
                os.unlink(f.name)
            print(f"{'ok  ' if not proved else 'BAD '} proof rejects: {name}" if not proved else f"BAD  proof still passes with the bug: {name}")
            status |= 1 if proved else 0
    sys.exit(status)
