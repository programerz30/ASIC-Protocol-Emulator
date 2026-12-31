"""Pack one program per core into a single image for the loader.

    python3 tools/pack.py core0.asm core1.asm -o image.hex

Each core's program is padded with HALT to a whole bank (128 words), so a core that runs off
the end of its program stops instead of executing leftovers. Cores whose bank is not reached
by the image do not run at all, so a single-core image is just the one program.
"""
import sys

from asm import assemble
from isa import BANK_WORDS, HALT, NCORES


def pack(programs):
    """programs: list of word lists, one per core. Returns the padded image."""
    if len(programs) > NCORES:
        raise ValueError(f"at most {NCORES} cores")
    image = []
    for i, words in enumerate(programs):
        if len(words) > BANK_WORDS:
            raise ValueError(f"program {i} has {len(words)} words, a bank holds {BANK_WORDS}")
        image += list(words) + [HALT << 12] * (BANK_WORDS - len(words) if i < len(programs) - 1 else 0)
    return image


if __name__ == "__main__":
    if len(sys.argv) < 4 or "-o" not in sys.argv:
        sys.exit(__doc__)
    out = sys.argv[sys.argv.index("-o") + 1]
    paths = [a for a in sys.argv[1:] if a not in ("-o", out)]
    image = pack([assemble(open(p).read())[0] for p in paths])
    with open(out, "w") as f:
        f.write("\n".join(f"{w:04x}" for w in image) + "\n")
    print(f"{len(paths)} core(s), {len(image)} words -> {out}")
