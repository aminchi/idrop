"""Tiny QR code generator (byte mode, versions 1-10) so iDrop needs nothing beyond plain Python.

Follows the QR Code standard (ISO/IEC 18004); tests/test_qr.py checks it module-for-module against
the `qrcode` library when that's installed.

    matrix = qr.encode("http://192.168.1.50:8765/abcd")   # list of rows of booleans (True = dark)
"""

# Error correction codewords per block and number of blocks, indexed [level][version]; levels L, M, Q, H.
_ECC_PER_BLOCK = (
    (None, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18),
    (None, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26),
    (None, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24),
    (None, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28),
)
_NUM_BLOCKS = (
    (None, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4),
    (None, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5),
    (None, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8),
    (None, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8),
)
_FORMAT_LEVEL_BITS = (1, 0, 3, 2)   # L, M, Q, H as written into the format information
L, M, Q, H = range(4)
MAX_VERSION = 10


def _raw_modules(ver):
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        a = ver // 7 + 2
        n -= (25 * a - 10) * a - 55
        if ver >= 7:
            n -= 36
    return n


def _data_capacity(ver, ecl):
    return _raw_modules(ver) // 8 - _ECC_PER_BLOCK[ecl][ver] * _NUM_BLOCKS[ecl][ver]


# ---- Reed-Solomon over GF(256), polynomial 0x11D ----
def _gf_mul(x, y):
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z & 0xFF


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def _add_ecc_and_interleave(data, ver, ecl):
    nblocks = _NUM_BLOCKS[ecl][ver]
    ecc_len = _ECC_PER_BLOCK[ecl][ver]
    raw = _raw_modules(ver) // 8
    nshort = nblocks - raw % nblocks
    short_len = raw // nblocks
    div = _rs_divisor(ecc_len)
    blocks, k = [], 0
    for i in range(nblocks):
        dat = data[k: k + short_len - ecc_len + (0 if i < nshort else 1)]
        k += len(dat)
        ecc = _rs_remainder(dat, div)
        if i < nshort:
            dat = dat + [0]   # placeholder so all blocks have equal length while interleaving
        blocks.append(dat + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != short_len - ecc_len or j >= nshort:
                out.append(blk[i])
    return out


def encode(text, ecl=M, mask=None):
    """Return the QR matrix for `text` (str or bytes). `mask` 0-7 forces a mask; None picks the best."""
    data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    for ver in range(1, MAX_VERSION + 1):
        count_bits = 8 if ver <= 9 else 16
        if 4 + count_bits + 8 * len(data) <= _data_capacity(ver, ecl) * 8:
            break
    else:
        raise ValueError("Text too long for this small QR encoder")

    # ---- data bits ----
    bits = []

    def put(val, n):
        bits.extend((val >> i) & 1 for i in range(n - 1, -1, -1))
    put(0b0100, 4)                     # byte mode
    put(len(data), count_bits)
    for b in data:
        put(b, 8)
    cap = _data_capacity(ver, ecl) * 8
    put(0, min(4, cap - len(bits)))    # terminator
    put(0, -len(bits) % 8)
    pad = 0xEC
    while len(bits) < cap:
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    codewords = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    allwords = _add_ecc_and_interleave(codewords, ver, ecl)

    # ---- matrix with function patterns ----
    size = ver * 4 + 17
    mod = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def setf(x, y, dark):
        mod[y][x] = dark
        func[y][x] = True

    for i in range(size):                          # timing patterns
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):   # finder patterns + separators
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    if ver > 1:                                    # alignment patterns
        n = ver // 7 + 2
        step = (ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
        pos = [6] + [size - 7 - i * step for i in range(n - 1)][::-1]
        for i, px in enumerate(pos):
            for j, py in enumerate(pos):
                if (i, j) in ((0, 0), (0, n - 1), (n - 1, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        setf(px + dx, py + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(m):
        d = _FORMAT_LEVEL_BITS[ecl] << 3 | m
        rem = d
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        b = (d << 10 | rem) ^ 0x5412
        bit = lambda i: (b >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            setf(8, i, bit(i))
        setf(8, 7, bit(6))
        setf(8, 8, bit(7))
        setf(7, 8, bit(8))
        for i in range(9, 15):
            setf(14 - i, 8, bit(i))
        for i in range(8):
            setf(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            setf(8, size - 15 + i, bit(i))
        setf(8, size - 8, True)                    # the always-dark module

    draw_format(0)
    if ver >= 7:                                   # version information
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        b = ver << 12 | rem
        for i in range(18):
            dark = (b >> i) & 1 == 1
            a, c = size - 11 + i % 3, i // 3
            setf(a, c, dark)
            setf(c, a, dark)

    # ---- place data in the zigzag ----
    i = 0
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = size - 1 - vert if upward else vert
                if not func[y][x] and i < len(allwords) * 8:
                    mod[y][x] = (allwords[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
        right -= 2

    masks = (
        lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
        lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
        lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
        lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
    )

    def apply(m):
        f = masks[m]
        for y in range(size):
            for x in range(size):
                if not func[y][x] and f(x, y):
                    mod[y][x] = not mod[y][x]

    if mask is None:   # pick the mask with the lowest penalty (easiest to scan)
        best, best_score = 0, None
        for m in range(8):
            apply(m)
            draw_format(m)
            s = _penalty(mod)
            if best_score is None or s < best_score:
                best, best_score = m, s
            apply(m)   # XOR again to undo
        mask = best
    apply(mask)
    draw_format(mask)
    return mod


def _penalty(mod):
    size = len(mod)
    score = 0
    lines = mod + [list(col) for col in zip(*mod)]
    for line in lines:                              # rule 1: runs of 5+ same colour
        run, prev = 0, None
        for v in line:
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run, prev = 1, v
        if run >= 5:
            score += run - 2
        s = "".join("1" if v else "0" for v in line)   # rule 3: finder-like patterns
        score += 40 * (s.count("10111010000") + s.count("00001011101"))
    for y in range(size - 1):                       # rule 2: 2x2 blocks
        for x in range(size - 1):
            if mod[y][x] == mod[y][x + 1] == mod[y + 1][x] == mod[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, mod))                       # rule 4: balance of dark/light
    total = size * size
    score += (abs(dark * 20 - total * 10) + total - 1) // total * 10 - 10 if dark * 20 != total * 10 else 0
    return score
