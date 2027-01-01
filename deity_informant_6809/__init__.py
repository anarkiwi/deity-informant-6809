"""6809 instruction effects over the Deity Informant IR."""

from ._ir import FETCH_BYTES, Registers
from .provider import M6809

__all__ = ["FETCH_BYTES", "M6809", "Registers"]
