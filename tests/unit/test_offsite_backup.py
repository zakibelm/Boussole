"""infra/deploy/offsite.sh : copie chiffrée, vérifiée, et rien n'est effacé en cas d'échec.

`rclone` est remplacé par un double : aucun réseau.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "infra" / "deploy" / "offsite.sh"
REMOTE = "coffre,remote='stockage:Dossier':"
STAMP = "20261227T020001Z"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="script bash, testé sous Linux (CI)"
)

FAKE_RCLONE = """#!/bin/sh
if [ "$1" = config ]; then echo "type = {kind}"; exit 0; fi
echo "$@" >> "{log}"
[ "$1" = "{fails}" ] && exit 1
exit 0
"""


def _run(
    tmp_path: Path, kind: str = "crypt", fails: str = "", remote: str = REMOTE, age_h: int = 1
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    log = tmp_path / "log"
    fake = tmp_path / "bin" / "rclone"
    fake.parent.mkdir()
    fake.write_text(FAKE_RCLONE.format(kind=kind, log=log, fails=fails))
    fake.chmod(0o755)
    backup = tmp_path / "backups" / STAMP
    backup.mkdir(parents=True)
    (backup / "boussole.db").write_text("base")
    then = time.time() - age_h * 3600
    os.utime(backup, (then, then))
    (tmp_path / "boussole.env").write_text(f"BOUSSOLE_OFFSITE_REMOTE={remote}\n")
    env = {
        "PATH": f"{fake.parent}:{os.environ['PATH']}",
        "BOUSSOLE_HOME": str(tmp_path),
        "BOUSSOLE_BACKUPS": str(tmp_path / "backups"),
    }
    bash = shutil.which("bash") or "/bin/bash"
    result = subprocess.run(  # noqa: S603
        [bash, str(SCRIPT)], env=env, capture_output=True, text=True, check=False
    )
    return result, log.read_text().splitlines() if log.exists() else []


def test_copy_is_verified_before_anything_is_deleted(tmp_path: Path) -> None:
    result, calls = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert [c.split()[0] for c in calls] == ["copy", "check", "delete", "rmdirs"]
    assert f"{REMOTE}{STAMP}" in calls[0] and "--download" in calls[1]
    assert "--min-age 30d" in calls[2]


@pytest.mark.parametrize("step", ["copy", "check"])
def test_a_failed_copy_deletes_nothing(tmp_path: Path, step: str) -> None:
    result, calls = _run(tmp_path, fails=step)
    assert result.returncode != 0
    assert not any(c.startswith("delete") for c in calls)


@pytest.mark.parametrize(
    ("options", "code"),
    [({"kind": "drive"}, 3), ({"remote": ""}, 2), ({"age_h": 30}, 4)],
)
def test_clear_missing_or_stale_is_refused(
    tmp_path: Path, options: dict[str, object], code: int
) -> None:
    result, calls = _run(tmp_path, **options)  # type: ignore[arg-type]
    assert result.returncode == code and "ERREUR" in result.stderr
    assert calls == []
