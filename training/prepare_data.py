"""Prépare les données d'entraînement : paires (code Python -> résumé de docstring).

Source : CodeXGLUE code-to-text, partie Python (dérivée de CodeSearchNet),
https://huggingface.co/datasets/google/code_x_glue_ct_code_to_text

Étapes :
1. téléchargement depuis Hugging Face (format parquet) ;
2. code : docstring et commentaires retirés, espaces compactés (docagent.textproc) ;
3. cible : premier paragraphe de la docstring, sans champs :param:/Args: ;
4. filtrage : cibles de 3 à 48 mots, code non vide, doublons retirés ;
5. exclusion des dépôts utilisés dans notre jeu de test (évite la fuite de données) ;
6. sauvegarde en parquet : train / validation / test.

Usage : python training/prepare_data.py --out data/codet5
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docagent.textproc import clean_summary, normalize_code  # noqa: E402

# Projets de notre jeu de test (data/2_evaluation_test/dataset_documentation_code.csv) : exclus de l'entraînement
EXCLUDED_REPOS = ("flask", "httpx", "fastapi", "click", "psf/requests", "kennethreitz/requests", "requests/requests")


def convert(example: dict) -> dict:
    target = clean_summary(example.get("docstring") or "")
    if not target and example.get("docstring_tokens"):
        target = " ".join(example["docstring_tokens"])
    return {"source": normalize_code(example.get("code") or ""), "target": target}


def keep(example: dict, min_words: int, max_words: int) -> bool:
    n = len(example["target"].split())
    return min_words <= n <= max_words and len(example["source"]) >= 20


def is_excluded(repo: str) -> bool:
    repo = (repo or "").lower()
    return any(name in repo for name in EXCLUDED_REPOS)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default="google/code_x_glue_ct_code_to_text")
    ap.add_argument("--config", default="python")
    ap.add_argument("--out", default="data/codet5")
    ap.add_argument("--min_words", type=int, default=3)
    ap.add_argument("--max_words", type=int, default=48)
    ap.add_argument("--max_per_split", type=int, default=0, help="0 = tout garder (utile pour un test rapide)")
    ap.add_argument("--num_proc", type=int, default=2)
    args = ap.parse_args()

    from datasets import load_dataset

    raw = load_dataset(args.dataset, args.config)
    process(raw, Path(args.out), args.min_words, args.max_words, args.max_per_split, args.num_proc,
            source=f"{args.dataset} ({args.config})")


def process(raw, out: Path, min_words: int = 3, max_words: int = 48, max_per_split: int = 0,
            num_proc: int = 1, source: str = "") -> dict:
    """Nettoie un DatasetDict (colonnes code, docstring, repo) et écrit les fichiers parquet."""
    import pandas as pd

    out.mkdir(parents=True, exist_ok=True)
    report = {"source": source, "splits": {}}

    for split, ds in raw.items():
        if max_per_split:
            ds = ds.select(range(min(max_per_split, len(ds))))
        n0 = len(ds)
        if "repo" in ds.column_names:
            ds = ds.filter(lambda ex: not is_excluded(ex["repo"]), num_proc=num_proc)
        n_repo = len(ds)
        ds = ds.map(convert, remove_columns=ds.column_names, num_proc=num_proc)
        ds = ds.filter(lambda ex: keep(ex, min_words, max_words), num_proc=num_proc)
        df = ds.to_pandas().drop_duplicates(subset=["source"]).reset_index(drop=True)
        name = "validation" if split in ("validation", "valid") else split
        df.to_parquet(out / f"{name}.parquet", index=False)
        report["splits"][name] = {
            "brut": n0, "apres_exclusion_depots_test": n_repo, "final": len(df),
            "mots_cible_moyen": round(df["target"].str.split().str.len().mean(), 1) if len(df) else 0,
        }
        print(f"{name}: {n0} -> {len(df)} exemples")

    (out / "rapport_preparation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    train = pd.read_parquet(out / "train.parquet")
    if len(train):
        print("\nExemple :\nCODE   :", train.iloc[0]["source"][:200], "\nRÉSUMÉ :", train.iloc[0]["target"])
    return report


if __name__ == "__main__":
    main()
