"""Byte-addressed 6809 registers, instruction fetch and IR emission."""

from struct import Struct
from typing import NamedTuple

from deity_informant_ir import Access, Address, Instruction, Op, Opcode as O, Span, Value

MOD = 65536
#: The longest encoding: a page prefix, an opcode, an index postbyte and a 16-bit offset.
FETCH_BYTES = 5


class Registers(NamedTuple):
    """The register file, which stores D, X, Y, U and S low byte first, then DP and CC."""

    d: int = 0
    x: int = 0
    y: int = 0
    u: int = 0
    s: int = 0
    dp: int = 0
    cc: int = 0

    def pack(self) -> bytes:
        return _LAYOUT.pack(*self)

    @classmethod
    def unpack(cls, data: bytes) -> "Registers":
        return cls(*_LAYOUT.unpack(data))


_LAYOUT = Struct("<5H2B")
D, X, Y, U, S = (Value("r", 2 * i, 2, ()) for i in range(5))
B, A, DP, CC = (Value("r", i, 1, ()) for i in (0, 1, 10, 11))


def const(value, width=1, origins=()):
    return Value("c", value % (1 << (8 * width)), width, origins)


def byte(value, index):
    """Byte ``index`` of a word, counting from the least significant."""
    if value.space == "c":
        return const(value.offset >> (8 * index), 1, value.origins[index : index + 1])
    return Value(value.space, value.offset + index, 1, ())


class Builder:
    """Consume the bytes of one instruction, then collect its operations and accesses."""

    def __init__(self, site, data):
        self.site = site
        self.data = data
        self.size = 0
        self.ops = []
        self.accesses = []
        self.temps = 0

    @property
    def fall(self):
        return (self.site.pc.offset + self.size) % MOD

    def fetch(self, role="operand"):
        """The next instruction byte as a constant that keeps its address."""
        if self.size == len(self.data):
            raise ValueError("truncated instruction")
        at = Address(self.site.pc.space, self.fall)
        self.accesses.append(Access(0, self.size, "fetch", role, 1, const(at.offset, 2), MOD, at))
        self.size += 1
        return const(self.data[self.size - 1], 1, (at,))

    def immediate(self, width):
        """A big-endian operand. Its origins follow the value's bytes, least significant first."""
        parts = [self.fetch() for _ in range(width)]
        value = int.from_bytes(bytes(v.offset for v in parts), "big")
        return const(value, width, tuple(v.origins[0] for v in reversed(parts)))

    def signed(self, width):
        """A displacement sign-extended to a 16-bit constant."""
        v = self.immediate(width)
        sign = 1 << (8 * width - 1)
        return const((v.offset ^ sign) - sign, 2, v.origins)

    def relative(self, width):
        """The address a displacement gives from the byte after it."""
        v = self.signed(width)
        return const(v.offset + self.fall, 2, v.origins)

    def finish(self, transfer):
        pc = self.site.pc
        spans = (Span(pc, min(self.size, MOD - pc.offset)),)
        if pc.offset + self.size > MOD:
            spans += (Span(Address(pc.space, 0), self.fall),)
        last = transfer or Op(O.BRANCH, (), aux=self.fall)
        return Instruction(self.site, spans, (*self.ops, last), tuple(self.accesses))

    def op(self, opcode, left, right=None, *, dst=None):
        if isinstance(right, int):
            right = const(right, left.width)
        if dst is None:
            width = 1 if opcode in (O.INT_EQUAL, O.INT_NOTEQUAL) else left.width
            dst = self.temp(width)
        self.ops.append(Op(opcode, (left,) if right is None else (left, right), dst))
        return dst

    def temp(self, width):
        self.temps += width
        return Value("u", self.temps - width, width, ())

    def move(self, dst, src):
        self.op(O.COPY, src, dst=dst)

    def zext(self, value):
        return self.op(O.INT_ZEXT, value, dst=self.temp(2))

    def shift(self, value, count):
        if not count:
            return value
        return self.op(O.INT_LEFT if count > 0 else O.INT_RIGHT, value, const(abs(count)))

    def mask(self, value, bits):
        return self.op(O.INT_AND, value, bits)

    def join(self, first, *rest):
        for value in rest:
            first = self.op(O.INT_OR, first, value)
        return first

    def add(self, left, right):
        """Add without emitting an operation for two constants."""
        if left.space == "c" and isinstance(right, int):
            return const(left.offset + right, left.width, left.origins)
        return self.op(O.INT_ADD, left, right)

    def _bus(self, direction, address, value, role):
        index = len(self.ops)
        ordinal = 0 if index else self.size
        base = Address("m", address.offset) if address.space == "c" else None
        self.accesses.append(Access(index, ordinal, direction, role, 1, address, MOD, base))
        if direction == "read":
            self.ops.append(Op(O.LOAD, (address,), value))
        else:
            self.ops.append(Op(O.STORE, (address, value)))

    def load(self, address, width=1, role="data"):
        """Read the most significant byte first into a temporary."""
        value = self.temp(width)
        for i in range(width):
            at = self.add(address, i) if i else address
            self._bus("read", at, byte(value, width - 1 - i), role)
        return value

    def store(self, address, value):
        """Write the most significant byte first."""
        for i in range(value.width):
            at = self.add(address, i) if i else address
            self._bus("write", at, byte(value, value.width - 1 - i), "data")

    def push(self, pointer, value):
        for i in range(value.width):
            self.op(O.INT_SUB, pointer, 1, dst=pointer)
            self._bus("write", pointer, byte(value, i) if value.width > 1 else value, "stack")

    def pull(self, pointer, width):
        value = self.temp(width)
        for i in reversed(range(width)):
            self._bus("read", pointer, byte(value, i), "stack")
            self.op(O.INT_ADD, pointer, 1, dst=pointer)
        return value
