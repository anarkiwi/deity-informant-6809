# Deity Informant 6809

A Python 3.12+ instruction provider for the [Motorola 6809](docs/provider.md).
It emits instructions and ordered access sites in
[Deity Informant IR](https://github.com/anarkiwi/deity-informant-ir).

```sh
pip install -e '.[dev]'
pytest -n auto --dist=worksteal --cov=deity_informant_6809 --cov-fail-under=86
```

```python
from deity_informant_ir import Address, Site
from deity_informant_6809 import M6809

site = Site(Address("m", 0x1000), "flat", 0)
instruction = M6809.effects(site, bytes.fromhex("20 fe"))
assert instruction.operations[-1].aux == 0x1000
```

[Deity Informant](https://github.com/anarkiwi/deity-informant) builds flat programs
from these effects, with `Registers` as the register file and `FETCH_BYTES` as the
instruction window, and compiles them to C99. The [provider guide](docs/provider.md)
covers the register file, unsupported instructions and verification.
