"""Fine-tuning de CodeT5-small : générer le résumé d'une fonction Python à partir de son code.

Sortie : un dossier (par défaut models/docagent-codet5) à copier dans le projet ;
docagent/docgen.py le charge automatiquement.

Exemples :
  # test rapide (quelques minutes) pour mesurer la vitesse
  python training/train_codet5.py --data_dir data/codet5 --max_train_samples 2000 --epochs 1
  # entraînement complet
  python training/train_codet5.py --data_dir data/codet5 --max_train_samples 100000 --epochs 3
  # reprendre après une coupure
  python training/train_codet5.py ... --resume
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
import time
from pathlib import Path

import numpy as np


def build_args(cls, **kwargs):
    """Compatibilité transformers 4.x / 5.x : on ne garde que les arguments connus."""
    params = inspect.signature(cls).parameters
    if "eval_strategy" in kwargs and "eval_strategy" not in params:
        kwargs["evaluation_strategy"] = kwargs.pop("eval_strategy")
    dropped = [k for k in kwargs if k not in params]
    if dropped:
        print("Arguments ignorés (version de transformers) :", dropped)
    return cls(**{k: v for k, v in kwargs.items() if k in params})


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
    ap.add_argument("--data_dir", default="data/codet5")
    ap.add_argument("--model_name", default="Salesforce/codet5-small")
    ap.add_argument("--output_dir", default="models/docagent-codet5")
    ap.add_argument("--max_train_samples", type=int, default=100_000)
    ap.add_argument("--max_eval_samples", type=int, default=1000)
    ap.add_argument("--epochs", type=float, default=3)
    ap.add_argument("--batch_size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--max_source_len", type=int, default=256)
    ap.add_argument("--max_target_len", type=int, default=64)
    ap.add_argument("--fp16", action="store_true", help="plus rapide sur GPU T4 ; à désactiver si la perte devient nan")
    ap.add_argument("--resume", action="store_true", help="reprendre depuis le dernier checkpoint")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    import pandas as pd
    import torch
    from datasets import Dataset
    from rouge_score import rouge_scorer
    from transformers import (
        AutoModelForSeq2SeqLM,
        DataCollatorForSeq2Seq,
        Seq2SeqTrainer,
        Seq2SeqTrainingArguments,
        TrainerCallback,
        set_seed,
    )

    set_seed(args.seed)
    data = Path(args.data_dir)
    train_df = pd.read_parquet(data / "train.parquet").sample(frac=1, random_state=args.seed)
    eval_df = pd.read_parquet(data / "validation.parquet")
    train_df = train_df.head(args.max_train_samples).reset_index(drop=True)
    eval_df = eval_df.head(args.max_eval_samples).reset_index(drop=True)
    print(f"Entraînement : {len(train_df)} exemples · validation : {len(eval_df)}")
    print("GPU :", torch.cuda.device_count(), [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())])

    tokenizer = load_tokenizer(args.model_name)
    model = AutoModelForSeq2SeqLM.from_pretrained(args.model_name)

    def tokenize(batch):
        enc = tokenizer(batch["source"], max_length=args.max_source_len, truncation=True)
        enc["labels"] = tokenizer(text_target=batch["target"], max_length=args.max_target_len, truncation=True)["input_ids"]
        return enc

    train_ds = Dataset.from_pandas(train_df).map(tokenize, batched=True, remove_columns=["source", "target"])
    eval_ds = Dataset.from_pandas(eval_df).map(tokenize, batched=True, remove_columns=["source", "target"])

    scorer = rouge_scorer.RougeScorer(["rougeL"], use_stemmer=True)

    def compute_metrics(pred):
        preds, labels = pred.predictions, pred.label_ids
        if isinstance(preds, tuple):
            preds = preds[0]
        preds = np.where(preds < 0, tokenizer.pad_token_id, preds)
        labels = np.where(labels < 0, tokenizer.pad_token_id, labels)
        dp = tokenizer.batch_decode(preds, skip_special_tokens=True)
        dl = tokenizer.batch_decode(labels, skip_special_tokens=True)
        scores = [scorer.score(r, p)["rougeL"].fmeasure for p, r in zip(dp, dl)]
        return {"rougeL": round(100 * float(np.mean(scores)), 2),
                "longueur_moyenne": round(float(np.mean([len(p.split()) for p in dp])), 1)}

    class NanGuard(TrainerCallback):
        def on_log(self, _args, state, control, logs=None, **kw):
            if logs and "loss" in logs and math.isnan(logs["loss"]):
                print("\n!! Perte = nan : relancez SANS --fp16.")
                control.should_training_stop = True

    n_gpu = max(1, torch.cuda.device_count())
    steps_per_epoch = math.ceil(len(train_ds) / (args.batch_size * n_gpu))
    total_steps = int(steps_per_epoch * args.epochs)
    targs = build_args(
        Seq2SeqTrainingArguments,
        output_dir=str(Path(args.output_dir) / "checkpoints"),
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        learning_rate=args.lr,
        weight_decay=0.01,
        warmup_steps=max(1, int(0.05 * total_steps)),
        lr_scheduler_type="linear",
        num_train_epochs=args.epochs,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=2,
        load_best_model_at_end=True,
        metric_for_best_model="rougeL",
        greater_is_better=True,
        logging_strategy="steps",
        logging_steps=max(10, steps_per_epoch // 20),
        predict_with_generate=True,
        generation_max_length=args.max_target_len,
        generation_num_beams=4,
        fp16=args.fp16 and torch.cuda.is_available(),
        dataloader_num_workers=2,
        report_to="none",
        seed=args.seed,
    )
    trainer = Seq2SeqTrainer(
        model=model, args=targs, train_dataset=train_ds, eval_dataset=eval_ds,
        data_collator=DataCollatorForSeq2Seq(tokenizer, model=model),
        compute_metrics=compute_metrics, callbacks=[NanGuard()],
    )

    resume = None
    if args.resume:
        ckpts = sorted(Path(targs.output_dir).glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[-1]))
        resume = str(ckpts[-1]) if ckpts else None
        print("Reprise depuis :", resume)

    start = time.time()
    train_out = trainer.train(resume_from_checkpoint=resume)
    duration = time.time() - start
    metrics = trainer.evaluate()

    out = Path(args.output_dir)
    trainer.save_model(str(out))
    tokenizer.save_pretrained(str(out))
    report = {
        "modele_de_base": args.model_name,
        "exemples_entrainement": len(train_ds),
        "exemples_validation": len(eval_ds),
        "epochs": args.epochs,
        "batch_size_par_gpu": args.batch_size,
        "gpu": n_gpu if torch.cuda.is_available() else 0,
        "fp16": bool(targs.fp16),
        "duree_minutes": round(duration / 60, 1),
        "perte_finale": round(train_out.training_loss, 4),
        "validation": {k: v for k, v in metrics.items() if isinstance(v, (int, float))},
    }
    (out / "training_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nModèle enregistré dans {out.resolve()}")


if __name__ == "__main__":
    main()
