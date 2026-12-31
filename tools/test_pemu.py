"""Run with:  python3 tools/test_pemu.py   (no extra packages needed)"""
import os

from asm import assemble
from model import Model, System
from pack import pack
import zlib

from testutil import crc16_reference, crc_program, crc32_program
from slaves import I2cSlave, SpiMaster, SpiSlave, ps2_stimulus
from timing import check_text, check_file

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)           # repository root


def run(src, inputs=None, max_cycles=5000, pad=0):
    words, _ = assemble(src)
    m = Model(words)
    return m, m.run(max_cycles, inputs, pad_after_halt=pad)


def test_wait_is_exact():
    # setp runs in cycle 0; wait occupies cycles 1..10; second setp runs in cycle 11
    _, trace = run("setp 0\nwait 10\nsetp 1\nhalt")
    assert trace[0] == 0b01
    assert trace[10] == 0b01
    assert trace[11] == 0b11


def test_wait_256():
    _, trace = run("setp 0\nwait 256\nsetp 1\nhalt")
    assert trace[256] == 0b01
    assert trace[257] == 0b11


def test_djnz_loop():
    m, _ = run("ldi r0, 5\nldi r1, 0\nloop: addi r1, 2\ndjnz r0, loop\nout r1\nhalt")
    assert m.out == 10


def test_input_goes_through_2_flop_synchronizer():
    # input pin 0 rises during cycle 0; an instruction may first see it in cycle 2
    _, trace = run("samp 0\nbrf yes\nouti 1\nhalt\nyes: outi 2\nhalt",
                   inputs=lambda c: 1)
    assert trace[-1] == 1          # samp ran in cycle 0 -> still saw 0
    _, trace = run("nop\nnop\nsamp 0\nbrf yes\nouti 1\nhalt\nyes: outi 2\nhalt",
                   inputs=lambda c: 1)
    assert trace[-1] == 2          # samp ran in cycle 2 -> sees 1


def test_shrf_shifts_flag_into_msb():
    m, _ = run("wait 2\nsamp 0\nldi r0, 0\nshrf r0\nout r0\nhalt", inputs=lambda c: 1)
    assert m.out == 0x80


def decode_uart(trace, pin, bitw):
    """Decode one 8N1 byte from a pin trace. Returns the byte, or raises."""
    bits = [(v >> pin) & 1 for v in trace]
    start = next(i for i in range(1, len(bits)) if bits[i - 1] == 1 and bits[i] == 0)
    sample = lambda k: bits[start + bitw * k + bitw // 2]
    assert sample(0) == 0, "start bit must be 0"
    byte = sum(sample(1 + i) << i for i in range(8))
    assert sample(9) == 1, "stop bit must be 1"
    # exactness: every bit must be held for exactly bitw cycles
    for k in range(10):
        window = bits[start + bitw * k: start + bitw * (k + 1)]
        assert len(set(window)) == 1, f"bit {k} is not stable for {bitw} cycles"
    return byte


def test_uart_tx():
    src = open(os.path.join(ROOT, "programs", "uart_tx.asm")).read()
    _, trace = run(src, pad=4)
    assert decode_uart(trace, pin=0, bitw=16) == 0x41


def test_waite_rise_fall_any():
    # input pin 0: low until cycle 10, high from 10 to 30, low after
    wave = lambda c: 1 if 10 <= c < 30 else 0
    m, _ = run("waite 0, rise\ngetd r0, lo\nhalt", inputs=wave)
    assert m.d == 13                 # rise seen in cycle 12; reset counts as a capture in cycle -1
    m, _ = run("waite 0, fall\nhalt", inputs=wave)
    assert m.cycle == 34             # fall applied at 30, seen in cycle 32, halt runs in cycle 33
    m, _ = run("waite 0, any\nwaite 0, any\nhalt", inputs=wave)
    assert m.d == 20                 # rise seen at 12, fall seen at 32 -> 20 cycles apart


def test_edge_before_instruction_is_missed():
    # the rise is seen at cycle 12; the program only starts waiting at cycle 16
    wave = lambda c: 1 if c >= 10 else 0
    m, _ = run("wait 16\nwaite 0, rise\nhalt", inputs=wave, max_cycles=300)
    assert not m.halted              # no later rising edge, so it waits forever


def test_getd_bytes_and_saturation():
    wave = lambda c: 1 if (10 <= c < 100 or c >= 410) else 0
    m, _ = run("waite 0, rise\nwaite 0, rise\ngetd r0, lo\ngetd r1, hi\nhalt",
               inputs=wave, max_cycles=1000)
    assert (m.regs[1] << 8 | m.regs[0]) == 400
    wave = lambda c: 1 if (10 <= c < 100 or c >= 70010) else 0
    m, _ = run("waite 0, rise\nwaite 0, rise\ngetd r0, lo\ngetd r1, hi\nhalt",
               inputs=wave, max_cycles=80000)
    assert (m.regs[1] << 8 | m.regs[0]) == 0xFFFF


def test_waitr_exact():
    _, trace = run("ldi r0, 5\nsetp 0\nwaitr r0\nsetp 1\nhalt")
    assert trace[1] == 0b01 and trace[6] == 0b01 and trace[7] == 0b11
    _, trace = run("ldi r0, 0\nsetp 0\nwaitr r0\nsetp 1\nhalt")
    assert trace[257] == 0b01 and trace[258] == 0b11


def test_autobaud_tx():
    # calibration pulse: low for exactly 24 cycles. TX must then run at 24 cycles/bit.
    pulse = lambda c: 0 if 20 <= c < 44 else 1
    src = open(os.path.join(ROOT, "programs", "autobaud_tx.asm")).read()
    m, trace = run(src, inputs=pulse, pad=4)
    assert m.d == 24
    assert decode_uart(trace, pin=0, bitw=24) == 0x41
    # a different, slower rate with the SAME program
    pulse = lambda c: 0 if 20 <= c < 70 else 1
    m, trace = run(src, inputs=pulse, pad=4)
    assert m.d == 50
    assert decode_uart(trace, pin=0, bitw=50) == 0x41


def uart_frame(byte, bitw, start):
    """Input waveform: idle high, one 8N1 frame (LSB first) starting at cycle `start`."""
    bits = [0] + [(byte >> i) & 1 for i in range(8)] + [1]
    def wave(c):
        if c < start:
            return 1
        k = (c - start) // bitw
        return bits[k] if k < len(bits) else 1
    return wave


def test_uart_rx():
    src = open(os.path.join(ROOT, "programs", "uart_rx.asm")).read()
    for byte in (0x41, 0x00, 0xFF, 0xA5, 0x5A, 0x80, 0x01):
        for start in (30, 31, 37, 40):        # different alignments against the 2-cycle poll
            m, _ = run(src, inputs=uart_frame(byte, 16, start), max_cycles=2000)
            assert m.halted and m.out == byte, f"sent {byte:#x} (start {start}), got {m.out:#x}"


def test_uart_loopback():
    """The TX program's output pin, fed into the RX program, gives the byte back."""
    tx_src = open(os.path.join(ROOT, "programs", "uart_tx.asm")).read()
    _, tx_trace = run(tx_src, pad=4)
    wave = lambda c: (tx_trace[c] & 1) if c < len(tx_trace) else 1
    rx_src = open(os.path.join(ROOT, "programs", "uart_rx.asm")).read()
    m, _ = run(rx_src, inputs=wave, max_cycles=2000)
    assert m.out == 0x41


def test_shlf_shifts_flag_into_bottom():
    m, _ = run("wait 2\nsamp 0\nldi r0, 0x41\nshlf r0\nhalt", inputs=lambda c: 1)
    assert m.regs[0] == 0x83                      # 0x41 << 1 | F(=1)
    m, _ = run("ldi r0, 0x41\nshlf r0\nhalt")      # F = 0
    assert m.regs[0] == 0x82


def test_puth_uses_bit7_and_put_uses_bit0():
    _, tr = run("ldi r0, 0x80\nputh 3, r0\nhalt")
    assert tr[-1] == 0b1000
    _, tr = run("ldi r0, 0x80\nput 3, r0\nhalt")
    assert tr[-1] == 0
    _, tr = run("ldi r0, 0x01\nputh 3, r0\nhalt")
    assert tr[-1] == 0
    _, tr = run("ldi r0, 0x01\nput 3, r0\nhalt")
    assert tr[-1] == 0b1000


def test_spi_master():
    """spi_master.asm against a behavioural mode-0 SPI slave: both bytes must arrive."""
    with open(os.path.join(ROOT, "programs", "spi_master.asm")) as f:
        words = assemble(f.read())[0]
    for slave_byte in (0xA5, 0x00, 0xFF, 0x3C):
        slave, m, pins = SpiSlave(slave_byte), Model(words), 0
        for _ in range(3000):
            m.tick(pins)
            pins = slave.step(m.out)
            if m.halted:
                break
        assert m.halted
        assert slave.frame_rx == 0x9F, f"slave received {slave.frame_rx}"
        assert m.out == slave_byte, f"master received {m.out:#x}"


def test_open_drain_pins():
    m, _ = run("free 0\npull 1\nldi r0, 0x80\nodh 0, r0\nldi r0, 0x7F\nodh 2, r0\nhalt")
    assert m.aux_oe == 0b110          # pin0 released (bit7=1), pin1 pulled, pin2 pulled (bit7=0)
    m, _ = run("pull 0\npull 1\nfree 0\nhalt")
    assert m.aux_oe == 0b010


def test_sampa_reads_aux_pins_through_synchronizer():
    prog = "wait 2\nsampa 1\nbrf hi\nouti 1\nhalt\nhi: outi 2\nhalt"
    m, _ = run(prog, inputs=lambda c: 0b010 << 8)       # aux pin 1 high
    assert m.out == 2
    m, _ = run(prog, inputs=lambda c: 0b101 << 8)       # aux pin 1 low
    assert m.out == 1


def test_i2c_master():
    """i2c_master.asm on an open-drain bus with a behavioural slave."""
    with open(os.path.join(ROOT, "programs", "i2c_master.asm")) as f:
        words = assemble(f.read())[0]
    slave, m, pins = I2cSlave(0x50), Model(words), I2cSlave.initial
    for _ in range(5000):
        m.tick(pins)
        pins = slave.drive(m)
        if m.halted:
            break
    assert m.halted and m.out == 0xAA
    assert (slave.starts, slave.stops) == (1, 1)
    assert slave.addr_bytes == [0xA0] and slave.received == [0x3C]
    # wrong address: the slave stays silent, the master sees a NACK
    slave, m, pins = I2cSlave(0x51), Model(words), I2cSlave.initial
    for _ in range(5000):
        m.tick(pins)
        pins = slave.drive(m)
        if m.halted:
            break
    assert m.halted and m.out == 0xEE and slave.received == []


def decode_ws2812(samples, pin=0):
    """Return (bytes, rise-to-rise gaps, final low time) of a WS2812 waveform."""
    bits = [(s >> pin) & 1 for s in samples]
    rises = [i for i in range(1, len(bits)) if bits[i - 1] == 0 and bits[i] == 1]
    falls = [i for i in range(1, len(bits)) if bits[i - 1] == 1 and bits[i] == 0]
    widths = [f - r for r, f in zip(rises, falls)]
    value = [1 if w > 30 else 0 for w in widths]
    data = [int("".join(map(str, value[i:i + 8])), 2) for i in range(0, len(value), 8)]
    return data, widths, [b - a for a, b in zip(rises, rises[1:])], len(bits) - falls[-1]


def test_ws2812():
    """The LED driver sends green, red, blue with the WS2812 timing, then latches."""
    with open(os.path.join(ROOT, "programs", "ws2812.asm")) as f:
        words = assemble(f.read())[0]
    m = Model(words)
    trace = m.run(10000)
    data, widths, gaps, low_at_end = decode_ws2812(trace)
    assert data == [0xA5, 0x3C, 0x81]                  # G, R, B
    assert set(widths) == {20, 40}                     # 0.40 us and 0.80 us at 50 MHz
    assert gaps.count(64) == 2 and set(gaps) == {62, 64}   # 1.24 us per bit; 1.28 us across the two byte boundaries
    assert low_at_end > 2500                           # more than 50 us of reset/latch


def test_spi_slave():
    """spi_slave.asm answers a behavioural SPI master: both bytes must arrive."""
    with open(os.path.join(ROOT, "programs", "spi_slave.asm")) as f:
        words = assemble(f.read())[0]
    for sent in (0x3C, 0x00, 0xFF, 0x81):
        master, m, pins = SpiMaster(sent), Model(words), SpiMaster.initial
        for _ in range(1000):
            m.tick(pins)
            pins = master.drive(m)
            if m.halted:
                break
        assert m.halted
        assert m.out == sent, f"slave received {m.out:#x}"
        assert master.rx == 0xA5, f"master received {master.rx:#x}"


def test_timing_checker_proves_the_demo_programs():
    for name in ("uart_tx.asm", "spi_master.asm", "ws2812.asm", "multi_core0.asm"):
        ok, report, _ = check_file(os.path.join(ROOT, "programs", name))
        assert ok, name + "\n" + "\n".join(report)


def test_timing_checker_catches_wrong_timing():
    with open(os.path.join(ROOT, "programs", "uart_tx.asm")) as f:
        src = f.read()
    ok, report, _ = check_text(src.replace("wait BITW-3", "wait BITW-2"))     # one cycle too slow
    assert not ok and any("FAIL" in line and "loop bitloop 16" in line for line in report)
    ok, report, _ = check_text(src.replace("wait BITW-1      ; 1 (clrp)", "wait BITW        ; 1 (clrp)"))   # start bit one cycle long
    assert not ok and any("FAIL" in line and "gap-multiple" in line for line in report)


def test_timing_checker_flags_input_dependent_control():
    for name, why in (("uart_rx.asm", "flag"), ("autobaud_tx.asm", "edge"), ("spi_slave.asm", "edge")):
        _, report, res = check_file(os.path.join(ROOT, "programs", name))
        assert res["stop"] is not None and why in res["stop"][2], name


def test_branch_on_zero():
    m, _ = run("ldi r0, 3\nldi r1, 0\nloop: addi r1, 1\naddi r0, -1\nbrnz r0, loop\nhalt")
    assert m.regs[1] == 3 and m.regs[0] == 0
    m, _ = run("ldi r0, 0\nbrz r0, yes\nouti 1\nhalt\nyes: outi 2\nhalt")
    assert m.out == 2
    m, _ = run("ldi r0, 5\nbrz r0, yes\nouti 1\nhalt\nyes: outi 2\nhalt")
    assert m.out == 1


def test_crc_unit():
    # published check value: CRC-16/USB of "123456789" is 0xB4C8 (final XOR 0xFFFF)
    assert crc16_reference(b"123456789") ^ 0xFFFF == 0xB4C8
    m, _ = run(crc_program(b"1234"), max_cycles=2000)          # short enough to fit the model's memory
    assert (m.regs[3] << 8 | m.regs[2]) == crc16_reference(b"1234")
    # another polynomial and start value: USB's 5-bit CRC (reflected 0x14, init 0x1F)
    m, _ = run(crc_program(b"\x5a\xc3", poly=0x14, init=0x1F), max_cycles=2000)
    assert (m.regs[3] << 8 | m.regs[2]) == crc16_reference(b"\x5a\xc3", poly=0x14, init=0x1F)


def test_crc32_unit_matches_zlib():
    """The 32-bit CRC unit computes the Ethernet CRC-32; zlib is the independent reference."""
    assert zlib.crc32(b"123456789") == 0xCBF43926                    # the published check value
    for data in (b"123456789", b"", b"pemu", bytes(range(20))):
        m = Model(assemble(crc32_program(data))[0], mem_words=256)
        m.run(20000)
        raw = m.regs[0] | m.regs[1] << 8 | m.regs[2] << 16 | m.regs[3] << 24
        assert raw ^ 0xFFFFFFFF == zlib.crc32(data), data


def test_relative_branch_reach_and_direction():
    # backward and forward, and the assembler refuses a target out of reach
    m, _ = run("ldi r0, 3\nldi r1, 0\nl: addi r1, 1\naddi r0, -1\nbrnz r0, l\nbrz r0, done\nouti 1\ndone: outi 2\nhalt")
    assert m.out == 2 and m.regs[1] == 3
    far = "ldi r0, 0\nbrz r0, end\n" + "nop\n" * 40 + "end: halt"
    try:
        assemble(far)
        raise AssertionError("an out-of-reach branch should not assemble")
    except Exception as e:
        assert "reach" in str(e)
    near = "ldi r0, 0\nbrz r0, end\n" + "nop\n" * 31 + "end: halt"             # +31 words: the farthest forward
    assert assemble(near)[0]


def test_core_number_and_standalone_mailbox():
    m, _ = run("core r0\nmput 1, r0\nmget r1, 1\nhalt")
    assert m.regs[0] == 0 and m.regs[1] == 0      # alone, the mailbox always reads 0


def test_two_cores_share_pins_and_mailbox():
    core0 = assemble("claim 0x0F\nldi r0, 0x77\nmput 0, r0\nouti 0x05\nwait 40\nhalt")[0]
    core1 = assemble("claim 0xF0\ncore r3\nwait2: mget r1, 0\nbrz r1, wait2\nouti 0xA0\nhalt")[0]
    s = System(pack([core0, core1]))
    assert len(s.cores) == 2
    s.run(500)
    assert s.halted
    assert s.out == 0xA5                          # low nibble from core 0, high nibble from core 1
    assert s.cores[1].regs[1] == 0x77             # the mailbox value reached core 1
    assert s.cores[1].regs[3] == 1                # CORE returns the core number


def test_claim_priority_and_late_effect():
    # both claim pin 0 in the same cycle: the lower core number wins
    core0 = assemble("claim 0x01\nouti 0x00\nwait 30\nhalt")[0]
    core1 = assemble("claim 0x01\nouti 0x01\nwait 30\nhalt")[0]
    s = System(pack([core0, core1]))
    s.run(200)
    assert s.out & 1 == 0 and s.own_pin[0] == 0
    # a claim takes effect one cycle after the CLAIM instruction runs
    core0 = assemble("wait 10\nhalt")[0]
    core1 = assemble("outi 0xFF\nclaim 0x01\nnop\nwait 3\nhalt")[0]
    s = System(pack([core0, core1]))
    seen = [s.tick() & 1 for _ in range(6)]
    assert seen == [0, 0, 1, 1, 1, 1]   # outi runs in tick 0, claim in tick 1, ownership moves after tick 2's update


def test_two_cores_run_two_uarts_at_once():
    """Core 0 sends 'A' on pin 0 at 16 cycles/bit while core 1 sends 'Z' on pin 1 at 24 cycles/bit."""
    progs = []
    for name in ("multi_core0.asm", "multi_core1.asm"):
        with open(os.path.join(ROOT, "programs", name)) as f:
            progs.append(assemble(f.read())[0])
    s = System(pack(progs))
    trace = s.run(2000, pad_after_halt=4)
    assert s.halted
    assert decode_uart(trace, pin=0, bitw=16) == 0x41
    assert decode_uart(trace, pin=1, bitw=24) == 0x5A


def test_single_core_image_has_one_core():
    assert len(System(assemble("halt")[0]).cores) == 1
    assert len(System(pack([assemble("halt")[0]] * 3)).cores) == 3


def test_ps2_host_receives_keyboard_frames():
    with open(os.path.join(ROOT, "programs", "ps2_host.asm")) as f:
        words = assemble(f.read())[0]
    codes = [0x1C, 0xF0, 0x1C, 0x5A, 0x00, 0xE0]          # a make code, break prefix, break, and some others
    stim = ps2_stimulus(codes)
    m = Model(words)
    outs = []
    for c in range(len(stim) + 50):
        m.tick(stim[c] if c < len(stim) else 0b11)
        outs.append(m.out)
    seen = [o for i, o in enumerate(outs) if i == 0 or o != outs[i - 1]]
    assert [o for o in seen if o != 0] == [0x1C, 0xF0, 0x1C, 0x5A, 0xE0]      # 0x00 is shown as no change from idle
    assert not m.halted


def test_ps2_host_rejects_bad_parity():
    with open(os.path.join(ROOT, "programs", "ps2_host.asm")) as f:
        words = assemble(f.read())[0]
    stim = ps2_stimulus([0x1C, 0x2D], bad=(1,))
    m = Model(words)
    for c in range(len(stim) + 50):
        m.tick(stim[c] if c < len(stim) else 0b11)
    assert m.halted and m.out == 0xFF


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(1 if failed else 0)
