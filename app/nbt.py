"""Minimal reader/writer for Minecraft's NBT format (level.dat, servers.dat).

Keeps every tag it reads, so files written back don't lose fields we don't edit."""
import gzip
import struct
from typing import Dict, List

END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTE_ARRAY, STRING, LIST, COMPOUND, INT_ARRAY, LONG_ARRAY = range(13)


class Tag:
    id = -1

    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return isinstance(other, Tag) and self.id == other.id and self.value == other.value

    def __repr__(self):
        return f"{type(self).__name__}({self.value!r})"


class Byte(Tag): id = BYTE
class Short(Tag): id = SHORT
class Int(Tag): id = INT
class Long(Tag): id = LONG
class Float(Tag): id = FLOAT
class Double(Tag): id = DOUBLE
class ByteArray(Tag): id = BYTE_ARRAY
class String(Tag): id = STRING
class IntArray(Tag): id = INT_ARRAY
class LongArray(Tag): id = LONG_ARRAY


class Compound(Tag):
    id = COMPOUND

    def __init__(self, value: Dict[str, Tag] = None):
        super().__init__(dict(value or {}))


class List(Tag):
    id = LIST

    def __init__(self, elem_type: int, items: list):
        super().__init__(list(items))
        self.elem_type = elem_type if items or elem_type else END

    def __eq__(self, other):
        return isinstance(other, List) and self.value == other.value and \
            (self.elem_type == other.elem_type or not self.value)


CLASSES = {c.id: c for c in (Byte, Short, Int, Long, Float, Double, ByteArray, String, IntArray, LongArray,
                             Compound, List)}
SIMPLE = {BYTE: ">b", SHORT: ">h", INT: ">i", LONG: ">q", FLOAT: ">f", DOUBLE: ">d"}


# Java's "modified UTF-8": NUL as C0 80, characters beyond U+FFFF as surrogate pairs.
def _enc(s: str) -> bytes:
    out = bytearray()
    units = s.encode("utf-16-be", "surrogatepass")
    for i in range(0, len(units), 2):
        c = (units[i] << 8) | units[i + 1]
        if 0 < c < 0x80:
            out.append(c)
        elif c < 0x800:
            out += bytes((0xC0 | (c >> 6), 0x80 | (c & 0x3F)))
        else:
            out += bytes((0xE0 | (c >> 12), 0x80 | ((c >> 6) & 0x3F), 0x80 | (c & 0x3F)))
    return bytes(out)


def _dec(b: bytes) -> str:
    units, i = [], 0
    while i < len(b):
        x = b[i]
        if x < 0x80:
            units.append(x); i += 1
        elif x >> 5 == 0b110:
            units.append(((x & 0x1F) << 6) | (b[i + 1] & 0x3F)); i += 2
        else:
            units.append(((x & 0x0F) << 12) | ((b[i + 1] & 0x3F) << 6) | (b[i + 2] & 0x3F)); i += 3
    return b"".join(u.to_bytes(2, "big") for u in units).decode("utf-16-be", "surrogatepass")


class _Reader:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.i + n > len(self.d):
            raise ValueError("NBT data ended early")
        b = self.d[self.i:self.i + n]
        self.i += n
        return b

    def num(self, fmt: str):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self) -> str:
        return _dec(self.take(self.num(">H")))

    def payload(self, t: int, depth: int = 0) -> Tag:
        if depth > 512:
            raise ValueError("NBT data is nested too deeply")
        if t in SIMPLE:
            return CLASSES[t](self.num(SIMPLE[t]))
        if t == BYTE_ARRAY:
            return ByteArray(self.take(self.num(">i")))
        if t == STRING:
            return String(self.string())
        if t == LIST:
            et, n = self.num(">b"), self.num(">i")
            if n < 0 or n > len(self.d):
                raise ValueError("Bad NBT list length")
            return List(et, [self.payload(et, depth + 1) for _ in range(n)])
        if t == COMPOUND:
            out = {}
            while True:
                ct = self.num(">b")
                if ct == END:
                    return Compound(out)
                name = self.string()
                out[name] = self.payload(ct, depth + 1)
        if t in (INT_ARRAY, LONG_ARRAY):
            n = self.num(">i")
            if n < 0 or n > len(self.d):
                raise ValueError("Bad NBT array length")
            return (IntArray if t == INT_ARRAY else LongArray)([self.num(">i" if t == INT_ARRAY else ">q") for _ in range(n)])
        raise ValueError(f"Unknown NBT tag type {t}")


def _payload(tag: Tag) -> bytes:
    t = tag.id
    if t in SIMPLE:
        return struct.pack(SIMPLE[t], tag.value)
    if t == BYTE_ARRAY:
        return struct.pack(">i", len(tag.value)) + bytes(tag.value)
    if t == STRING:
        b = _enc(tag.value)
        return struct.pack(">H", len(b)) + b
    if t == LIST:
        et = tag.elem_type if tag.value else END
        return struct.pack(">bi", et, len(tag.value)) + b"".join(_payload(x) for x in tag.value)
    if t == COMPOUND:
        out = bytearray()
        for name, child in tag.value.items():
            n = _enc(name)
            out += struct.pack(">bH", child.id, len(n)) + n + _payload(child)
        return bytes(out) + b"\x00"
    if t == INT_ARRAY:
        return struct.pack(">i", len(tag.value)) + b"".join(struct.pack(">i", x) for x in tag.value)
    if t == LONG_ARRAY:
        return struct.pack(">i", len(tag.value)) + b"".join(struct.pack(">q", x) for x in tag.value)
    raise ValueError(f"Unknown NBT tag {tag!r}")


def loads(data: bytes) -> Compound:
    """Parse NBT (gzipped or not). Any damage gives ValueError("Not a valid NBT file")."""
    try:
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        r = _Reader(data)
        if r.num(">b") != COMPOUND:
            raise ValueError("Not an NBT file")
        r.string()
        return r.payload(COMPOUND)
    except (ValueError, IndexError, EOFError, OSError, struct.error, UnicodeDecodeError, RecursionError):
        raise ValueError("Not a valid NBT file")


def dumps(root: Compound, name: str = "") -> bytes:
    n = _enc(name)
    return struct.pack(">bH", COMPOUND, len(n)) + n + _payload(root)
