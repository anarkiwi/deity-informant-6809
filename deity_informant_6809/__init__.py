"""6809 instruction effects over the Deity Informant IR."""

from ._ir import Registers
from .provider import M6809

FETCH_BYTES = M6809.fetch_bytes

__all__ = ["FETCH_BYTES", "M6809", "Registers"]
