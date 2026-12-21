"""pemu ISA v0.5 (draft) - single source of truth.

Both the assembler (asm.py) and the golden reference model (model.py) import
this file, so the two can never disagree about encodings.

16-bit instruction word:  [15:12] opcode | [11:0] operands (see ISA.md)
"""

NOP, LDI, ALU, ADDI, OUT, OUTI, PIN, IN = 0x0, 0x1, 0x2, 0x3, 0x4, 0x5, 0x6, 0x7
SAMP, WAIT, JMP, BRF, BRNF, DJNZ, EXT, HALT = 0x8, 0x9, 0xA, 0xB, 0xC, 0xD, 0xE, 0xF

# ALU function codes (low 4 bits of an ALU instruction)
ALU_FUNCS = {
    "MOV": 0,   # rd = rs
    "ADD": 1,   # rd = rd + rs
    "SUB": 2,   # rd = rd - rs
    "AND": 3,
    "OR": 4,
    "XOR": 5,
    "NOT": 6,   # rd = ~rd              (unary)
    "SHL": 7,   # rd = rd << 1          (unary, shifts in 0)
    "SHR": 8,   # rd = rd >> 1          (unary, shifts in 0)
    "SHRF": 9,  # rd = {F, rd[7:1]}     (unary, shifts the F flag in at the top)
    "SHLF": 10, # rd = {rd[6:0], F}     (unary, shifts the F flag in at the bottom)
}
UNARY = {"NOT", "SHL", "SHR", "SHRF", "SHLF"}

DATA_BITS = 8
MASK = 0xFF

# EXT opcode (0xE): extended instructions, function code in bits 3:0
EXT_FUNCS = {
    "WAITE": 0,  # stall until an edge on input pin n; capture time since previous capture
    "GETD": 1,   # rd = low or high byte of the captured time D
    "WAITR": 2,  # wait exactly R[rs] cycles (0 means 256)
    "PULL": 3,   # drive aux pin n low (open-drain pull-down)
    "FREE": 4,   # release aux pin n (high-impedance; an external pull-up brings it high)
    "ODH": 5,    # aux pin n: pull low if rs[7] == 0, release if rs[7] == 1
}
AUX_PINS = 3        # aux pins 0..2 = uio[3], uio[6], uio[7]
EDGE_MODES = {"RISE": 0, "FALL": 1, "ANY": 2}
BYTE_SEL = {"LO": 0, "HI": 1}
