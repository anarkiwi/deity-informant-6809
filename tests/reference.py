"""The independent MC6809 emulator over the provider's register file."""

from MC6809.components.cpu6809 import CPU
from MC6809.core.configs import BaseConfig

from deity_informant_6809 import Registers

NAMES = ("index_x", "index_y", "user_stack_pointer", "system_stack_pointer", "direct_page")


class Bus:
    """Flat RAM that records the emulator's data accesses, most significant byte first."""

    def __init__(self):
        self.data = bytearray(65536)
        self.trace = []
        self.cpu = None

    def read_byte(self, address):
        self.trace.append(("read", address % 65536))
        return self.data[address % 65536]

    def read_word(self, address):
        high = self.read_byte(address)
        return high << 8 | self.read_byte(address + 1)

    def write_byte(self, address, value):
        self.trace.append(("write", address % 65536))
        self.data[address % 65536] = value

    def write_word(self, address, value):
        self.write_byte(address, value >> 8)
        self.write_byte(address + 1, value & 0xFF)


_BUS = Bus()
_CPU = CPU(_BUS, BaseConfig({"trace": False, "verbosity": None}))


def step(pc, registers, memory):
    """Run one instruction. Return the next PC, registers, memory and bus accesses."""
    _BUS.data[:] = memory
    d, *words, cc = registers
    _CPU.accu_d.set(d)
    for name, value in zip(NAMES, words, strict=True):
        getattr(_CPU, name).set(value)
    _CPU.set_cc(cc)
    _CPU.program_counter.set(pc)
    _BUS.trace = []
    _CPU.get_and_call_next_op()
    words = (getattr(_CPU, name).value for name in NAMES)
    after = Registers(_CPU.accu_d.value, *words, _CPU.get_cc_value())
    return _CPU.program_counter.value % 65536, after, bytes(_BUS.data), _BUS.trace
