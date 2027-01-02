"""Decode 6809 instructions and emit flat, byte-addressed instruction effects."""

from deity_informant_ir import Instruction, Op, Opcode as O, Provider, Site

from . import _alu as alu
from ._ir import (
    A,
    B,
    CC,
    D,
    DP,
    S,
    U,
    X,
    Y,
    Builder,
    Registers,
    const,
)

_INDEX = (X, Y, U, S)
#: EXG and TFR register numbers. None is PC.
_TRANSFER = {0: D, 1: X, 2: Y, 3: U, 4: S, 5: None, 8: A, 9: B, 10: CC, 11: DP}
#: The word registers of opcode digits C and E, by page and accumulator side.
_COMPARED = {(0, 3): D, (0, 12): X, (0x10, 3): D, (0x10, 12): Y, (0x11, 3): U, (0x11, 12): S}
_LOADED = {(0, 0): X, (0, 1): U, (0x10, 0): Y, (0x10, 1): S}


def _undefined(what):
    return NotImplementedError(f"undefined 6809 {what}")


def _indexed(b):
    """The effective address of an index postbyte, after its register side effects."""
    post = b.fetch().offset
    register = _INDEX[(post >> 5) & 3]
    if post < 0x80:
        return b.op(O.INT_ADD, register, ((post & 31) ^ 16) - 16)
    mode, indirect = post & 15, post & 16
    if mode in (7, 10, 14) or (indirect and mode in (0, 2)) or (mode == 15 and post != 0x9F):
        raise _undefined(f"index postbyte {post:02x}")
    if mode < 4:
        step = mode % 2 + 1
        if mode > 1:
            b.op(O.INT_SUB, register, step, dst=register)
        address = b.op(O.COPY, register)
        if mode < 2:
            b.op(O.INT_ADD, register, step, dst=register)
    elif mode == 4:
        address = b.op(O.COPY, register)
    elif mode in (5, 6):
        offset = b.zext(B if mode == 5 else A)
        offset = b.op(O.INT_SUB, b.op(O.INT_XOR, offset, 0x80), 0x80)
        address = b.op(O.INT_ADD, register, offset)
    elif mode in (8, 9):
        address = b.op(O.INT_ADD, register, b.signed(mode - 7))
    elif mode == 11:
        address = b.op(O.INT_ADD, register, D)
    elif mode == 15:
        address = b.immediate(2)
    else:
        address = b.relative(mode - 11)
    return b.load(address, width=2) if indirect else address


def _address(b, mode):
    """The effective address of mode 1 (direct), 2 (indexed) or 3 (extended)."""
    if mode == 1:
        low = b.fetch()
        return b.join(b.shift(b.zext(DP), 8), const(low.offset, 2, low.origins))
    return _indexed(b) if mode == 2 else b.immediate(2)


def _jump(target, *, saved=None):
    if target.space == "c":
        inputs = () if saved is None else (saved,)
        return Op(O.BRANCH if saved is None else O.CALL, inputs, aux=target.offset)
    return Op(O.BRANCHIND, (target,))


def _call(b, target):
    saved = const(b.fall, 2)
    b.push(S, saved)
    return _jump(target, saved=saved)


def _unary(b, code):
    kind, mode = code & 15, code >> 4
    if kind in (1, 2, 5, 11) or (kind == 14 and mode in (4, 5)):
        raise _undefined(f"opcode {code:02x}")
    register = {4: A, 5: B}.get(mode)
    address = None if register else _address(b, {0: 1, 6: 2, 7: 3}[mode])
    if kind == 14:
        return _jump(address)
    src = register or b.load(address)
    if kind == 13:
        alu.logical(b, src)
        return None
    result = alu.unary(b, kind, src)
    if register:
        b.move(register, result)
    else:
        b.store(address, result)
    return None


def _branch(b, number, width):
    target = b.relative(width)
    if number < 2:
        return None if number else _jump(target)
    return Op(O.CBRANCH, (alu.condition(b, number),), aux=target.offset)


def _stack(b, code):
    pointer, other = (U, S) if code & 2 else (S, U)
    listed = b.fetch().offset
    registers = (CC, A, B, DP, X, Y, other, None)
    chosen = [r for i, r in enumerate(registers) if listed >> i & 1]
    if not code & 1:
        for register in reversed(chosen):
            b.push(pointer, register or const(b.fall, 2))
        return None
    for register in chosen:
        if register is None:
            return Op(O.RETURN, (b.pull(pointer, 2),))
        b.move(register, b.pull(pointer, register.width))
    return None


def _transfer(b, code):
    post = b.fetch().offset
    numbers = post >> 4, post & 15
    if not set(numbers) <= _TRANSFER.keys() or (post ^ post >> 4) & 8:
        raise _undefined(f"register pair {post:02x}")
    left, right = (_TRANSFER[n] for n in numbers)
    values = [b.op(O.COPY, r or const(b.fall, 2)) for r in (left, right)]
    target = None
    for register, value in ((right, values[0]), (left, values[1]))[: 1 if code & 1 else 2]:
        if register is None:
            target = value
        else:
            b.move(register, value)
    return target and _jump(target)


def _inherent(b, code):
    if code == 0x19:
        alu.decimal_adjust(b)
    elif code in (0x1A, 0x1C):
        b.op(O.INT_AND if code & 4 else O.INT_OR, CC, b.fetch(), dst=CC)
    elif code == 0x1D:
        b.op(O.INT_MULT, b.shift(B, -7), 0xFF, dst=A)
        alu.set_flags(b, alu.N | alu.Z, alu.nz(b, D))
    elif code == 0x3A:
        b.op(O.INT_ADD, X, b.zext(B), dst=X)
    elif code == 0x3D:
        alu.multiply(b)
    elif code in (0x13, 0x3B, 0x3C, 0x3F):
        raise NotImplementedError(f"opcode {code:02x} requires an interrupt model")
    elif code != 0x12:
        raise _undefined(f"opcode {code:02x}")


def _control(b, code):
    """Opcodes 12 to 3F."""
    if code == 0x17:
        return _call(b, b.relative(2))
    if code in (0x1E, 0x1F):
        return _transfer(b, code)
    if code == 0x16 or 0x20 <= code < 0x30:
        return _branch(b, 0 if code == 0x16 else code & 15, 2 if code == 0x16 else 1)
    if code == 0x39:
        return Op(O.RETURN, (b.pull(S, 2),))
    if 0x34 <= code < 0x38:
        return _stack(b, code)
    if 0x30 <= code < 0x34:
        address, register = _indexed(b), (X, Y, S, U)[code & 3]
        b.move(register, address)
        if code < 0x32:
            alu.set_flags(b, alu.Z, b.shift(b.op(O.INT_EQUAL, register, 0), 2))
    else:
        _inherent(b, code)
    return None


def _byte_alu(b, kind, register, src):
    if kind in (0, 1, 2):
        result = alu.subtract(b, register, src, carry=kind == 2)
    elif kind in (9, 11):
        result = alu.add(b, register, src, carry=kind == 9)
    elif kind == 6:
        result = alu.logical(b, src)
    else:
        opcode = {4: O.INT_AND, 5: O.INT_AND, 8: O.INT_XOR, 10: O.INT_OR}[kind]
        result = alu.logical(b, b.op(opcode, register, src))
    if kind not in (1, 5):
        b.move(register, result)


def _word_register(page, kind, side):
    if kind in (3, 12) and not side:
        return _COMPARED[page, kind]
    if kind >= 14:
        return _LOADED.get((page, side))
    return D if page == 0 else None


def _accumulator(b, page, code):
    """Opcodes 80 to FF, whose second digit selects the operand's address mode."""
    kind, mode, side = code & 15, (code >> 4) & 3, code >> 6 & 1
    store = kind in (7, 13, 15)
    call = kind == 13 and not side
    if page == 0 and code == 0x8D:
        return _call(b, b.relative(1))
    word = kind in (3, 12, 13, 14, 15)
    register = _word_register(page, kind, side) if word else (A, B)[side]
    undefined = register is None or (store and not mode)
    if undefined or (page and (not word or call)):
        raise _undefined(f"opcode {page:02x} {code:02x}")
    address = _address(b, mode) if mode else None
    if call:
        return _call(b, address)
    if store:
        alu.logical(b, register)
        b.store(address, register)
        return None
    src = b.load(address, width=register.width) if mode else b.immediate(register.width)
    if not word:
        _byte_alu(b, kind, register, src)
    elif kind == 14 or (kind == 12 and side):
        b.move(register, alu.logical(b, src))
    elif kind == 3 and side:
        b.move(D, alu.add(b, D, src))
    else:
        result = alu.subtract(b, register, src)
        if kind == 3 and page == 0:
            b.move(D, result)
    return None


def _lift(b):
    code, page = b.fetch("opcode").offset, 0
    if code in (0x10, 0x11):
        page, code = code, b.fetch("opcode").offset
        if page == 0x10 and 0x21 <= code < 0x30:
            return _branch(b, code & 15, 2)
        if code == 0x3F:
            _inherent(b, code)
    if code >= 0x80:
        return _accumulator(b, page, code)
    if page:
        raise _undefined(f"opcode {page:02x} {code:02x}")
    if 0x10 <= code < 0x40:
        return _control(b, code)
    return _unary(b, code)


class M6809(Provider):
    """Lift a single instruction at a caller-supplied site."""

    name = "6809"
    register_bytes = len(Registers().pack())
    #: The longest encoding: a page prefix, an opcode, an index postbyte and a 16-bit offset.
    fetch_bytes = 5
    address_bits = Builder.address_bits

    @staticmethod
    def effects(site: Site, data: bytes) -> Instruction:
        """Consume exactly one instruction from the beginning of data."""
        if not 0 <= site.pc.offset < 1 << M6809.address_bits:
            raise ValueError("PC outside 6809 address space")
        b = Builder(site, data)
        return b.finish(_lift(b))
