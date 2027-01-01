"""6809 arithmetic and condition codes in integer IR."""

from deity_informant_ir import Opcode as O

from ._ir import A, B, CC, D, byte, const

H, N, Z, V, C = 0x20, 8, 4, 2, 1
NZV = N | Z | V
NZVC = NZV | C


def set_flags(b, changed, *parts):
    """Replace the ``changed`` condition codes by the union of ``parts``."""
    b.move(CC, b.join(b.mask(CC, ~changed), *parts))


def nz(b, value):
    high = value if value.width == 1 else byte(value, 1)
    return b.join(b.shift(b.mask(high, 0x80), -4), b.shift(b.op(O.INT_EQUAL, value, 0), 2))


def _sum(b, kind, left, right, carry):
    """The result, its N, Z, V and C, and the carries into each bit of its high byte."""
    result = b.op(kind, left, right)
    if carry:
        result = b.op(kind, result, b.mask(CC, C))
    x, y, r = (v if v.width == 1 else byte(v, 1) for v in (left, right, result))
    different = b.op(O.INT_XOR, x, y)
    carries = b.op(O.INT_XOR, different, r)
    signs = different if kind == O.INT_SUB else b.op(O.INT_XOR, different, 0x80)
    overflow = b.mask(b.op(O.INT_AND, b.op(O.INT_XOR, x, r), signs), 0x80)
    carried = b.shift(b.op(O.INT_XOR, b.mask(carries, 0x80), overflow), -7)
    return result, (nz(b, result), b.shift(overflow, -6), carried), carries


def add(b, left, right, *, carry=False):
    result, flags, carries = _sum(b, O.INT_ADD, left, right, carry)
    if left.width == 1:
        set_flags(b, H | NZVC, *flags, b.shift(b.mask(carries, 0x10), 1))
    else:
        set_flags(b, NZVC, *flags)
    return result


def subtract(b, left, right, *, carry=False):
    result, flags, _ = _sum(b, O.INT_SUB, left, right, carry)
    set_flags(b, NZVC, *flags)
    return result


def logical(b, value):
    """The flags of a load, store, test or bitwise operation."""
    set_flags(b, NZV, nz(b, value))
    return value


def _shift(b, kind, src):
    """LSR, ROR, ASR, LSL and ROL, by the low digit of their opcodes."""
    right = kind < 8
    out = b.mask(src, 1) if right else b.shift(src, -7)
    result = b.shift(src, -1 if right else 1)
    if kind in (6, 9):
        result = b.join(result, b.shift(b.mask(CC, C), 7 if right else 0))
    elif kind == 7:
        result = b.join(result, b.mask(src, 0x80))
    flags = [nz(b, result), out]
    if not right:
        overflow = b.mask(b.op(O.INT_XOR, src, result), 0x80)
        flags.append(b.shift(overflow, -6))
    set_flags(b, N | Z | C if right else NZVC, *flags)
    return result


def unary(b, kind, src):
    """A read-modify-write operation, by the low digit of its opcode."""
    if kind == 0:
        return subtract(b, const(0), src)
    if kind == 3:
        result = b.op(O.INT_XOR, src, 0xFF)
        set_flags(b, NZVC, nz(b, result), const(C))
        return result
    if kind in (4, 6, 7, 8, 9):
        return _shift(b, kind, src)
    if kind in (10, 12):
        result = b.op(O.INT_SUB if kind == 10 else O.INT_ADD, src, 1)
        overflow = b.op(O.INT_EQUAL, src, 0x80 if kind == 10 else 0x7F)
        set_flags(b, NZV, nz(b, result), b.shift(overflow, 1))
        return result
    set_flags(b, NZVC, const(Z))
    return const(0)


def decimal_adjust(b):
    low = b.join(b.mask(CC, H), b.op(O.INT_LESS, const(9), b.mask(A, 15), dst=b.temp(1)))
    high = b.join(b.mask(CC, C), b.op(O.INT_LESS, const(0x99), A, dst=b.temp(1)))
    parts = (
        b.op(O.INT_MULT, b.op(O.INT_NOTEQUAL, low, 0), 6),
        b.op(O.INT_MULT, high, 0x60),
    )
    b.op(O.INT_ADD, A, b.join(*parts), dst=A)
    set_flags(b, NZVC, nz(b, A), high)


def multiply(b):
    b.op(O.INT_MULT, b.zext(A), b.zext(B), dst=D)
    zero = b.shift(b.op(O.INT_EQUAL, D, 0), 2)
    set_flags(b, Z | C, zero, b.shift(B, -7))


def condition(b, number):
    """Branch condition ``number`` from the low digit of a conditional branch, above BRN."""
    kind = number >> 1
    if kind < 6:
        flags = b.mask(CC, (0, C | Z, C, Z, V, N)[kind])
    else:
        flags = b.mask(b.op(O.INT_XOR, CC, b.shift(CC, 2)), N)
        if kind == 7:
            flags = b.join(flags, b.mask(CC, Z))
    return b.op(O.INT_NOTEQUAL if number & 1 else O.INT_EQUAL, flags, 0)
