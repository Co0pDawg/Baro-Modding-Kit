"""Put each skill's scripts folder on sys.path so the tests import them as their CLIs do."""

from __future__ import annotations

from pathlib import Path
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
