"""Récupération du projet à analyser : dépôt Git (HTTPS), archive .zip ou dossier local."""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import uuid
import zipfile
from pathlib import Path

from . import config

_HTTPS_GIT = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?/[\w.\-~/]+?(\.git)?/?$")


class LoadError(Exception):
    """Erreur lisible par l'utilisateur (URL invalide, archive refusée...)."""


def new_project_dir() -> tuple[str, Path]:
    project_id = uuid.uuid4().hex[:12]
    path = config.WORK_DIR / "repos" / project_id
    path.mkdir(parents=True, exist_ok=True)
    return project_id, path


def _git(*args: str, cwd: Path | None = None, timeout: int = config.GIT_CLONE_TIMEOUT_S, binary=False):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    cmd = ["git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", *args]
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=timeout, check=False, text=not binary)


def load_git(url: str) -> tuple[str, Path]:
    url = url.strip()
    if not _HTTPS_GIT.match(url):
        raise LoadError("URL refusée : seuls les dépôts publics en https:// sont acceptés.")
    project_id, dest = new_project_dir()
    try:
        res = _git("clone", "--depth", "50", "--single-branch", "--", url, str(dest / "src"))
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise LoadError("Le clonage a pris trop de temps.") from exc
    if res.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        raise LoadError("Clonage impossible : " + (res.stderr.strip().splitlines() or ["erreur inconnue"])[-1])
    return project_id, dest / "src"


def load_zip(data: bytes) -> tuple[str, Path]:
    if len(data) > config.MAX_ZIP_BYTES:
        raise LoadError("Archive trop volumineuse (50 Mo maximum).")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise LoadError("Le fichier envoyé n'est pas une archive .zip valide.") from exc
    project_id, dest = new_project_dir()
    root = (dest / "src").resolve()
    root.mkdir()
    total = 0
    for info in zf.infolist():
        target = (root / info.filename).resolve()
        if root not in target.parents and target != root:
            raise LoadError(f"Chemin dangereux dans l'archive : {info.filename}")
        total += info.file_size
        if total > 5 * config.MAX_ZIP_BYTES:
            raise LoadError("Archive trop volumineuse une fois décompressée.")
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    # si l'archive contient un seul dossier racine, on l'utilise comme racine du projet
    entries = [p for p in root.iterdir() if not p.name.startswith(("__MACOSX", "."))]
    if len(entries) == 1 and entries[0].is_dir():
        return project_id, entries[0]
    return project_id, root


def load_local(path: str) -> tuple[str, Path]:
    if not config.ALLOW_LOCAL_PATHS:
        raise LoadError("L'analyse de dossiers locaux est désactivée (DOCAGENT_ALLOW_LOCAL=1 pour l'activer).")
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise LoadError(f"Dossier introuvable : {p}")
    return uuid.uuid4().hex[:12], p


def load_demo() -> tuple[str, Path]:
    """Projet bancaire de démonstration livré avec DocAgent (examples/bank_demo, code en anglais)."""
    return uuid.uuid4().hex[:12], config.ROOT / "examples" / "bank_demo"


def snapshot_at(root: Path, ref: str) -> Path | None:
    """Copie du projet tel qu'il était au commit `ref` (pour le mode incrémental)."""
    if not (root / ".git").exists() or not re.fullmatch(r"[\w.~^/-]{1,100}", ref) or ref.startswith("-"):
        return None
    res = _git("archive", "--format=tar", ref, cwd=root, binary=True)
    if res.returncode != 0 or not res.stdout:
        return None
    tmp = Path(tempfile.mkdtemp(prefix="docagent_ref_"))
    with tarfile.open(fileobj=io.BytesIO(res.stdout)) as tar:
        safe = [m for m in tar.getmembers() if not m.name.startswith(("/", "..")) and ".." not in Path(m.name).parts
                and (m.isfile() or m.isdir())]
        try:
            tar.extractall(tmp, members=safe, filter="data")
        except TypeError:  # Python < 3.11.4
            tar.extractall(tmp, members=safe)
    return tmp


def commit_count(root: Path) -> int:
    if not (root / ".git").exists():
        return 0
    res = _git("rev-list", "--count", "HEAD", cwd=root, timeout=20)
    try:
        return int(res.stdout.strip())
    except ValueError:
        return 0
