"""Cycle-accurate golden model of pemu.

One call to tick() = one clock cycle.  The Verilog design must match this
model cycle for cycle: same `out` value after every tick.  That is the core
of the verification plan.

Timing rules (see ISA.md):
  * every instruction takes exactly 1 cycle, except WAIT k which takes k
  * taken branches cost nothing extra
  * pin outputs change at the end of the cycle in which the instruction runs
  * inputs go through a 2-flop synchronizer: a value applied during cycle c
    is first visible to an instruction in cycle c+2
  * WAITE stalls until the requested edge is visible; on that cycle the edge
    timer captures D = cycles since the previous capture (saturating at 0xFFFF)
"""
from isa import *


class ModelError(Exception):
    pass


class Model:
    def __init__(self, program, mem_words=64):
        if len(program) > mem_words:
            raise ModelError(f"program has {len(program)} words, memory holds {mem_words}")
        self.n = mem_words
        self.mem = list(program) + [NOP << 12] * (mem_words - len(program))
        self.regs = [0, 0, 0, 0]
        self.f = 0
        self.pc = 0
        self.out = 0
        self.sync = [0, 0]  # sync[1] is what instructions see
        self.wait_left = 0
        self.halted = False
        self.cycle = 0
        self.aux_sync = [0, 0]   # synchronizer for the 3 aux (open-drain bus) inputs
        self.aux_oe = 0          # bit n = 1: aux pin n is pulled low
        # edge timer
        self.prev_seen = 0   # synchronized input one cycle ago
        self.since = 0       # cycles since previous capture (saturating)
        self.d = 0           # last captured interval (saturates at 0xFFFF)
        self.captured = False
        self.aux_seen = 0

    def tick(self, pins_in=0, aux_in=None):
        """One clock cycle. pins_in may carry the aux inputs in bits 10:8."""
        if aux_in is None:
            aux_in = (pins_in >> 8) & 7
        pins_in &= MASK
        seen = self.sync[1]
        self.aux_seen = self.aux_sync[1]
        self.captured = False
        if self.halted:
            pass
        elif self.wait_left > 0:
            self.wait_left -= 1
        else:
            self._exec(self.mem[self.pc], seen)
        if self.captured:   # D = cycles since the previous capture (reset counts as one)
            self.d = min(self.since + 1, 0xFFFF)
            self.since = 0
        else:
            self.since = min(self.since + 1, 0xFFFF)
        self.prev_seen = seen
        self.sync = [pins_in & MASK, self.sync[0]]
        self.aux_sync = [aux_in & 7, self.aux_sync[0]]
        self.cycle += 1
        return self.out

    def run(self, max_cycles=10000, inputs=None, pad_after_halt=0):
        """Run until HALT (or max_cycles). Returns trace: out value after each cycle."""
        trace = []
        while len(trace) < max_cycles and not self.halted:
            trace.append(self.tick(inputs(self.cycle) if inputs else 0))
        for _ in range(pad_after_halt):
            trace.append(self.tick(inputs(self.cycle) if inputs else 0))
        return trace

    def _exec(self, w, seen):
        op, rd, rs, imm = w >> 12, (w >> 10) & 3, (w >> 8) & 3, w & MASK
        R = self.regs
        npc = (self.pc + 1) % self.n
        if op == NOP:
            pass
        elif op == LDI:
            R[rd] = imm
        elif op == ADDI:
            R[rd] = (R[rd] + imm) & MASK
        elif op == ALU:
            func = w & 0xF
            a, b = R[rd], R[rs]
            R[rd] = {
                0: b,
                1: a + b,
                2: a - b,
                3: a & b,
                4: a | b,
                5: a ^ b,
                6: ~a,
                7: a << 1,
                8: a >> 1,
                9: (self.f << 7) | (a >> 1),
                10: (a << 1) | self.f,
            }[func] & MASK if func in range(11) else self._bad(w)
        elif op == OUT:
            self.out = R[rs]
        elif op == OUTI:
            self.out = imm
        elif op == PIN:
            n = (w >> 8) & 7
            if (w >> 7) & 1:  # PUT / PUTH n, rs
                v = R[(w >> 4) & 3]
                bit = (v >> 7) & 1 if (w >> 3) & 1 else v & 1
            else:             # SETP / CLRP
                bit = (w >> 6) & 1
            self.out = (self.out & ~(1 << n)) | (bit << n)
        elif op == IN:
            R[rd] = seen
        elif op == SAMP:
            n = (w >> 8) & 7
            if (w >> 7) & 1:      # SAMPA: aux pin
                self.f = (self.aux_seen >> n) & 1
            else:
                self.f = (seen >> n) & 1
        elif op == WAIT:
            self.wait_left = (imm if imm else 256) - 1
        elif op == JMP:
            npc = self._target(imm)
        elif op == BRF:
            if self.f:
                npc = self._target(imm)
        elif op == BRNF:
            if not self.f:
                npc = self._target(imm)
        elif op == DJNZ:
            R[rd] = (R[rd] - 1) & MASK
            if R[rd] != 0:
                npc = self._target(imm)
        elif op == EXT:
            func = w & 0xF
            if func == EXT_FUNCS["WAITE"]:
                if self._edge(seen, (w >> 8) & 7, (w >> 4) & 3):
                    self.captured = True
                else:
                    npc = self.pc  # keep waiting
            elif func == EXT_FUNCS["GETD"]:
                R[rd] = (self.d >> 8) if (w >> 4) & 1 else (self.d & MASK)
            elif func == EXT_FUNCS["WAITR"]:
                self.wait_left = (R[rs] if R[rs] else 256) - 1
            elif func == EXT_FUNCS["PULL"]:
                self.aux_oe = (self.aux_oe | (1 << ((w >> 8) & 7))) & 7
            elif func == EXT_FUNCS["FREE"]:
                self.aux_oe = self.aux_oe & ~(1 << ((w >> 8) & 7)) & 7
            elif func == EXT_FUNCS["ODH"]:
                n = (w >> 8) & 7
                if (R[(w >> 4) & 3] >> 7) & 1:
                    self.aux_oe = self.aux_oe & ~(1 << n) & 7
                else:
                    self.aux_oe = (self.aux_oe | (1 << n)) & 7
            else:
                self._bad(w)
        elif op == HALT:
            self.halted = True
            npc = self.pc
        else:
            self._bad(w)
        self.pc = npc

    def _edge(self, seen, n, mode):
        a, b = (self.prev_seen >> n) & 1, (seen >> n) & 1
        if mode == 0:
            return a == 0 and b == 1
        if mode == 1:
            return a == 1 and b == 0
        if mode == 2:
            return a != b
        raise ModelError(f"illegal edge mode {mode}")

    def _target(self, a):
        if a >= self.n:
            raise ModelError(f"branch target {a} outside program memory ({self.n} words)")
        return a

    def _bad(self, w):
        raise ModelError(f"illegal instruction {w:04x} at pc={self.pc}")
