"""Execute the emitted operations and compare them to an independent 6809 core."""

from random import Random

import pytest
from deity_informant_ir import Address, InstructionEffects, Site, reference as ir
from deity_informant_ir.provider import Truncated
from deity_informant_ir.testing import conform

from deity_informant_6809 import FETCH_BYTES, M6809, Registers

from .reference import step

PROVIDER: InstructionEffects = M6809()
IMAGE = Random(6809).randbytes(65536)
CC_V = 2
CLEAR = {0x0F, 0x6F, 0x7F}
STACK = {0x17, 0x34, 0x35, 0x36, 0x37, 0x39, 0x8D, 0x9D, 0xAD, 0xBD}
#: The emulator does not extend the sign into A, and names U for the other stack of PSHU.
SEX, PSHU, PULU = 0x1D, 0x36, 0x37
RMW = (0, 3, 4, 6, 7, 8, 9, 10, 12, 13, 15)
UNARY = {16 * m + k for m in (0, 4, 5, 6, 7) for k in RMW} | {0x0E, 0x6E, 0x7E}
LOW = {0x12, 0x16, 0x17, 0x19, 0x1A, 0x1C, 0x1D, 0x1E, 0x1F, *range(0x20, 0x38), 0x39, 0x3A, 0x3D}
HIGH = set(range(0x80, 0x100)) - {0x87, 0x8F, 0xC7, 0xCD, 0xCF}
PAGE2 = {*range(0x21, 0x30)} | {16 * m + k for m in range(8, 12) for k in (3, 12, 14, 15)}
PAGE2 |= {16 * m + k for m in range(12, 16) for k in (14, 15)}
PAGE2 -= {0x8F, 0xCF}
PAGE3 = {16 * m + k for m in range(8, 12) for k in (3, 12)}
ENCODINGS = [bytes((c,)) for c in sorted(UNARY | LOW | HIGH)]
ENCODINGS += [bytes((0x10, c)) for c in sorted(PAGE2)] + [bytes((0x11, c)) for c in sorted(PAGE3)]


def _site(pc):
    return Site(Address("m", pc), "flat", 0)


def _execute(pc, file, ram):
    """Run the instruction at ``pc`` on the reference interpreter. Return the next PC and its
    data accesses in order."""
    trace = []

    def bus(access, address, value=None):
        trace.append((access.direction, address))
        if value is not None:
            ram[address] = value
        return ram[address]

    target, _ = ir.step(ir.decode(M6809, ram, pc), file, bus, len(ram))
    return target, trace


def _run(data, registers, pc=0x4000, patches=()):
    memory = bytearray(IMAGE)
    for address, value in patches:
        memory[address] = value
    for i, value in enumerate(data):
        memory[(pc + i) % 65536] = value
    file, ram = bytearray(registers.pack()), bytearray(memory)
    target, trace = _execute(pc, file, ram)
    return memory, (target, Registers.unpack(bytes(file)), bytes(ram), trace)


def _compare(data, registers, pc=0x4000):
    """Equal the emulator, which omits CLR's read, pushes words in one access and has its own
    value for V after DAA."""
    memory, (target, file, ram, trace) = _run(data, registers, pc)
    after, expected, stored, accesses = step(pc, registers, memory)
    context = data.hex(), registers
    if data[0] in CLEAR:
        address = trace[-1][1]
        assert trace[-2:] == [("read", address), ("write", address)], context
        del trace[-2]
    if data[0] == 0x19:
        file, expected = (r._replace(cc=r.cc & ~CC_V) for r in (file, expected))
    assert (target, file, ram) == (after, expected, stored), context
    if data[0] not in STACK:
        fetched = _fetched(data, pc)
        assert trace == [t for t in accesses if t[1] not in fetched], context


def _fetched(data, pc):
    length = sum(s.length for s in PROVIDER.effects(_site(pc), data).bytes)
    return {(pc + i) % 65536 for i in range(length)}


def _states(random, count):
    for _ in range(count):
        words = (random.randrange(65536) for _ in range(5))
        yield Registers(*words, random.randrange(256), random.randrange(256))


def _lifted(data):
    try:
        PROVIDER.effects(_site(0), data)
    except NotImplementedError:
        return False
    return True


def test_encodings():
    """Every documented opcode and no other, except those that need interrupts."""
    bases = [bytes((c,)) for c in range(256) if c not in (0x10, 0x11)]
    bases += [bytes((page, c)) for page in (0x10, 0x11) for c in range(256)]
    assert {b for b in bases if _lifted(b + bytes(3))} == set(ENCODINGS)


@pytest.mark.parametrize("encoding", ENCODINGS, ids=bytes.hex)
def test_encoding(encoding):
    random = Random(encoding.hex())
    for registers in _states(random, 24):
        data = encoding + random.randbytes(3)
        other = encoding[0] in (PSHU, PULU) and data[1] & 0x40
        if encoding[0] != SEX and not other and _lifted(data):
            _compare(data, registers)


@pytest.mark.parametrize("post", range(256))
def test_index_postbyte(post):
    """LDX, JMP and JSR for each mode, whose register may also be the pointer."""
    random = Random(post)
    data = bytes((post,)) + random.randbytes(2)
    mode, indirect = post & 15, post & 16
    undefined = post >= 0x80 and (
        mode in (7, 10, 14) or (indirect and mode in (0, 2)) or (mode == 15 and post != 0x9F)
    )
    assert _lifted(b"\xae" + data) is not undefined
    if not undefined:
        for opcode in (b"\xae", b"\x6e", b"\xad", b"\x10\xee", b"\xef"):
            for registers in _states(random, 4):
                _compare(opcode + data, registers)


@pytest.mark.parametrize("opcode", (0x1E, 0x1F))
def test_register_pairs(opcode):
    words, halves = range(6), range(8, 12)
    for post in range(256):
        data = bytes((opcode, post))
        pair = {post >> 4, post & 15}
        assert _lifted(data) is (pair <= set(words) or pair <= set(halves))
        if _lifted(data):
            for registers in _states(Random(post), 2):
                _compare(data, registers)


@pytest.mark.parametrize("push,pull,own", ((0x34, 0x35, "s"), (0x36, 0x37, "u")))
def test_stack_order(push, pull, own):
    """The manual's stacking order: PC, the other pointer, Y, X, DP, B, A and CC downwards."""
    before = Registers(0x1122, 0x3344, 0x5566, 0x7788, 0x7788, 0x99, 0xAA)._replace(**{own: 0x6000})
    _, (target, file, ram, trace) = _run(bytes((push, 0xFF)), before)
    assert target == 0x4002 and file == before._replace(**{own: 0x5FF4})
    assert ram[0x5FF4:0x6000] == bytes.fromhex("aa 11 22 99 33 44 55 66 77 88 40 02")
    assert trace == [("write", a) for a in range(0x5FFF, 0x5FF3, -1)]
    patches = [(a, ram[a]) for a in range(0x5FF4, 0x6000)]
    blank = Registers()._replace(**{own: 0x5FF4})
    _, (target, file, _, trace) = _run(bytes((pull, 0xFF)), blank, 0x5000, patches)
    assert target == 0x4002 and file == before
    assert trace == [("read", a) for a in range(0x5FF4, 0x6000)]


@pytest.mark.parametrize("code", ("8d 10", "17 00 10", "9d 10", "ad 84", "bd 12 34"))
def test_call_return(code):
    data = bytes.fromhex(code)
    _, (_, file, ram, trace) = _run(data, Registers(s=0x1), pc=0x12FD)
    assert file.s == 0xFFFF and trace == [("write", 0), ("write", 0xFFFF)]
    assert (ram[0xFFFF] << 8 | ram[0]) == 0x12FD + len(data)
    patches = ((0xFFFF, ram[0xFFFF]), (0, ram[0]))
    _, (target, file, *_) = _run(b"\x39", file, patches=patches)
    assert target == 0x12FD + len(data) and file.s == 1


@pytest.mark.parametrize(
    "low,word,flags", ((0x00, 0x0000, 4), (0x7F, 0x007F, 0), (0x80, 0xFF80, 8), (0xFF, 0xFFFF, 8))
)
def test_sign_extend(low, word, flags):
    _, (_, file, *_) = _run(b"\x1d", Registers(d=0x5500 | low, cc=0xF3))
    assert file == Registers(d=word, cc=0xF3 | flags)


@pytest.mark.parametrize("value", range(256))
def test_decimal_adjust(value):
    for cc in (0x00, 0x01, 0x20, 0x21):
        _compare(b"\x19", Registers(d=value << 8, cc=cc))


def test_byte_arithmetic():
    """Each flag of the carrying and complementing operations over the operand corners."""
    corners = (0x00, 0x01, 0x0F, 0x10, 0x7F, 0x80, 0xFE, 0xFF)
    for code in (0x80, 0x82, 0x89, 0x8B, 0x40, 0x46, 0x49, 0x4A, 0x4C, 0x3D):
        for left in corners:
            for right in corners:
                for cc in (0x00, 0xFF):
                    data = bytes((code, right)) if code >= 0x80 else bytes((code,))
                    _compare(data, Registers(d=left << 8 | right, cc=cc))


@pytest.mark.parametrize(
    "pc,data", ((-1, b"\x12"), (65536, b"\x12"), (0, b""), (0, b"\x10"), (0, b"\xbd\x12"))
)
def test_malformed(pc, data):
    with pytest.raises(ValueError):
        PROVIDER.effects(_site(pc), data)


@pytest.mark.parametrize("data", ("13", "3b", "3c ef", "3f", "10 3f", "11 3f"))
def test_interrupts(data):
    with pytest.raises(NotImplementedError, match="interrupt model"):
        PROVIDER.effects(_site(0), bytes.fromhex(data))


def test_wrapping_fetch_and_origins():
    """LDS [$8001,PC] splits its bytes, and its constant keeps the operand's addresses."""
    ins = PROVIDER.effects(_site(0xFFFD), bytes.fromhex("10 ee 9d 80 01"))
    assert sum(s.length for s in ins.bytes) == FETCH_BYTES
    assert [(s.start.offset, s.length) for s in ins.bytes] == [(0xFFFD, 3), (0, 2)]
    roles = [a.role for a in ins.accesses if a.direction == "fetch"]
    assert roles == ["opcode"] * 2 + ["operand"] * 3
    pointer = ins.accesses[FETCH_BYTES]
    assert (pointer.operation, pointer.ordinal, pointer.address.offset) == (0, FETCH_BYTES, 0x8003)
    assert [a.offset for a in pointer.address.origins] == [1, 0]
    assert ins.operations[-1].aux == 2


def test_program():
    """A subroutine sums a table through an indexed pointer, as the emulator does."""
    code = bytes.fromhex(
        "8e 40 30"  # LDX #table
        "cc 00 00"  # LDD #0
        "10 8e 00 08"  # LDY #8
        "8d 05"  # BSR add
        "31 3f"  # LEAY -1,Y
        "26 fa"  # BNE to the BSR
        "12"  # NOP
        "34 10"  # PSHS X
        "e3 81"  # ADDD ,X++
        "1f 03"  # TFR D,U
        "35 04"  # PULS B
        "1f 30"  # TFR U,D
        "32 61"  # LEAS 1,S
        "39"  # RTS
    )
    memory = bytearray(IMAGE)
    memory[0x4000 : 0x4000 + len(code)] = code
    file, pc = bytearray(Registers(s=0x6000).pack()), 0x4000
    expected, theirs = Registers(s=0x6000), bytes(memory)
    while pc != 0x4010:
        target, expected, theirs, _ = step(pc, expected, theirs)
        pc, _ = _execute(pc, file, memory)
        assert (pc, Registers.unpack(bytes(file)), bytes(memory)) == (target, expected, theirs)
    table = [int.from_bytes(IMAGE[a : a + 2], "big") for a in range(0x4030, 0x4040, 2)]
    assert expected.d == sum(table) % 65536


def _encodings():
    """Each opcode, index postbyte, register pair and full stack list that is lifted."""
    bases = ENCODINGS + [bytes((0xAE, post)) for post in range(256)]
    bases += [bytes((code, post)) for code in (0x1E, 0x1F) for post in range(256)]
    bases += [bytes((code, 0xFF)) for code in range(0x34, 0x38)]
    for data in (base + bytes(3) for base in bases):
        if _lifted(data):
            yield ir.decode(M6809, data, 0).code


def test_conformance():
    seen = conform(M6809, _encodings())
    assert {"LOAD", "STORE", "CALL", "RETURN", "BRANCHIND", "CBRANCH", "INT_MULT"} <= set(seen)


@pytest.mark.parametrize("data", ("", "10", "bd 12", "10 ee 9d 80", "34"))
def test_truncated(data):
    with pytest.raises(Truncated):
        PROVIDER.effects(_site(0), bytes.fromhex(data))
