import os
import sys
import tempfile
from pathlib import Path

# Configuration de test : hors ligne, dossiers locaux autorisés, dossier de travail temporaire
os.environ.setdefault("DOCAGENT_OFFLINE", "1")
os.environ.setdefault("DOCAGENT_ALLOW_LOCAL", "1")
os.environ.setdefault("DOCAGENT_WORK_DIR", tempfile.mkdtemp(prefix="docagent_test_"))
os.environ.setdefault("DOCAGENT_MODEL_DIR", str(Path(tempfile.mkdtemp()) / "pas_de_modele"))

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEMO = ROOT / "examples" / "banque_demo"
