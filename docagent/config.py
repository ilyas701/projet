"""Configuration centrale, surchargeable par variables d'environnement."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Modèle fine-tuné (dossier produit par training/train_codet5.py)
MODEL_DIR = Path(os.getenv("DOCAGENT_MODEL_DIR", ROOT / "models" / "docagent-codet5"))

# Modèle d'embeddings du RAG (multilingue : questions en français, code en anglais)
EMBEDDING_MODEL = os.getenv(
    "DOCAGENT_EMBEDDING_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)

# Mode hors ligne : pas de téléchargement de modèle d'embeddings (tests, CI)
OFFLINE = os.getenv("DOCAGENT_OFFLINE", "0") == "1"

# Dossier de travail : dépôts clonés, base vectorielle
WORK_DIR = Path(os.getenv("DOCAGENT_WORK_DIR", ROOT / ".docagent"))

# Autorise l'analyse d'un dossier local (tests, démo). Désactivé par défaut côté API.
ALLOW_LOCAL_PATHS = os.getenv("DOCAGENT_ALLOW_LOCAL", "0") == "1"

# Limites de sécurité
MAX_PY_FILES = int(os.getenv("DOCAGENT_MAX_FILES", "2000"))
MAX_FILE_BYTES = 1_000_000
MAX_ZIP_BYTES = 50 * 1024 * 1024
GIT_CLONE_TIMEOUT_S = 120

# Dossiers ignorés lors de l'analyse
EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "venv", ".venv", "env", ".env", "node_modules",
    "__pycache__", "build", "dist", ".tox", ".nox", ".mypy_cache", ".pytest_cache",
    "site-packages", ".eggs", ".docagent",
}
TEST_DIRS = {"tests", "test", "testing"}

# Génération
MAX_SOURCE_TOKENS = 256
MAX_SUMMARY_TOKENS = 64
MAX_GENERATION_ATTEMPTS = 3
