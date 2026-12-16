"""Génère training/docagent_kaggle.ipynb à partir des scripts du dépôt.

Le notebook est autonome : il contient une copie des scripts (cellules %%writefile),
il n'a donc pas besoin de cloner le dépôt. Relancer ce script après toute
modification de docagent/textproc.py ou de training/*.py :

    python tools/build_kaggle_notebook.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EMBEDDED = [
    "docagent/__init__.py",
    "docagent/textproc.py",
    "training/prepare_data.py",
    "training/train_codet5.py",
    "training/evaluate_model.py",
]
CSV_URL = "https://raw.githubusercontent.com/ilyas701/projet/main/data/2_evaluation_test/dataset_documentation_code.csv"


def md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(keepends=True)}


def code(text: str) -> dict:
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": text.strip("\n").splitlines(keepends=True)}


def build() -> dict:
    cells = [
        md("""
# DocAgent : fine-tuning de CodeT5-small (projet 14)

Ce notebook entraîne **notre propre modèle** : à partir du code d'une fonction Python,
il génère le résumé de sa docstring.

- **Modèle de départ** : `Salesforce/codet5-small` (environ 60 millions de paramètres)
- **Données** : CodeXGLUE code-to-text, partie Python (`google/code_x_glue_ct_code_to_text`)
- **Test** : notre dataset (`data/2_evaluation_test/dataset_documentation_code.csv`), dont les projets sont exclus de l'entraînement

## Avant de lancer
1. **Settings → Accelerator → GPU T4 x2**
2. **Settings → Internet → On** (compte Kaggle vérifié par téléphone)
3. Pour que l'entraînement continue même si vous fermez la page :
   **Save Version → Save & Run All (Commit)**. Le résultat apparaît ensuite dans l'onglet *Output*.
"""),
        code("!nvidia-smi\nimport torch, transformers\nprint('torch', torch.__version__, '| transformers', transformers.__version__, '| GPU :', torch.cuda.device_count())"),
        code("!pip install -q rouge-score\n!mkdir -p docagent training data/2_evaluation_test models reports"),
        md("## 1. Scripts du projet\nCopie des scripts du dépôt GitHub (générée par `tools/build_kaggle_notebook.py`)."),
    ]
    for rel in EMBEDDED:
        body = f"%%writefile {rel}\n" + (ROOT / rel).read_text(encoding="utf-8")
        cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                      "source": body.splitlines(keepends=True)})

    cells += [
        md("## 2. Préparation des données\nTéléchargement, nettoyage, exclusion des projets de notre jeu de test."),
        code("!python training/prepare_data.py --out data/codet5"),
        md("""
## 3. Test rapide (≈ 2 à 5 minutes)
On entraîne sur 2 000 exemples pour mesurer la vitesse, puis on estime la durée de l'entraînement complet.
"""),
        code("!python training/train_codet5.py --data_dir data/codet5 --output_dir models/test_rapide "
             "--max_train_samples 2000 --epochs 1 --max_eval_samples 200"),
        code("""
import json
r = json.load(open("models/test_rapide/training_report.json"))
MAX_TRAIN, EPOCHS = 100_000, 3
estimation = r["duree_minutes"] / r["exemples_entrainement"] * MAX_TRAIN * EPOCHS
print(f"Test rapide : {r['duree_minutes']} min pour {r['exemples_entrainement']} exemples")
print(f"Estimation pour {MAX_TRAIN} exemples x {EPOCHS} epochs : environ {estimation:.0f} minutes (+ évaluations)")
"""),
        md("""
## 4. Entraînement complet
Paramètres modifiables ci-dessous. `FP16 = True` va environ deux fois plus vite sur T4 ;
si le journal affiche `perte = nan`, remettez `False` et relancez.
En cas de coupure, relancez la cellule en ajoutant `--resume`.
"""),
        code("""
MAX_TRAIN = 100_000   # nombre d'exemples d'entraînement (max ≈ 240 000)
EPOCHS = 3
BATCH = 32
FP16 = False

flags = "--fp16" if FP16 else ""
!python training/train_codet5.py --data_dir data/codet5 --output_dir models/docagent-codet5 --max_train_samples {MAX_TRAIN} --epochs {EPOCHS} --batch_size {BATCH} {flags}
"""),
        md("## 5. Évaluation sur notre dataset\nComparaison avec une méthode de base qui résume à partir du nom de la fonction."),
        code(f"!wget -q {CSV_URL} -O data/2_evaluation_test/dataset_documentation_code.csv\n"
             "!python training/evaluate_model.py --model_dir models/docagent-codet5 "
             "--csv data/2_evaluation_test/dataset_documentation_code.csv --out reports"),
        md("## 6. Récupérer le modèle"),
        code("""
import shutil
shutil.rmtree("models/docagent-codet5/checkpoints", ignore_errors=True)
shutil.rmtree("models/test_rapide", ignore_errors=True)
shutil.copy("reports/evaluation_modele.json", "models/docagent-codet5/")
shutil.make_archive("/kaggle/working/docagent-codet5", "zip", "models/docagent-codet5")
shutil.rmtree("data/codet5", ignore_errors=True)   # inutile dans les sorties
print("Archive prête : /kaggle/working/docagent-codet5.zip")
"""),
        md("""
### Installer le modèle dans le projet
1. Onglet **Output** → télécharger `docagent-codet5.zip`.
2. Le décompresser dans le dossier `models/docagent-codet5/` du projet
   (on doit y trouver `config.json`, `model.safetensors`, `tokenizer.json`...).
3. Relancer l'API : la barre latérale affiche **« Modèle : CodeT5 fine-tuné chargé »**.
"""),
    ]
    for i, cell in enumerate(cells):
        cell["id"] = f"cell-{i:02d}"
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
            "kaggle": {"accelerator": "nvidiaTeslaT4", "isInternetEnabled": True, "isGpuEnabled": True},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


if __name__ == "__main__":
    out = ROOT / "training" / "docagent_kaggle.ipynb"
    out.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Notebook écrit : {out}")
