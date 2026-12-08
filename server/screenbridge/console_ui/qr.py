"""Tiny QR Code encoder (byte mode, ECC level M, versions 1-10).

Pure Python, no dependencies — enough for URLs up to ~200 characters.
Follows ISO/IEC 18004; structure after Project Nayuki's reference design.
"""

from __future__ import annotations

# ECC level M: (ec codewords per block, number of blocks) for versions 1..10
_ECC_M = {1: (10, 1), 2: (16, 1), 3: (26, 1), 4: (18, 2), 5: (24, 2), 6: (16, 4),
          7: (18, 4), 8: (22, 4), 9: (22, 5), 10: (26, 5)}
_FORMAT_ECL_M = 0


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def _raw_modules(ver: int) -> int:
    r = (16 * ver + 128) * ver + 64
    if ver >= 2:
        n = ver // 7 + 2
        r -= (25 * n - 10) * n - 55
        if ver >= 7:
            r -= 36
    return r


def _data_codewords(ver: int) -> int:
    ec, nb = _ECC_M[ver]
    return _raw_modules(ver) // 8 - ec * nb


def _align_positions(ver: int, size: int) -> list[int]:
    if ver == 1:
        return []
    n = ver // 7 + 2
    step = (ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
    return [6] + sorted(size - 7 - i * step for i in range(n - 1))


class QrCode:
    def __init__(self, text: str):
        data = text.encode("utf-8")
        for ver in range(1, 11):
            cap_bits = _data_codewords(ver) * 8
            if 4 + (8 if ver < 10 else 16) + len(data) * 8 <= cap_bits:
                break
        else:
            raise ValueError("text too long for QR versions 1-10")
        self.version, self.size = ver, ver * 4 + 17
        bits: list[int] = []

        def put(v: int, n: int) -> None:
            bits.extend((v >> i) & 1 for i in reversed(range(n)))

        put(0b0100, 4)
        put(len(data), 8 if ver < 10 else 16)
        for b in data:
            put(b, 8)
        put(0, min(4, cap_bits - len(bits)))
        put(0, (-len(bits)) % 8)
        pad = 0xEC
        while len(bits) < cap_bits:
            put(pad, 8)
            pad ^= 0xEC ^ 0x11
        codewords = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]

        n = self.size
        self.modules = [[False] * n for _ in range(n)]
        self.isfunc = [[False] * n for _ in range(n)]
        self._draw_function_patterns()
        self._draw_codewords(self._add_ecc(codewords))
        best, best_score = 0, None
        for mask in range(8):
            self._apply_mask(mask)
            self._draw_format(mask)
            score = self._penalty()
            if best_score is None or score < best_score:
                best, best_score = mask, score
            self._apply_mask(mask)  # undo (XOR)
        self._apply_mask(best)
        self._draw_format(best)
        self.mask = best

    # -- function patterns -------------------------------------------------------
    def _set(self, x: int, y: int, dark: bool) -> None:
        self.modules[y][x] = dark
        self.isfunc[y][x] = True

    def _draw_function_patterns(self) -> None:
        n = self.size
        for i in range(n):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self._set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _align_positions(self.version, n)
        last = len(pos) - 1
        for i, ax in enumerate(pos):
            for j, ay in enumerate(pos):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._set(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self._draw_format(0)  # reserve the area
        if self.version >= 7:
            rem = self.version
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            v = self.version << 12 | rem
            for i in range(18):
                bit = (v >> i) & 1 == 1
                a, b = n - 11 + i % 3, i // 3
                self._set(a, b, bit)
                self._set(b, a, bit)

    def _draw_format(self, mask: int) -> None:
        data = _FORMAT_ECL_M << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        g = lambda i: (bits >> i) & 1 == 1  # noqa: E731
        n = self.size
        for i in range(6):
            self._set(8, i, g(i))
        self._set(8, 7, g(6))
        self._set(8, 8, g(7))
        self._set(7, 8, g(8))
        for i in range(9, 15):
            self._set(14 - i, 8, g(i))
        for i in range(8):
            self._set(n - 1 - i, 8, g(i))
        for i in range(8, 15):
            self._set(8, n - 15 + i, g(i))
        self._set(8, n - 8, True)

    # -- data ------------------------------------------------------------------------
    def _add_ecc(self, data: list[int]) -> list[int]:
        ec_len, nblocks = _ECC_M[self.version]
        raw = _raw_modules(self.version) // 8
        nshort = nblocks - raw % nblocks
        short_len = raw // nblocks
        div = _rs_divisor(ec_len)
        blocks, k = [], 0
        for i in range(nblocks):
            dl = short_len - ec_len + (0 if i < nshort else 1)
            dat = data[k:k + dl]
            k += dl
            ecc = _rs_remainder(dat, div)
            if i < nshort:
                dat = dat + [0]
            blocks.append(dat + ecc)
        out = []
        for i in range(len(blocks[0])):
            for j, blk in enumerate(blocks):
                if i != short_len - ec_len or j >= nshort:
                    out.append(blk[i])
        return out

    def _draw_codewords(self, data: list[int]) -> None:
        n, i = self.size, 0
        right = n - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = n - 1 - vert if upward else vert
                    if not self.isfunc[y][x] and i < len(data) * 8:
                        self.modules[y][x] = (data[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def _apply_mask(self, mask: int) -> None:
        f = [lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
             lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
             lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
             lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0][mask]
        for y in range(self.size):
            row, fr = self.modules[y], self.isfunc[y]
            for x in range(self.size):
                if not fr[x] and f(x, y):
                    row[x] = not row[x]

    def _penalty(self) -> int:
        """Simplified ISO penalty (runs, 2x2 blocks, balance). Any mask is valid;
        this only picks a visually robust one."""
        n, m, score = self.size, self.modules, 0
        for lines in (m, [list(c) for c in zip(*m)]):
            for row in lines:
                run, prev = 0, None
                for v in row:
                    if v == prev:
                        run += 1
                        if run == 5:
                            score += 3
                        elif run > 5:
                            score += 1
                    else:
                        run, prev = 1, v
        for y in range(n - 1):
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(sum(r) for r in m)
        score += abs(dark * 20 - n * n * 10) // (n * n) * 10
        return score

    def ascii(self, border: int = 2) -> str:
        n = self.size
        rows = []
        for y in range(-border, n + border, 2):
            line = ""
            for x in range(-border, n + border):
                a = 0 <= x < n and 0 <= y < n and self.modules[y][x]
                b = 0 <= x < n and 0 <= y + 1 < n and self.modules[y + 1][x]
                line += "█" if a and b else "▀" if a else "▄" if b else " "
            rows.append(line)
        return "\n".join(rows)
