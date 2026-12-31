"""Assembler for pemu.  Usage:  python3 tools/asm.py programs/prog.asm [-o prog.hex]

Syntax:
    label:                  ; labels end with ':'
    .equ NAME expr          ; constants (expr may use + and -)
    ldi r0, 0x41            ; registers r0..r3, numbers: 12, 0x1F, 0b101
    wait BITW-3             ; symbols and +/- work in operands
    ; or # starts a comment
"""
import re
import sys

from isa import *


class AsmError(Exception):
    pass


def evaluate(expr, sym, ln):
    expr = expr.replace(" ", "")
    toks = re.findall(r"0x[0-9a-fA-F]+|0b[01]+|\d+|[A-Za-z_]\w*|[+-]", expr)
    if not toks or "".join(toks) != expr:
        raise AsmError(f"line {ln}: bad expression '{expr}'")
    total, sign, prev_value = 0, 1, False
    for t in toks:
        if t in ("+", "-"):
            if prev_value:
                sign = 1 if t == "+" else -1
                prev_value = False
            elif t == "-":
                sign = -sign
            continue
        if t[0].isdigit():
            v = int(t, 0)
        elif t in sym:
            v = sym[t]
        else:
            raise AsmError(f"line {ln}: unknown symbol '{t}'")
        total += sign * v
        sign, prev_value = 1, True
    if not prev_value:
        raise AsmError(f"line {ln}: expression ends with an operator: '{expr}'")
    return total


def reg(tok, ln):
    m = re.fullmatch(r"[rR]([0-3])", tok.strip())
    if not m:
        raise AsmError(f"line {ln}: expected register r0-r3, got '{tok}'")
    return int(m.group(1))


def keyword(tok, table, what, ln):
    t = tok.strip().upper()
    if t not in table:
        raise AsmError(f"line {ln}: {what} must be one of "
                       f"{', '.join(k.lower() for k in table)}, got '{tok}'")
    return table[t]


def encode(mn, ops, sym, ln, addr=0):
    def need(n):
        if len(ops) != n:
            raise AsmError(f"line {ln}: {mn} takes {n} operand(s), got {len(ops)}")

    def val(i, lo, hi, what):
        v = evaluate(ops[i], sym, ln)
        if not lo <= v <= hi:
            raise AsmError(f"line {ln}: {what} {v} out of range {lo}..{hi}")
        return v

    if mn == "NOP":
        need(0)
        return NOP << 12
    if mn == "HALT":
        need(0)
        return HALT << 12
    if mn == "LDI":
        need(2)
        return (LDI << 12) | (reg(ops[0], ln) << 10) | (val(1, -128, 255, "immediate") & MASK)
    if mn == "ADDI":
        need(2)
        return (ADDI << 12) | (reg(ops[0], ln) << 10) | (val(1, -128, 255, "immediate") & MASK)
    if mn in ALU_FUNCS:
        func = ALU_FUNCS[mn]
        if mn in UNARY:
            need(1)
            return (ALU << 12) | (reg(ops[0], ln) << 10) | func
        need(2)
        return (ALU << 12) | (reg(ops[0], ln) << 10) | (reg(ops[1], ln) << 8) | func
    if mn == "OUT":
        need(1)
        return (OUT << 12) | (reg(ops[0], ln) << 8)
    if mn == "OUTI":
        need(1)
        return (OUTI << 12) | (val(0, -128, 255, "immediate") & MASK)
    if mn in ("SETP", "CLRP"):
        need(1)
        n = val(0, 0, 7, "pin")
        return (PIN << 12) | (n << 8) | ((1 if mn == "SETP" else 0) << 6)
    if mn in ("PUT", "PUTH"):  # PUT n, rs : pin n = rs[0]    PUTH n, rs : pin n = rs[7]
        need(2)
        n = val(0, 0, 7, "pin")
        top = (1 << 3) if mn == "PUTH" else 0
        return (PIN << 12) | (n << 8) | (1 << 7) | (reg(ops[1], ln) << 4) | top
    if mn == "IN":
        need(1)
        return (IN << 12) | (reg(ops[0], ln) << 10)
    if mn == "SAMP":
        need(1)
        return (SAMP << 12) | (val(0, 0, 7, "pin") << 8)
    if mn == "SAMPA":  # SAMPA n : F = aux pin n (open-drain bus line)
        need(1)
        return (SAMP << 12) | (val(0, 0, AUX_PINS - 1, "aux pin") << 8) | (1 << 7)
    if mn == "WAIT":
        need(1)
        return (WAIT << 12) | (val(0, 1, 256, "wait count") & MASK)  # 256 encodes as 0
    if mn in ("JMP", "BRF", "BRNF"):
        need(1)
        op = {"JMP": JMP, "BRF": BRF, "BRNF": BRNF}[mn]
        return (op << 12) | val(0, 0, 255, "address")
    if mn == "DJNZ":
        need(2)
        return (DJNZ << 12) | (reg(ops[0], ln) << 10) | val(1, 0, 255, "address")
    if mn == "WAITE":  # WAITE n, rise|fall|any
        need(2)
        n = val(0, 0, 7, "pin")
        mode = keyword(ops[1], EDGE_MODES, "edge", ln)
        return (EXT << 12) | (n << 8) | (mode << 4) | EXT_FUNCS["WAITE"]
    if mn == "GETD":   # GETD rd, lo|hi
        need(2)
        sel = keyword(ops[1], BYTE_SEL, "byte", ln)
        return (EXT << 12) | (reg(ops[0], ln) << 10) | (sel << 4) | EXT_FUNCS["GETD"]
    if mn in ("PULL", "FREE"):  # PULL n / FREE n : aux pin n pulled low / released
        need(1)
        return (EXT << 12) | (val(0, 0, AUX_PINS - 1, "aux pin") << 8) | EXT_FUNCS[mn]
    if mn == "ODH":    # ODH n, rs : aux pin n pulled low if rs[7]==0, released if rs[7]==1
        need(2)
        return (EXT << 12) | (val(0, 0, AUX_PINS - 1, "aux pin") << 8) | (reg(ops[1], ln) << 4) | EXT_FUNCS["ODH"]
    if mn == "CLAIM":  # CLAIM imm8 : this core takes over the output pins set in the mask
        need(1)
        return (EXT << 12) | (val(0, 0, 255, "pin mask") << 4) | EXT_FUNCS["CLAIM"]
    if mn == "CLAIMA":  # CLAIMA imm3 : ... and the aux pins set in the mask
        need(1)
        return (EXT << 12) | (val(0, 0, 7, "aux pin mask") << 4) | EXT_FUNCS["CLAIMA"]
    if mn == "MPUT":   # MPUT slot, rs : mailbox slot = rs
        need(2)
        return (EXT << 12) | (val(0, 0, 3, "mailbox slot") << 8) | (reg(ops[1], ln) << 4) | EXT_FUNCS["MPUT"]
    if mn == "MGET":   # MGET rd, slot : rd = mailbox slot
        need(2)
        return (EXT << 12) | (reg(ops[0], ln) << 10) | (val(1, 0, 3, "mailbox slot") << 8) | EXT_FUNCS["MGET"]
    if mn == "CORE":   # CORE rd : rd = this core's number
        need(1)
        return (EXT << 12) | (reg(ops[0], ln) << 10) | EXT_FUNCS["CORE"]
    if mn in ("BRZ", "BRNZ"):   # BRZ rs, label : branch if rs == 0; PC-relative, -32 .. +31 words from the next instruction
        need(2)
        off = evaluate(ops[1], sym, ln) - (addr + 1)
        if not -32 <= off <= 31:
            raise AsmError(f"line {ln}: {mn} target is {off} words away; the reach is -32 .. +31")
        return (EXT << 12) | (reg(ops[0], ln) << 10) | ((off & 0x3F) << 4) | EXT_FUNCS[mn]
    if mn == "CRCW":   # CRCW clo|chi|c2|c3|plo|phi|p2|p3, rs : write a byte of the CRC register / polynomial
        need(2)
        return (EXT << 12) | (keyword(ops[0], CRC_SEL, "CRC part", ln) << 8) | (reg(ops[1], ln) << 4) | EXT_FUNCS["CRCW"]
    if mn == "CRCR":   # CRCR rd, lo|hi|b2|b3 : rd = a byte of the CRC register
        need(2)
        return (EXT << 12) | (reg(ops[0], ln) << 10) | (keyword(ops[1], CRC_BYTES, "byte", ln) << 8) | EXT_FUNCS["CRCR"]
    if mn == "CRCB":   # CRCB rs : shift bit 0 of rs into the CRC
        need(1)
        return (EXT << 12) | (reg(ops[0], ln) << 4) | EXT_FUNCS["CRCB"]
    if mn == "WAITR":  # WAITR rs
        need(1)
        return (EXT << 12) | (reg(ops[0], ln) << 8) | EXT_FUNCS["WAITR"]
    raise AsmError(f"line {ln}: unknown mnemonic '{mn}'")


def assemble(text):
    """Returns (words, listing) where listing is a list of (addr, word, source)."""
    words, listing, _ = assemble_full(text)
    return words, listing


def assemble_full(text):
    """Like assemble(), but also returns the symbol table: (words, listing, symbols)."""
    sym, items, addr = {}, [], 0
    for ln, raw in enumerate(text.splitlines(), 1):
        line = re.split(r"[;#]", raw, 1)[0].strip()
        while True:
            m = re.match(r"^([A-Za-z_]\w*)\s*:\s*(.*)$", line)
            if not m:
                break
            label, line = m.group(1), m.group(2)
            if label in sym:
                raise AsmError(f"line {ln}: duplicate label '{label}'")
            sym[label] = addr
        if not line:
            continue
        if line.lower().startswith(".equ"):
            parts = line.split(None, 2)
            if len(parts) != 3:
                raise AsmError(f"line {ln}: usage: .equ NAME expr")
            sym[parts[1]] = evaluate(parts[2], sym, ln)
            continue
        parts = line.split(None, 1)
        mn = parts[0].upper()
        ops = [o.strip() for o in parts[1].split(",")] if len(parts) > 1 else []
        items.append((ln, mn, ops, addr, raw.strip()))
        addr += 1
    words, listing = [], []
    for ln, mn, ops, a, src in items:
        w = encode(mn, ops, sym, ln, a)
        words.append(w)
        listing.append((a, w, src))
    return words, listing, sym


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    path = sys.argv[1]
    out = sys.argv[sys.argv.index("-o") + 1] if "-o" in sys.argv else None
    try:
        words, listing = assemble(open(path).read())
    except AsmError as e:
        sys.exit(f"error: {e}")
    for a, w, src in listing:
        print(f"{a:03d}  {w:04x}  {src}")
    if out:
        with open(out, "w") as f:
            f.write("\n".join(f"{w:04x}" for w in words) + "\n")
        print(f"wrote {len(words)} words to {out}")
