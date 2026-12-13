"""Test helpers allowing protocol, DNS resolver, and proxy modules to be tested without Home Assistant installed."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types

COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "litter_robot_local"
)


def _register_pure_modules() -> None:
    """Register pure-Python integration submodules without importing HA in __init__.py."""
    if "litter_robot_local_pure" in sys.modules:
        return

    pkg = types.ModuleType("litter_robot_local_pure")
    pkg.__path__ = [str(COMPONENT_DIR)]
    sys.modules["litter_robot_local_pure"] = pkg

    for name in ("const", "protocol", "dns_resolver", "proxy"):
        full_name = f"litter_robot_local_pure.{name}"
        spec = importlib.util.spec_from_file_location(
            full_name, COMPONENT_DIR / f"{name}.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[full_name] = module
        spec.loader.exec_module(module)


_register_pure_modules()
