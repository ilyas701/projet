"""Vérifie la chaîne entraînement -> chargement -> génération avec un mini-modèle local.

Le vrai CodeT5-small est téléchargé sur Kaggle ; ici on fabrique un T5 minuscule
(quelques milliers de paramètres) pour tester le code sans GPU ni Internet.
Ignoré si torch / transformers ne sont pas installés (CI légère).
"""

import json
import subprocess
import sys

import pytest
from conftest import ROOT

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")
pytest.importorskip("datasets")
pytest.importorskip("rouge_score")


def make_tiny_model(path):
    """Mini T5 avec un tokenizer au même format que Salesforce/codet5-small.

    Comme le vrai CodeT5, les tokens spéciaux supplémentaires sont décrits par des
    dictionnaires dans special_tokens_map.json : c'est ce format qui fait échouer
    transformers 5 sans contournement.
    """
    import os

    from tokenizers import ByteLevelBPETokenizer
    from transformers import T5Config, T5ForConditionalGeneration

    corpus = ["def calculer frais montant pays return taux", "Calcule les frais d'un virement .",
              "def ouvrir compte titulaire", "Crée un nouveau compte ."] * 50
    specials = ["<pad>", "<s>", "</s>", "<unk>", "<mask>"] + [f"<extra_id_{i}>" for i in range(3)]
    bpe = ByteLevelBPETokenizer()
    bpe.train_from_iterator(corpus, vocab_size=300, special_tokens=specials)
    os.makedirs(path, exist_ok=True)
    bpe.save_model(str(path))

    def tok(content, lstrip=False):
        return {"content": content, "lstrip": lstrip, "normalized": True, "rstrip": False, "single_word": False}

    base = {"bos_token": tok("<s>"), "eos_token": tok("</s>"), "unk_token": tok("<unk>"), "sep_token": tok("</s>"),
            "pad_token": tok("<pad>"), "cls_token": tok("<s>"), "mask_token": tok("<mask>", True)}
    (path / "special_tokens_map.json").write_text(json.dumps(
        {**base, "additional_special_tokens": [tok(f"<extra_id_{i}>", True) for i in range(3)]}))
    (path / "added_tokens.json").write_text("{}")
    (path / "tokenizer_config.json").write_text(json.dumps(
        {"tokenizer_class": "RobertaTokenizer", "model_max_length": 512, "errors": "replace", **base}))
    cfg = T5Config(vocab_size=bpe.get_vocab_size(), d_model=32, d_ff=64, d_kv=8, num_layers=1, num_heads=2,
                   decoder_start_token_id=0, pad_token_id=0, eos_token_id=2)
    T5ForConditionalGeneration(cfg).save_pretrained(path)


def test_train_evaluate_and_load(tmp_path):
    import pandas as pd

    base = tmp_path / "tiny"
    make_tiny_model(base)
    data = tmp_path / "data"
    data.mkdir()
    rows = [{"source": "def calculer_frais(montant, pays): return montant * 0.01",
             "target": "Calcule les frais d'un virement."}] * 40
    pd.DataFrame(rows).to_parquet(data / "train.parquet")
    pd.DataFrame(rows[:8]).to_parquet(data / "validation.parquet")

    out = tmp_path / "model"
    res = subprocess.run([sys.executable, str(ROOT / "training" / "train_codet5.py"),
                          "--data_dir", str(data), "--model_name", str(base), "--output_dir", str(out),
                          "--epochs", "1", "--batch_size", "8", "--max_eval_samples", "8"],
                         capture_output=True, text=True, cwd=ROOT)
    assert res.returncode == 0, res.stderr[-3000:]
    report = json.loads((out / "training_report.json").read_text())
    assert report["exemples_entrainement"] == 40
    assert (out / "config.json").exists()

    # le modèle entraîné est chargé par l'agent
    from docagent.docgen import SummaryModel

    model = SummaryModel(out)
    assert model.available
    summary = model.summarize("def calculer_frais(montant, pays):\n    return montant * 0.01\n")
    assert summary.source == "modele"
    assert summary.confidence is None or 0 <= summary.confidence <= 1

    # évaluation sur un mini CSV au format de notre dataset
    csv = tmp_path / "test.csv"
    pd.DataFrame([{
        "projet": "demo", "nom_qualifie": "calculer_frais", "type_element": "fonction",
        "ecart_injecte": 0, "a_docstring": 1, "docstring_reference": "Calcule les frais d'un virement.",
        "code": "def calculer_frais(montant, pays):\n    return montant * 0.01\n",
    }] * 3).to_csv(csv, index=False)
    res = subprocess.run([sys.executable, str(ROOT / "training" / "evaluate_model.py"),
                          "--model_dir", str(out), "--csv", str(csv), "--out", str(tmp_path / "rep")],
                         capture_output=True, text=True, cwd=ROOT)
    assert res.returncode == 0, res.stderr[-3000:]
    assert "rougeL" in json.loads((tmp_path / "rep" / "evaluation_modele.json").read_text())["modele"]


def test_prepare_data_cleans_and_excludes_test_repos(tmp_path):
    import pandas as pd
    from datasets import Dataset, DatasetDict

    sys.path.insert(0, str(ROOT / "training"))
    from prepare_data import process

    rows = [
        {"repo": "someone/bank", "code": 'def f(a):\n    """Compute the fee.\n\n    :param a: x\n    """\n    return a * 0.01\n',
         "docstring": "Compute the fee.\n\n:param a: x", "docstring_tokens": []},
        {"repo": "pallets/flask", "code": 'def g():\n    """Flask thing here."""\n    pass\n',
         "docstring": "Flask thing here.", "docstring_tokens": []},
        {"repo": "x/y", "code": 'def h():\n    """Hi."""\n    pass\n', "docstring": "Hi.", "docstring_tokens": []},
    ]
    raw = DatasetDict({"train": Dataset.from_list(rows), "validation": Dataset.from_list(rows)})
    report = process(raw, tmp_path)
    train = pd.read_parquet(tmp_path / "train.parquet")
    assert list(train.target) == ["Compute the fee."]           # flask exclu, « Hi. » trop court
    assert '"""' not in train.source[0] and "return a * 0.01" in train.source[0]
    assert report["splits"]["train"]["apres_exclusion_depots_test"] == 2
