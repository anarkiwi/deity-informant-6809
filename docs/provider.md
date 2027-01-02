# 6809 instruction effects

`M6809` subclasses the IR `Provider` and declares `name`, `register_bytes`, `fetch_bytes`
and `address_bits`. `M6809.effects(site, data)` implements the IR v1 `InstructionEffects` protocol.
Supply consecutive bytes in fetch order, including any wrapping tail at
address zero. `FETCH_BYTES` is the longest encoding. The provider consumes one
instruction and preserves the site's mapping and variant. A truncated instruction
raises the IR's `Truncated`, a `ValueError`, and an out-of-range PC raises `ValueError`.

## Supported encodings

All documented opcodes, index postbytes and equal-width EXG and TFR pairs are
supported except SYNC, CWAI, RTI, SWI, SWI2 and SWI3, which need an interrupt
model. Those, undefined opcodes and postbytes, and register pairs of unequal width
raise `NotImplementedError`.

The [programming manual](https://archive.org/details/mc6809mc6809e8bitmicroprocessorprogrammingmanualmotorolainc.1981)
leaves some condition codes undefined. DAA clears V. SUB, SBC, CMP, NEG, ASR and
ASL leave H. The effects omit cycle timing and dummy bus cycles, except for the
read CLR makes of the byte it clears, which a device can observe.

## IR conventions

* `Registers` packs D, X, Y, U and S as little-endian words, then DP and CC, into
  the register space `r`. The first bytes are therefore B and A.
* Memory words are big-endian. The most significant byte is read or written first,
  at the lower address. Pushes store the least significant byte first, downwards.
* Constants in `c` keep the addresses of their operand bytes as origins, in the
  order of the value's bytes. A 16-bit operand's origins thus descend.
* Addresses wrap modulo 65536. Fetch spans split at zero. Fetches precede data
  accesses in operation and ordinal order. Data and stack accesses use memory `m`.
* JMP, BSR, LBSR and JSR with a constant address use `aux` of BRANCH or CALL.
  CALL's input is the saved address. A computed JSR pushes and ends with
  BRANCHIND. RTS and a pull of PC end with RETURN. PC as the target of EXG or TFR
  is a BRANCHIND.

## Verification

The [tests](../tests/test_provider.py) check the provider with the IR's conformance
suite, execute the emitted operations on the IR's reference interpreter and compare
registers, memory and accesses with the independent
[MC6809](https://pypi.org/project/MC6809/) emulator for every opcode, index
postbyte and register pair. The emulator differs from the manual in the sign
extension of SEX and the pointer PSHU and PULU name by bit 6. Tests of the
manual's results cover these.
