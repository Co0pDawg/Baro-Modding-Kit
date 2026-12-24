"""Put each skill's scripts folder on sys.path so the tests import them as their CLIs do."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS = REPO_ROOT / "plugins" / "baro-modding" / "skills"
SUB_SCRIPTS = SKILLS / "baro-sub-edit" / "scripts"
UPDATE_SCRIPTS = SKILLS / "baro-update-mod" / "scripts"
PUBLISH_SCRIPTS = SKILLS / "baro-workshop-publish" / "scripts"
MODLIST_SCRIPTS = SKILLS / "baro-mod-list" / "scripts"

for folder in (SUB_SCRIPTS, UPDATE_SCRIPTS, PUBLISH_SCRIPTS, MODLIST_SCRIPTS):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))


def find_lua() -> str | None:
    """The first Lua on PATH with table.pack: a plain `lua` may be 5.1."""
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        for name in ("lua", "lua5.4", "lua5.3", "lua5.2"):
            lua = shutil.which(name, path=folder) if folder else None
            probe = "os.exit(table.pack and 0 or 1)"
            if lua and subprocess.run([lua, "-e", probe], check=False).returncode == 0:
                return lua
    return None
