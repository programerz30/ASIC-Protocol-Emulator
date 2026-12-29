"""Simple behavioural models of peripherals, used by the tests.

SpiSlave is a mode-0 SPI slave (CPOL=0, CPHA=0, MSB first) for the pin layout
used by programs/spi_master.asm:  SCK = out[0], MOSI = out[1], CS_N = out[2],
MISO = in[0].
"""
from model import Model


class SpiSlave:
    initial = 0            # input pins before the first cycle

    def __init__(self, tx_byte):
        self.tx = tx_byte      # byte the slave sends back
        self.rx = 0            # byte being received
        self.frame_rx = None   # byte received in the last completed transaction
        self.nbits = 0
        self.miso = 0
        self.prev_sck = 0
        self.prev_cs = 1

    def step(self, out):
        """Called once per cycle with the chip's output pins; returns the input pins."""
        sck, mosi, cs = out & 1, (out >> 1) & 1, (out >> 2) & 1
        if self.prev_cs == 0 and cs == 1:          # deselected: transaction finished
            self.frame_rx = self.rx
        if self.prev_cs == 1 and cs == 0:          # selected: present the first bit
            self.nbits, self.rx, self.miso = 0, 0, (self.tx >> 7) & 1
        if cs == 0:
            if sck and not self.prev_sck:          # rising edge: sample MOSI
                self.rx = ((self.rx << 1) | mosi) & 0xFF
                self.nbits += 1
            if not sck and self.prev_sck:          # falling edge: shift out the next bit
                self.miso = (self.tx >> (7 - self.nbits)) & 1 if self.nbits < 8 else 0
        self.prev_sck, self.prev_cs = sck, cs
        return self.miso

    def drive(self, m):
        """Input stimulus word for the next cycle, given the golden model's state."""
        return self.step(m.out)


def closed_loop_stimulus(words, slave, cycles, mem_words=256, factory=None):
    """Run the golden model against a peripheral and record the input pins it saw,
    so the same stimulus can be replayed on the Verilog."""
    m, stim, pins = (factory or Model)(words, mem_words=mem_words), [], getattr(slave, "initial", 0)
    for _ in range(cycles):
        stim.append(pins)
        m.tick(pins)
        pins = slave.drive(m)
    return stim


class I2cSlave:
    """I2C slave (write transactions only) on an open-drain bus.

    The bus lines are pulled high externally and low by whoever drives them:
    SDA is low if the master OR this slave pulls it. aux pin 0 = SDA, aux pin 1 = SCL.
    It acknowledges its own 7-bit address and every data byte written to it.
    """
    initial = 0b111 << 8   # idle bus: SDA, SCL (and the unused aux 2) all high

    def __init__(self, addr7=0x50):
        self.addr7 = addr7
        self.state = "idle"            # idle | addr | data | ignore
        self.shift, self.n, self.pull = 0, 0, 0
        self.prev_sda, self.prev_scl = 1, 1
        self.starts = self.stops = 0
        self.addr_bytes, self.received = [], []

    def step(self, sda_master_low, scl_master_low):
        scl = 0 if scl_master_low else 1
        sda = 0 if (sda_master_low or self.pull) else 1
        if scl and self.prev_scl:
            if self.prev_sda and not sda:                       # START
                self.state, self.n, self.shift, self.pull = "addr", 0, 0, 0
                self.starts += 1
            elif not self.prev_sda and sda:                     # STOP
                self.state, self.pull = "idle", 0
                self.stops += 1
        elif scl and not self.prev_scl and self.state in ("addr", "data"):   # SCL rises
            self.n += 1
            if self.n <= 8:
                self.shift = ((self.shift << 1) | sda) & 0xFF
        elif not scl and self.prev_scl and self.state in ("addr", "data"):   # SCL falls
            if self.n == 8:                                     # 8 bits in: answer with ACK or ignore
                if self.state == "data" or (self.shift >> 1) == self.addr7:
                    self.pull = 1
                else:
                    self.state = "ignore"
            elif self.n == 9:                                   # ACK clock finished
                self.pull = 0
                if self.state == "addr":
                    self.addr_bytes.append(self.shift)
                    self.state = "data"
                else:
                    self.received.append(self.shift)
                self.n, self.shift = 0, 0
        self.prev_sda, self.prev_scl = sda, scl
        return sda, scl

    def drive(self, m):
        """aux inputs (bits 10:8) for the next cycle, from the master's pull-downs."""
        sda, scl = self.step(m.aux_oe & 1, (m.aux_oe >> 1) & 1)
        return 0b100 << 8 | scl << 9 | sda << 8


class SpiMaster:
    """Scripted mode-0 SPI master that talks TO the chip (the chip is the slave).

    It drives ui[0] = SCK, ui[1] = MOSI, ui[2] = CS_N and reads MISO from out[0].
    One clock edge every `half` cycles; the byte it received is in `rx`.
    """
    initial = 0b100        # CS_N high, SCK low

    def __init__(self, tx_byte, start=30, half=6):
        self.tx, self.start, self.half = tx_byte, start, half
        self.rx = 0
        self.c = 0

    def drive(self, m):
        self.c += 1
        c, h = self.c, self.half
        t0 = self.start + 2 * h                      # first data bit is placed here
        cs = 0 if self.start <= c < t0 + 16 * h + h else 1
        mosi = sck = 0
        i = (c - t0) // (2 * h) if c >= t0 else -1
        if 0 <= i < 8:
            phase = (c - t0) % (2 * h)
            mosi = (self.tx >> (7 - i)) & 1
            sck = 1 if phase >= h else 0
            if phase == h:                            # rising edge: the master samples MISO
                self.rx = ((self.rx << 1) | (m.out & 1)) & 0xFF
        return sck | mosi << 1 | cs << 2


def ps2_frame(code, bad_parity=False):
    """The 11 bits of a PS/2 frame: start, 8 data bits LSB first, odd parity, stop."""
    data = [(code >> i) & 1 for i in range(8)]
    parity = 1 - (sum(data) % 2)              # odd parity: data plus parity bit hold an odd number of 1s
    if bad_parity:
        parity ^= 1
    return [0] + data + [parity, 1]


def ps2_stimulus(codes, half=20, gap=60, start=30, bad=()):
    """Input pins per cycle for a keyboard sending `codes`: ui[0] = CLK, ui[1] = DATA.

    Data is placed while the clock is high and read by the host on the falling edge; the clock
    is low for `half` cycles and high for `half` cycles per bit. Frames listed in `bad` get wrong parity.
    """
    clk, data = [1] * start, [1] * start
    for i, code in enumerate(codes):
        for b in ps2_frame(code, i in bad):
            clk += [1] * half + [0] * half
            data += [b] * (2 * half)
        clk += [1] * gap
        data += [1] * gap
    return [c | d << 1 for c, d in zip(clk, data)]
