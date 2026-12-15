"""`setup_steamworks.ps1`: a zip that does not match the pinned SHA-256 installs nothing.

Needs PowerShell 7 (`pwsh`); without it the test skips. Nothing is downloaded: -ZipPath points at a local file.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import zipfile

from conftest import PUBLISH_SCRIPTS
import pytest

PWSH = shutil.which("pwsh")


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 (pwsh) is not installed")
def test_wrong_zip_is_refused(tmp_path: Path) -> None:
    fake = tmp_path / "fake.zip"
    with zipfile.ZipFile(fake, "w") as archive:
        archive.writestr("Windows-x64/Steamworks.NET.dll", b"not the real one")
        archive.writestr("Windows-x64/steam_api64.dll", b"not the real one")
    dest = tmp_path / "lib"
    result = subprocess.run(
        [str(PWSH), "-NoProfile", "-NonInteractive", "-File", str(PUBLISH_SCRIPTS / "setup_steamworks.ps1"),
         "-ZipPath", str(fake), "-Destination", str(dest)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )  # fmt: skip
    assert result.returncode != 0
    assert "hash mismatch" in result.stderr + result.stdout
    assert not dest.exists()
