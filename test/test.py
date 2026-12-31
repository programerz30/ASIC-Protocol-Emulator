# SPDX-FileCopyrightText: © 2026 pemu authors
# SPDX-License-Identifier: Apache-2.0
#
# Tests for pemu. Every test loads a program through the SPI loader pins
# (uio[2:0]), exactly as the outside world would, then checks the chip's pins.
# The programs come from ../programs and are assembled by ../tools/asm.py, so
# the demo programs in the repository are what is being tested.

import os
import sys
from types import SimpleNamespace

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
from asm import assemble  # noqa: E402
from pack import pack  # noqa: E402
from slaves import I2cSlave, SpiMaster, SpiSlave, ps2_stimulus  # noqa: E402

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


@cocotb.test()
async def test_spi_master(dut):
    """spi_master.asm talks to a behavioural SPI slave: both bytes must arrive intact."""
    for slave_byte in (0xA5, 0x3C):
        await start(dut, ui_idle=0)
        await load(dut, program("spi_master.asm"))
        slave, pins = SpiSlave(slave_byte), 0
        for _ in range(300):
            dut.ui_in.value = pins                    # MISO comes back on ui_in[0]
            await ClockCycles(dut.clk, 1)
            pins = slave.step(int(dut.uo_out.value))
        assert slave.frame_rx == 0x9F, f"slave received {slave.frame_rx}"
        assert int(dut.uo_out.value) == slave_byte and halted(dut) == 1


@cocotb.test()
async def test_i2c_master(dut):
    """i2c_master.asm on the real uio pins: the chip only pulls SDA/SCL low (uio_oe), and the
    test plays the external pull-ups and an I2C slave."""
    for addr, marker in ((0x50, 0xAA), (0x51, 0xEE)):
        await start(dut, ui_idle=0)
        await load(dut, program("i2c_master.asm"))
        slave, sda, scl = I2cSlave(addr), 1, 1
        for _ in range(1200):
            dut.uio_in.value = CS_HIGH | (sda << 3) | (scl << 6) | (1 << 7)
            await ClockCycles(dut.clk, 1)
            oe = int(dut.uio_oe.value)
            sda, scl = slave.step((oe >> 3) & 1, (oe >> 6) & 1)    # a pin is pulled low when its output enable is on
        assert int(dut.uo_out.value) == marker and halted(dut) == 1
        if addr == 0x50:
            assert slave.addr_bytes == [0xA0] and slave.received == [0x3C]
            assert (slave.starts, slave.stops) == (1, 1)


@cocotb.test()
async def test_ws2812(dut):
    """ws2812.asm drives one LED: green A5, red 3C, blue 81, 0.4/0.8 us high pulses at 50 MHz."""
    await start(dut, ui_idle=0)
    await load(dut, program("ws2812.asm"))
    outs = await run(dut, 4600)
    bits = [o & 1 for o in outs]
    rises = [i for i in range(1, len(bits)) if bits[i - 1] == 0 and bits[i] == 1]
    falls = [i for i in range(1, len(bits)) if bits[i - 1] == 1 and bits[i] == 0]
    widths = [f - r for r, f in zip(rises, falls)]
    assert len(widths) == 24 and set(widths) == {20, 40}
    value = [1 if w > 30 else 0 for w in widths]
    data = [int("".join(map(str, value[i:i + 8])), 2) for i in range(0, 24, 8)]
    assert data == [0xA5, 0x3C, 0x81]
    assert halted(dut) == 1


@cocotb.test()
async def test_spi_slave(dut):
    """spi_slave.asm answers a scripted SPI master on the real pins: the chip is the device."""
    for sent in (0x3C, 0x81):
        await start(dut, ui_idle=0b100)
        await load(dut, program("spi_slave.asm"))
        master, pins = SpiMaster(sent), SpiMaster.initial
        for _ in range(400):
            dut.ui_in.value = pins                    # SCK, MOSI, CS_N from the master
            await ClockCycles(dut.clk, 1)
            pins = master.drive(SimpleNamespace(out=int(dut.uo_out.value)))
        assert master.rx == 0xA5, f"master received {master.rx:#x}"
        assert int(dut.uo_out.value) == sent and halted(dut) == 1


@cocotb.test()
async def test_two_cores(dut):
    """Two cores at once: core 0 sends 'A' on pin 0 at 16 cycles/bit, core 1 sends 'Z' on pin 1 at 24 cycles/bit."""
    await start(dut, ui_idle=0)
    await load(dut, pack([program("multi_core0.asm"), program("multi_core1.asm")]))
    outs = await run(dut, 700)
    assert decode_uart([o & 1 for o in outs], 16) == 0x41
    assert decode_uart([(o >> 1) & 1 for o in outs], 24) == 0x5A
    assert halted(dut) == 1


@cocotb.test()
async def test_three_cores(dut):
    """All three 128-word banks run, and core 2 can own output pin 2."""
    programs = [
        assemble("outi 0x01\nhalt")[0],
        assemble("claim 0x02\nouti 0x02\nhalt")[0],
        assemble("claim 0x04\nouti 0x04\nhalt")[0],
    ]
    await start(dut, ui_idle=0)
    await load(dut, pack(programs))
    outs = await run(dut, 40)
    assert outs[-1] == 0x07
    assert halted(dut) == 1


@cocotb.test()
async def test_ps2_host(dut):
    """ps2_host.asm receives keyboard frames (clock and data driven by the 'keyboard'): scan codes appear on uo_out."""
    await start(dut, ui_idle=0b11)
    await load(dut, program("ps2_host.asm"))
    stim = ps2_stimulus([0x1C, 0xF0, 0x5A])
    outs = await run(dut, len(stim) + 60, lambda c: stim[c] if c < len(stim) else 0b11)
    seen = [o for i, o in enumerate(outs) if i == 0 or o != outs[i - 1]]
    assert [o for o in seen if o != 0] == [0x1C, 0xF0, 0x5A]
