"""Static cycle-budget checker for pemu programs.

Because every instruction takes a known number of cycles, the timing of a program
that makes no input-dependent decisions can be worked out exactly, for ALL possible
input values at once. This tool does that, and checks timing claims that are written
in the program itself as comments starting with ';@'.

How it works: it executes the program once with every input held at 0, and tracks
which values depend on an input ("taint"). The run is a proof for all inputs as long as
no branch, loop count or wait length depends on a tainted value. The first time one does,
the tool stops and says where: from that point on the program is event-driven and its
timing is relative to the outside world, so no absolute claim can be made.

Data may depend on inputs without breaking the proof (for example an SPI master that
shifts the bits it receives into a register): only decisions about *time* matter.

Directives (put them anywhere in the .asm file):

    ;@ deterministic                          timing never depends on any input
    ;@ loop LABEL N                           the instruction at LABEL is reached every N cycles
    ;@ pin P gap-multiple K [from A] [until B]    output pin P only changes at multiples of K cycles
                                                   apart (optionally between labels A and B)
    ;@ pin P high-width W1 [W2 ...] [from A] [until B]    every high pulse on pin P lasts W1, W2 ... cycles

Usage:   python3 tools/timing.py programs/uart_tx.asm
Exit status is 1 if any directive fails.
"""
import re
import sys

from asm import assemble_full
from isa import *
from model import Model

MAX_CYCLES = 400000
ALU_NAMES = {v: k for k, v in ALU_FUNCS.items()}


def analyze(words, max_cycles=MAX_CYCLES):
    """Run the program once with all inputs 0 and collect timing facts."""
    m = Model(words, mem_words=256)
    taint = [False] * 4              # does register i depend on an input?
    flag_taint = False
    crc_taint = False                # does the CRC register depend on an input?
    visits = {}                      # address -> cycles at which it executed
    pin_events = {n: [] for n in range(8)}   # per output pin: (cycle, new value, value depends on input)
    stop = None
    prev_out = 0
    cycle = 0
    while cycle < max_cycles and not m.halted:
        value_tainted = False
        if m.wait_left == 0:         # an instruction executes in this cycle
            pc, w = m.pc, m.mem[m.pc]
            visits.setdefault(pc, []).append(cycle)
            op, rd, rs = w >> 12, (w >> 10) & 3, (w >> 8) & 3
            reason = None
            if op == LDI:
                taint[rd] = False
            elif op == ALU:
                name = ALU_NAMES.get(w & 0xF, "?")
                if name == "MOV":
                    taint[rd] = taint[rs]
                elif name in ("SHRF", "SHLF"):
                    taint[rd] = taint[rd] or flag_taint
                elif name not in ("NOT", "SHL", "SHR"):
                    taint[rd] = taint[rd] or taint[rs]
            elif op == OUT:
                value_tainted = taint[rs]
            elif op == PIN and (w >> 7) & 1:
                value_tainted = taint[(w >> 4) & 3]
            elif op == IN:
                taint[rd] = True
            elif op == SAMP:
                flag_taint = True
            elif op in (BRF, BRNF) and flag_taint:
                reason = "branches on a flag that depends on an input"
            elif op == DJNZ and taint[rd]:
                reason = "loop count depends on an input"
            elif op == EXT:
                func = w & 0xF
                if func == EXT_FUNCS["WAITE"]:
                    reason = "waits for an edge on an input"
                elif func == EXT_FUNCS["GETD"]:
                    taint[rd] = True
                elif func == EXT_FUNCS["WAITR"] and taint[rs]:
                    reason = "wait length depends on an input"
                elif func in (EXT_FUNCS["BRZ"], EXT_FUNCS["BRNZ"]) and taint[rd]:
                    reason = "branches on a register that depends on an input"
                elif func == EXT_FUNCS["MGET"]:
                    taint[rd] = True                   # another core wrote it: not under this program's control
                elif func == EXT_FUNCS["CORE"]:
                    taint[rd] = False
                elif func in (EXT_FUNCS["CRCW"], EXT_FUNCS["CRCB"]):
                    crc_taint = crc_taint or taint[(w >> 4) & 3]
                elif func == EXT_FUNCS["CRCR"]:
                    taint[rd] = crc_taint
            if reason:
                stop = (cycle, pc, reason)
                break
        m.tick(0)
        changed = m.out ^ prev_out
        for n in range(8):
            if (changed >> n) & 1:
                pin_events[n].append((cycle, (m.out >> n) & 1, value_tainted))
        prev_out = m.out
        cycle += 1
    return {"halted": m.halted, "cycles": cycle, "stop": stop, "visits": visits, "pins": pin_events}


def _window(res, sym, args):
    """Parse optional 'from A' / 'until B' and return (start, end) cycle bounds, or an error string."""
    start, end = 0, float("inf")
    for key in ("from", "until"):
        if key in args:
            label = args[args.index(key) + 1]
            if label not in sym:
                return f"unknown label '{label}'"
            v = res["visits"].get(sym[label])
            if not v:
                return f"'{label}' is never reached in the analysed run"
            if key == "from":
                start = v[0]
            else:
                end = v[0]
    return start, end


def check_directive(text, res, sym):
    """Returns (ok, message) for one directive."""
    t = text.split()
    kind = t[0]
    if kind == "deterministic":
        if res["stop"]:
            c, pc, why = res["stop"]
            return False, f"timing depends on an input at address {pc} (cycle {c}): it {why}"
        if not res["halted"]:
            return False, f"no HALT reached within {res['cycles']} cycles"
        return True, f"timing is independent of every input; runs {res['cycles']} cycles to HALT"
    if kind == "loop":
        label, n = t[1], int(t[2])
        if label not in sym:
            return False, f"unknown label '{label}'"
        v = res["visits"].get(sym[label], [])
        if len(v) < 2:
            why = f" (analysis stopped: {res['stop'][2]})" if res["stop"] else ""
            return False, f"'{label}' is reached only {len(v)} time(s){why}"
        gaps = sorted({b - a for a, b in zip(v, v[1:])})
        if gaps == [n]:
            return True, f"'{label}' is reached every {n} cycles, {len(v)} times in a row"
        return False, f"'{label}' is reached every {gaps} cycles, expected {n}"
    if kind == "pin":
        pin, what = int(t[1]), t[2]
        win = _window(res, sym, t)
        if isinstance(win, str):
            return False, win
        start, end = win
        ev = [e for e in res["pins"][pin] if start <= e[0] < end]
        if what == "gap-multiple":
            k = int(t[3])
            cycles = [e[0] for e in ev]
            if len(cycles) < 2:
                return False, f"pin {pin} changes only {len(cycles)} time(s) in the window"
            gaps = [b - a for a, b in zip(cycles, cycles[1:])]
            bad = [g for g in gaps if g % k]
            if bad:
                return False, f"pin {pin} has gaps {sorted(set(bad))} that are not multiples of {k}"
            return True, f"pin {pin}: all {len(cycles)} changes are on a {k}-cycle grid"
        if what == "high-width":
            widths_ok = {int(x) for x in t[3:] if x.isdigit()}
            pulses, rise = [], None
            for cyc, val, _ in ev:
                if val and rise is None:
                    rise = cyc
                elif not val and rise is not None:
                    pulses.append(cyc - rise)
                    rise = None
            if not pulses:
                return False, f"pin {pin} has no complete high pulse in the window"
            bad = sorted({p for p in pulses if p not in widths_ok})
            if bad:
                return False, f"pin {pin} has high pulses of {bad} cycles, allowed {sorted(widths_ok)}"
            seen = sorted(set(pulses))
            return True, f"pin {pin}: {len(pulses)} high pulses, widths {seen} (allowed {sorted(widths_ok)})"
    return False, f"unknown directive '{text}'"


def check_text(text):
    """Analyse a program given as assembly text. Returns (ok, report lines, analysis)."""
    words, _, sym = assemble_full(text)
    res = analyze(words)
    directives = [m.group(1).strip() for m in re.finditer(r";@\s*(.+)", text)]
    lines, ok = [], True
    if res["stop"]:
        c, pc, why = res["stop"]
        lines.append(f"event-driven: at address {pc} (cycle {c}) the program {why};")
        lines.append("   absolute timing is only analysed up to that point")
    elif res["halted"]:
        lines.append(f"control flow is independent of all inputs: {res['cycles']} cycles to HALT")
    else:
        lines.append(f"no HALT within {res['cycles']} cycles")
    for d in directives:
        good, msg = check_directive(d, res, sym)
        ok = ok and good
        lines.append(f"{'PASS' if good else 'FAIL'}  ;@ {d}\n        {msg}")
    if not directives:
        lines.append("(no ';@' directives in this program)")
    return ok, lines, res


def check_file(path):
    with open(path) as f:
        return check_text(f.read())


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    status = 0
    for p in sys.argv[1:]:
        ok, report, _ = check_file(p)
        print(f"== {p}")
        print("\n".join(report))
        status |= 0 if ok else 1
    sys.exit(status)
