# SPDX-FileCopyrightText: © 2026 pemu authors
# SPDX-License-Identifier: Apache-2.0
#
# Tests for pemu. Every test loads a program through the SPI loader pins
# (uio[2:0]), exactly as the outside world would, then checks the chip's pins.
# The programs come from ../programs and are assembled by ../tools/asm.py, so
# the demo programs in the repository are what is being tested.

import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
from asm import assemble  # noqa: E402

CS_HIGH = 0b100          # uio_in: CS_N high, SCK low, MOSI low


def program(name):
    with open(os.path.join(HERE, "..", "programs", name)) as f:
        return assemble(f.read())[0]


async def start(dut, ui_idle=1):
    """Clock, reset, and leave the loader idle (CS_N high)."""
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())   # 50 MHz
    dut.ena.value = 1
    dut.ui_in.value = ui_idle
    dut.uio_in.value = CS_HIGH
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 3)


async def load(dut, words, stray_bits=0):
    """Send a program: CS_N low, 16-bit words MSB first (SCK = clk/8), CS_N high."""
    dut.uio_in.value = 0
    await ClockCycles(dut.clk, 4)
    for w in words:
        for i in range(15, -1, -1):
            bit = (w >> i) & 1
            dut.uio_in.value = bit << 1               # data stable, SCK low
            await ClockCycles(dut.clk, 4)
            dut.uio_in.value = (bit << 1) | 1         # SCK rising edge
            await ClockCycles(dut.clk, 4)
    for _ in range(stray_bits):                       # an incomplete word: must be ignored
        dut.uio_in.value = 0b010
        await ClockCycles(dut.clk, 4)
        dut.uio_in.value = 0b011
        await ClockCycles(dut.clk, 4)
    dut.uio_in.value = 0
    await ClockCycles(dut.clk, 4)
    dut.uio_in.value = CS_HIGH


async def run(dut, cycles, wave=None):
    """Run for `cycles` clocks, driving ui_in from wave(c); return uo_out per cycle."""
    outs = []
    for c in range(cycles):
        if wave is not None:
            dut.ui_in.value = wave(c)
        await ClockCycles(dut.clk, 1)
        outs.append(int(dut.uo_out.value))
    return outs


def halted(dut):
    return (int(dut.uio_out.value) >> 5) & 1


def decode_uart(pin_samples, bitw):
    """Decode one 8N1 byte (LSB first). Every bit must be held exactly `bitw` cycles."""
    start = next(i for i in range(1, len(pin_samples))
                 if pin_samples[i - 1] == 1 and pin_samples[i] == 0)
    for k in range(10):
        window = pin_samples[start + bitw * k: start + bitw * (k + 1)]
        assert len(window) == bitw and len(set(window)) == 1, f"bit {k} is not held for {bitw} cycles"
    bits = [pin_samples[start + bitw * k + bitw // 2] for k in range(10)]
    assert bits[0] == 0, "start bit must be 0"
    assert bits[9] == 1, "stop bit must be 1"
    return sum(bits[1 + i] << i for i in range(8))


def uart_frame(byte, bitw, start):
    bits = [0] + [(byte >> i) & 1 for i in range(8)] + [1]

    def wave(c):
        if c < start:
            return 1
        k = (c - start) // bitw
        return bits[k] if k < len(bits) else 1
    return wave


@cocotb.test()
async def test_uart_tx(dut):
    """uart_tx.asm sends 'A' on uo_out[0], exactly 16 cycles per bit."""
    await start(dut)
    await load(dut, program("uart_tx.asm"))
    outs = await run(dut, 260)
    assert decode_uart([o & 1 for o in outs], 16) == 0x41
    assert halted(dut) == 1


@cocotb.test()
async def test_uart_rx(dut):
    """uart_rx.asm receives bytes on ui_in[0] and shows them on uo_out."""
    words = program("uart_rx.asm")
    for byte, offset in ((0xA5, 30), (0x41, 37)):
        await start(dut)
        await load(dut, words)
        outs = await run(dut, offset + 10 * 16 + 40, uart_frame(byte, 16, offset))
        assert outs[-1] == byte, f"sent {byte:#x}, received {outs[-1]:#x}"
        assert halted(dut) == 1


@cocotb.test()
async def test_autobaud(dut):
    """autobaud_tx.asm measures a calibration pulse, then sends at the measured rate."""
    words = program("autobaud_tx.asm")
    for width in (24, 50):
        await start(dut)
        await load(dut, words)
        wave = lambda c, w=width: 0 if 20 <= c < 20 + w else 1
        outs = await run(dut, 20 + width + 10 * width + 40, wave)
        assert decode_uart([o & 1 for o in outs], width) == 0x41, f"bit time {width}"


@cocotb.test()
async def test_reload(dut):
    """Loading a new program replaces the old one, and stray clock bits are ignored."""
    await start(dut, ui_idle=0)
    await load(dut, assemble("outi 0xFF\nhalt")[0], stray_bits=5)
    await run(dut, 30)
    assert int(dut.uo_out.value) == 0xFF and halted(dut) == 1
    await load(dut, assemble("outi 0x5A\nhalt")[0])
    await run(dut, 30)
    assert int(dut.uo_out.value) == 0x5A and halted(dut) == 1
