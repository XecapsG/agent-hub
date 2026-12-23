"""A QR code for a short link: bytes, versions 1 to 5, error correction L, always the first mask. ISO/IEC 18004.

These versions have one block, so nothing is interleaved. Any mask is valid, because the code itself says which one it has.
"""
ROOM = {1: (19, 7), 2: (34, 10), 3: (55, 15), 4: (80, 20), 5: (108, 26)}  # Bytes of data and of error correction.
FORMAT = "111011111000100"  # Correction L with mask 0, from the table of the standard.
POWERS = [1]
while len(POWERS) < 255:
    POWERS.append(POWERS[-1]*2 ^ (0x11d if POWERS[-1] > 127 else 0))


def times(a, b):
    return POWERS[(POWERS.index(a)+POWERS.index(b)) % 255] if a and b else 0


def correction(words, count):
    """Reed-Solomon: what is left of the data divided by (x-1)(x-2)(x-4)..."""
    divisor = [1]
    for power in POWERS[:count]:
        divisor = [a ^ times(b, power) for a, b in zip(divisor+[0], [0]+divisor)]
    left = words+[0]*count
    for at in range(len(words)):
        factor = left[at]
        for step, value in enumerate(divisor):
            left[at+step] ^= times(value, factor)
    return left[-count:]


def bits(data, version):
    room, count = ROOM[version]
    text = "0100"+"".join(f"{byte:08b}" for byte in (len(data), *data))+"0000"
    words = [int(text[at:at+8], 2) for at in range(0, len(text), 8)]
    words += ([0xec, 0x11]*room)[:room-len(words)]
    return "".join(f"{word:08b}" for word in words+correction(words, count))


def matrix(text):
    """Rows of 0 and 1, where 1 is dark, without the light border of four that belongs around it. None: the text is too long."""
    data = text.encode()
    version = next((v for v, (room, _) in ROOM.items() if len(data) <= room-2), None)
    if not version:
        return None
    size = 17+4*version
    grid = {}

    def ring(row, column, reach, light):
        for y in range(row-reach, row+reach+1):
            for x in range(column-reach, column+reach+1):
                if 0 <= y < size and 0 <= x < size:
                    grid[y, x] = int(max(abs(y-row), abs(x-column)) not in light)
    for row, column in ((3, 3), (3, size-4), (size-4, 3)):
        ring(row, column, 4, (2, 4))
    if version > 1:
        ring(size-7, size-7, 2, (1,))
    for at in range(8, size-8):
        grid[6, at] = grid[at, 6] = 1-at % 2
    beside = [*((8, x) for x in (0, 1, 2, 3, 4, 5, 7, 8)), *((y, 8) for y in (7, 5, 4, 3, 2, 1, 0))]
    apart = [*((size-1-y, 8) for y in range(7)), *((8, size-8+x) for x in range(8))]
    for places in (beside, apart):
        grid.update(zip(places, map(int, FORMAT)))
    grid[size-8, 8] = 1
    # The data goes up and down in columns of two, from the right, around everything above.
    stream, upwards = iter(bits(data, version)), True
    for right in (*range(size-1, 6, -2), 5, 3, 1):
        for y in range(size-1, -1, -1) if upwards else range(size):
            for x in (right, right-1):
                if (y, x) not in grid:
                    grid[y, x] = int(next(stream, "0")) ^ ((y+x) % 2 == 0)
        upwards = not upwards
    return [[grid[y, x] for x in range(size)] for y in range(size)]


def terminal(text):
    """The code in half blocks, black on white whatever the colours of the terminal are. Empty: the text is too long."""
    rows = matrix(text)
    if not rows:
        return ""
    wide = [[0]*(len(rows)+8)]
    rows = wide*4+[[0]*4+row+[0]*4 for row in rows]+wide*4
    rows += wide*(len(rows) % 2)
    return "\n".join("\033[30;107m"+"".join(" ▄▀█"[2*a+b] for a, b in zip(*rows[at:at+2]))+"\033[0m" for at in range(0, len(rows), 2))
