"""Évalue la détection des écarts sur notre jeu de test (103 écarts injectés).

Pas besoin de GPU ni de modèle : la détection repose sur des règles.
Deux modes sont mesurés :
- « instantané » : l'agent ne voit que la version actuelle (signature + docstring) ;
- « incrémental » : l'agent compare avec la version précédente (comme avec git diff).

Usage : python training/evaluate_drift.py --csv data/2_evaluation_test/dataset_documentation_code.csv --out reports
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docagent.analysis import CodeElement, function_params, variadic_params  # noqa: E402
from docagent.drift import A_VERIFIER, ECART, check_element, compare_versions  # noqa: E402


def element_from_row(row, signature: str) -> CodeElement | None:
    try:
        fn = ast.parse(signature + ": pass").body[0]
    except SyntaxError:
        return None
    decorators = str(row.decorateurs) if isinstance(row.decorateurs, str) else ""
    if "staticmethod" in decorators:
        fn.decorator_list.append(ast.Name("staticmethod"))
    return CodeElement(
        qualname=row.nom_qualifie, name=row.nom_qualifie.split(".")[-1], kind=row.type_element,
        file=row.fichier, lineno=int(row.ligne_debut), end_lineno=int(row.ligne_fin),
        params=function_params(fn, row.type_element == "methode"), variadic=variadic_params(fn),
        signature=signature, docstring=str(row.docstring_reference),
        source="", is_public=bool(row.est_public),
    )


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "rappel": round(r, 3), "f1": round(f, 3), "vp": tp, "fp": fp, "fn": fn}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/2_evaluation_test/dataset_documentation_code.csv")
    ap.add_argument("--out", default="reports")
    args = ap.parse_args()

    import pandas as pd

    df = pd.read_csv(args.csv)
    df = df[(df.type_element != "classe") & (df.a_docstring == 1)].reset_index(drop=True)

    strict = {"tp": 0, "fp": 0, "fn": 0}
    large = {"tp": 0, "fp": 0, "fn": 0}
    by_type: dict[str, list[int]] = {}
    for row in df.itertuples():
        el = element_from_row(row, row.signature_courante)
        if el is None:
            continue
        sev = {i.severity for i in check_element(el)}
        truth = row.ecart_injecte == 1
        for bucket, hit in ((strict, ECART in sev), (large, bool(sev & {ECART, A_VERIFIER}))):
            if hit and truth:
                bucket["tp"] += 1
            elif hit:
                bucket["fp"] += 1
            elif truth:
                bucket["fn"] += 1
        if truth:
            by_type.setdefault(row.type_ecart, []).append(int(ECART in sev or A_VERIFIER in sev))

    # Mode incrémental : chaque ligne avec écart a une version « avant » (signature_originale)
    inc = {"tp": 0, "fp": 0, "fn": 0}
    for row in df.itertuples():
        old = element_from_row(row, row.signature_originale)
        new = element_from_row(row, row.signature_courante)
        if old is None or new is None:
            continue
        hit = bool(compare_versions(old, new))
        truth = row.ecart_injecte == 1
        inc["tp"] += hit and truth
        inc["fp"] += hit and not truth
        inc["fn"] += (not hit) and truth

    report = {
        "fonctions_documentees": len(df),
        "ecarts_injectes": int(df.ecart_injecte.sum()),
        "instantane_ecarts_seuls": prf(strict["tp"], strict["fp"], strict["fn"]),
        "instantane_ecarts_et_a_verifier": prf(large["tp"], large["fp"], large["fn"]),
        "rappel_par_type": {t: round(sum(v) / len(v), 3) for t, v in sorted(by_type.items())},
        "incremental": prf(inc["tp"], inc["fp"], inc["fn"]),
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation_ecarts.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
