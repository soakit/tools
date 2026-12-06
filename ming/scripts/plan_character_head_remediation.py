"""Compatibility loader for the authoritative character module."""

import sys
from pathlib import Path

_TOOLS_ROOT = Path(__file__).resolve().parents[1]
if str(_TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(_TOOLS_ROOT))

from scripts._character_library_bridge import load_character_module

_module = load_character_module('plan_character_head_remediation')

if __name__ == "__main__":
    _main = getattr(_module, "main", None)
    raise SystemExit(_main() if callable(_main) else 0)

sys.modules[__name__] = _module
