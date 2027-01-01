"""Evaluate the projected state and bus accesses in provider tests."""

from operator import add, and_, eq, lshift, lt, mul, ne, or_, rshift, sub, xor

BINARY = {
    "INT_ADD": add,
    "INT_SUB": sub,
    "INT_OR": or_,
    "INT_LEFT": lshift,
    "INT_NOTEQUAL": ne,
    "INT_AND": and_,
    "INT_XOR": xor,
    "INT_RIGHT": rshift,
    "INT_EQUAL": eq,
    "INT_LESS": lt,
    "INT_MULT": mul,
}


def execute(ins, registers, ram):
    """Run one instruction. Return the next PC and its data accesses in order."""
    spaces = {
        "r": registers,
        "u": bytearray(sum(op.output.width for op in ins.operations if op.output is not None)),
    }
    accesses = {a.operation: a for a in ins.accesses if a.direction != "fetch"}
    trace = []

    def get(value):
        if value.space == "c":
            return value.offset
        start = value.offset
        return int.from_bytes(spaces[value.space][start : start + value.width], "little")

    def put(dst, result):
        data = (result % (1 << (8 * dst.width))).to_bytes(dst.width, "little")
        spaces[dst.space][dst.offset : dst.offset + dst.width] = data

    for i, op in enumerate(ins.operations):
        args = tuple(map(get, op.inputs))
        if op.opcode in {"BRANCH", "CALL"}:
            return op.aux, trace
        if op.opcode == "CBRANCH":
            if args[0]:
                return op.aux, trace
        elif op.opcode in {"RETURN", "BRANCHIND"}:
            return args[0], trace
        elif i in accesses:
            access = accesses[i]
            assert get(access.address) == args[0] and access.width == 1
            trace.append((access.direction, args[0]))
            if access.direction == "write":
                ram[args[0]] = args[1]
            else:
                put(op.output, ram[args[0]])
        elif op.opcode in {"COPY", "INT_ZEXT"}:
            put(op.output, args[0])
        else:
            put(op.output, BINARY[op.opcode](*args))
    return (ins.site.pc.offset + sum(s.length for s in ins.bytes)) % 65536, trace
