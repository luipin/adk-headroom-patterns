"""Helper to import standalone POC modules cleanly in a shared pytest session.

Each POC directory is intentionally self-contained (with its own `app/` package
and `demo.py` entrypoint so `adk web` and `uv run python .../demo.py` work
directly inside each POC). When pytest collects all 5 POCs in a single process,
this loader isolates `sys.modules` so `demo`, `app`, and `server` never collide
across POCs.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def load_poc_module(poc_dir: Path, rel_file: str, module_alias: str) -> ModuleType:
    """Loads `poc_dir / rel_file` cleanly without cross-POC `sys.modules` collisions."""
    poc_str = str(poc_dir.resolve())

    # Evict stale `app`, `server`, or `demo` modules belonging to a different POC.
    for mod_name in list(sys.modules):
        if mod_name in {"app", "server", "demo"} or mod_name.startswith(("app.", "server.")):
            mod = sys.modules.get(mod_name)
            mod_file = getattr(mod, "__file__", "") or ""
            if not mod_file.startswith(poc_str):
                sys.modules.pop(mod_name, None)

    if poc_str in sys.path:
        sys.path.remove(poc_str)
    sys.path.insert(0, poc_str)

    file_path = poc_dir / rel_file
    spec = importlib.util.spec_from_file_location(module_alias, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load spec for {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_alias] = module
    spec.loader.exec_module(module)
    return module
