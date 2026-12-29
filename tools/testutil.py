"""Helpers shared by the test suites."""


def crc16_reference(data, poly=0xA001, init=0xFFFF):
    """Plain reflected (LSB-first) CRC, written independently of the model."""
    crc = init
    for byte in data:
        for i in range(8):
            fb = (crc & 1) ^ ((byte >> i) & 1)
            crc = (crc >> 1) ^ (poly if fb else 0)
    return crc


def crc_program(data, poly=0xA001, init=0xFFFF):
    """Assembly that loads the CRC unit, shifts every bit of `data` through it and reads the result into r2 (low), r3 (high)."""
    src = [f"ldi r0, {init & 0xFF}\ncrcw clo, r0\nldi r0, {init >> 8}\ncrcw chi, r0",
           f"ldi r0, {poly & 0xFF}\ncrcw plo, r0\nldi r0, {poly >> 8}\ncrcw phi, r0"]
    for k, byte in enumerate(data):
        src.append(f"ldi r0, {byte}\nldi r1, 8\nb{k}: crcb r0\nshr r0\ndjnz r1, b{k}")
    src.append("crcr r2, lo\ncrcr r3, hi\nhalt")
    return "\n".join(src)
