"""Run with:  python3 tools/test_pemu.py   (no extra packages needed)"""
import os

from asm import assemble
from model import Model
from slaves import I2cSlave, SpiSlave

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
