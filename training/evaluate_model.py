"""Évalue notre modèle fine-tuné sur NOTRE jeu de test (data/2_evaluation_test/dataset_documentation_code.csv).

Les 5 projets du CSV ont été exclus de l'entraînement (training/prepare_data.py),
le modèle ne les a donc jamais vus.

Pour chaque fonction documentée, on compare le résumé généré au premier paragraphe
de la vraie docstring : ROUGE-L et BLEU-4. On compare aussi à une méthode de base
(« gabarit » : résumé tiré du nom de la fonction) pour montrer l'apport du modèle.

Usage :
  python training/evaluate_model.py --model_dir models/docagent-codet5 \
      --csv data/2_evaluation_test/dataset_documentation_code.csv --out reports
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docagent.textproc import clean_summary, normalize_code, split_identifier  # noqa: E402


def bleu4(reference: str, candidate: str) -> float:
    """BLEU-4 phrase par phrase avec lissage (+1), suffisant pour comparer des modèles."""
    ref, cand = reference.lower().split(), candidate.lower().split()
    if not cand:
        return 0.0
    log_p = 0.0
    for n in range(1, 5):
        c = Counter(tuple(cand[i:i + n]) for i in range(len(cand) - n + 1))
        r = Counter(tuple(ref[i:i + n]) for i in range(len(ref) - n + 1))
        overlap = sum(min(v, r[k]) for k, v in c.items())
        total = max(sum(c.values()), 0)
        log_p += math.log((overlap + 1) / (total + 1))
    bp = 1.0 if len(cand) > len(ref) else math.exp(1 - len(ref) / max(len(cand), 1))
    return bp * math.exp(log_p / 4)


def baseline(name: str) -> str:
    words = split_identifier(name.strip("_")) or name
    return words[0].upper() + words[1:] + "."


def load_tokenizer(name_or_path):
    """Charge le tokenizer de CodeT5, avec contournement pour transformers 5.x.

    Le fichier special_tokens_map.json de Salesforce/codet5-small décrit ses tokens
    spéciaux supplémentaires dans un ancien format que transformers 5 refuse
    (TypeError: Input must be a List[Union[str, AddedToken]]). Ces tokens
    (<extra_id_*>) ne servent pas à notre tâche : on les ignore dans ce cas.
    """
    from transformers import AutoTokenizer

    try:
        return AutoTokenizer.from_pretrained(name_or_path)
    except TypeError as exc:
        print(f"Tokenizer : contournement transformers 5 ({exc})")
        return AutoTokenizer.from_pretrained(name_or_path, additional_special_tokens=[])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model_dir", default="models/docagent-codet5")
    ap.add_argument("--csv", default="data/2_evaluation_test/dataset_documentation_code.csv")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--max_samples", type=int, default=600)
    ap.add_argument("--batch_size", type=int, default=32)
    args = ap.parse_args()

    import pandas as pd
    import torch
    from rouge_score import rouge_scorer
    from transformers import AutoModelForSeq2SeqLM

    df = pd.read_csv(args.csv)
    df = df[(df.ecart_injecte == 0) & (df.a_docstring == 1) & (df.type_element != "classe")].copy()
    df["reference"] = df.docstring_reference.fillna("").map(clean_summary)
    df = df[df.reference.str.split().str.len() >= 3]
    df = df.sample(n=min(args.max_samples, len(df)), random_state=42).reset_index(drop=True)
    print(f"{len(df)} fonctions évaluées ({df.projet.value_counts().to_dict()})")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    tok = load_tokenizer(args.model_dir)
    model = AutoModelForSeq2SeqLM.from_pretrained(args.model_dir).to(device).eval()

    preds: list[str] = []
    sources = [normalize_code(c) for c in df.code.fillna("")]
    for i in range(0, len(sources), args.batch_size):
        batch = tok(sources[i:i + args.batch_size], return_tensors="pt", padding=True,
                    truncation=True, max_length=256).to(device)
        with torch.no_grad():
            out = model.generate(**batch, max_new_tokens=64, num_beams=4, early_stopping=True)
        preds.extend(t.strip() for t in tok.batch_decode(out, skip_special_tokens=True))
    df["prediction"] = preds
    df["gabarit"] = df.nom_qualifie.map(lambda q: baseline(q.split(".")[-1]))

    scorer = rouge_scorer.RougeScorer(["rougeL"], use_stemmer=True)

    def scores(col: str) -> dict:
        r = [scorer.score(ref, p)["rougeL"].fmeasure for ref, p in zip(df.reference, df[col])]
        b = [bleu4(ref, p) for ref, p in zip(df.reference, df[col])]
        return {"rougeL": round(100 * sum(r) / len(r), 2), "bleu4": round(100 * sum(b) / len(b), 2)}

    report = {
        "fonctions_evaluees": len(df),
        "modele": scores("prediction"),
        "gabarit_nom_de_fonction": scores("gabarit"),
        "par_projet": {p: {"n": int((df.projet == p).sum()), **{
            "rougeL": round(100 * sum(scorer.score(r, x)["rougeL"].fmeasure
                                      for r, x in zip(g.reference, g.prediction)) / len(g), 2)
        }} for p, g in df.groupby("projet")},
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation_modele.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    df[["projet", "nom_qualifie", "reference", "prediction", "gabarit"]].to_csv(out / "predictions.csv", index=False)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("\nExemples :")
    for _, r in df.head(8).iterrows():
        print(f"- {r.nom_qualifie}\n    vraie : {r.reference}\n    modèle: {r.prediction}")


if __name__ == "__main__":
    main()
