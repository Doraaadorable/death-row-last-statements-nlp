"""Tests for the supervised method added in protocol version 1.3 (study/measurement_validity/bert_classify.py).

The end-to-end test builds a tiny BERT locally, so it needs torch and transformers but no download.
"""
import importlib
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT / "study/measurement_validity"
sys.path.insert(0, str(STUDY))
import methods  # noqa: E402

bert = importlib.import_module("bert_classify")
tfidf = importlib.import_module("tfidf_classify")
analyze = importlib.import_module("analyze")
HAS_DATA = (ROOT / "data/processed/person_corpus_exploratory_v1.csv").exists()
HAS_TORCH = importlib.util.find_spec("torch") is not None and importlib.util.find_spec("transformers") is not None
needs_data = pytest.mark.skipif(not HAS_DATA, reason="needs the data-v1 snapshot in data/processed/")


def _et_labels(corpus, other_states=0, constructs=None):
    """Eaton & Theuer labels in the converted format: Texas rows for the corpus, plus optional rows
    from other states that reuse corpus texts."""
    et = pd.DataFrame({"et_id": corpus.execution_number + 10000, "state": "TX", "year": 2000,
                       "execution_number": corpus.execution_number})
    for col in methods.CONSTRUCTS:
        et[col] = (constructs or {}).get(col, corpus.candidate_text.map(
            lambda t, c=col: methods.dictionary_label(t, c)).astype(str))
    et["empathy"], et["text_similarity"], et["text"] = "0", 1.0, corpus.candidate_text
    if other_states:
        other = et.head(other_states).copy()
        other["et_id"] += 50000
        other["state"], other["execution_number"], other["text_similarity"] = "OK", pd.NA, np.nan
        et = pd.concat([et, other])
    return et


@needs_data
def test_training_set_is_disjoint_from_study_and_development_samples():
    training = pd.read_csv(STUDY / "training_sample.csv")
    sample = set(pd.read_csv(STUDY / "sample.csv").execution_number)
    development = set(pd.read_csv(ROOT / "data/processed/annotation_development_v2.csv").execution_number)
    corpus = pd.read_csv(ROOT / "data/processed/person_corpus_exploratory_v1.csv")
    assert len(training) == training.execution_number.nunique() == 280
    assert training.coder.value_counts().to_dict() == {"A": 140, "B": 140}
    assert not set(training.execution_number) & (sample | development)
    assert set(training.execution_number) | sample | development == set(corpus.execution_number)


class _Tokenizer:
    """Stand-in tokenizer: one token per word."""
    cls_token_id, sep_token_id = -1, -2

    def __call__(self, text, add_special_tokens=False):
        return {"input_ids": list(range(len(text.split())))}


def test_long_statements_keep_head_and_tail():
    short = bert.encode(_Tokenizer(), "word " * 10)
    assert len(short) == 12
    ids = bert.encode(_Tokenizer(), "word " * 2000)
    assert len(ids) == bert.MAX_TOKENS
    body = ids[1:-1]
    assert body[:bert.HEAD_TOKENS] == list(range(bert.HEAD_TOKENS))
    assert body[-1] == 1999


def test_learning_curve_subsets_are_nested():
    subsets = bert.curve_subsets(range(200))
    sizes = sorted(subsets)
    assert sizes == [50, 100, 200]
    assert subsets[50] < subsets[100] < subsets[200]
    assert bert.curve_subsets(range(200)) == subsets  # fixed seed


def _tiny_bert(path, texts):
    from transformers import BertConfig, BertForSequenceClassification, BertTokenizerFast
    words = sorted({w for t in texts for w in t.lower().split()})
    vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", *words[:3000]]
    path.mkdir()
    (path / "vocab.txt").write_text("\n".join(vocab))
    BertTokenizerFast(vocab_file=str(path / "vocab.txt")).save_pretrained(path)
    config = BertConfig(vocab_size=len(vocab), hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
                        intermediate_size=32, max_position_embeddings=512, num_labels=2)
    BertForSequenceClassification(config).save_pretrained(path)


def _simulated_coding(coding, texts, rng):
    for coder in ("A", "B"):
        df = pd.DataFrame({"item_id": texts.item_id, "text": texts.candidate_text})
        for col in methods.CONSTRUCTS:
            truth = texts.candidate_text.map(lambda t, c=col: methods.dictionary_label(t, c)).astype(str)
            df[col] = np.where(rng.random(len(df)) < 0.1, rng.choice(["1", "0"], len(df)), truth)
        df["condolence"] = "0"
        df["innocence_type"] = np.where(df.innocence == "1", "F", "")
        df.to_excel(coding / f"coder_{coder}_completed.xlsx", sheet_name="coding", index=False)
    df.to_excel(coding / "adjudication_completed.xlsx", sheet_name="coding", index=False)  # B's labels agreed


@needs_data
@pytest.mark.skipif(not HAS_TORCH, reason="needs torch and transformers")
def test_bert_end_to_end(tmp_path, monkeypatch):
    coding, outputs = tmp_path / "coding", tmp_path / "outputs"
    coding.mkdir()
    for module in (bert, tfidf, analyze):
        monkeypatch.setattr(module, "CODING", coding)
        monkeypatch.setattr(module, "OUTPUTS", outputs)
    corpus = pd.read_csv(ROOT / "data/processed/person_corpus_exploratory_v1.csv", keep_default_na=False)
    sample = pd.read_csv(STUDY / "sample.csv")
    texts = sample.merge(corpus, on="execution_number")[["item_id", "candidate_text"]]
    rng = np.random.default_rng(3)

    # Both coders must finish before any automated method runs.
    with pytest.raises(SystemExit, match="both coders"):
        bert.run("own")
    _simulated_coding(coding, texts, rng)

    training = pd.read_csv(STUDY / "training_sample.csv").merge(corpus, on="execution_number")
    for coder, items in training.groupby("coder"):
        sheet = pd.DataFrame({"item_id": items.item_id, "text": items.candidate_text})
        for col in methods.CONSTRUCTS:
            sheet[col] = items.candidate_text.map(lambda t, c=col: methods.dictionary_label(t, c)).astype(str)
        if coder == "A":
            sheet.iloc[:5, sheet.columns.get_loc("apology")] = "u"
        sheet.to_excel(coding / f"train_{coder}_completed.xlsx", sheet_name="coding", index=False)

    model_dir = tmp_path / "tiny-bert"
    _tiny_bert(model_dir, corpus.candidate_text)
    bert.run("own", model_name=str(model_dir), seeds=(1, 2))
    run_info = pd.read_json(outputs / "bert_run_own.json", typ="series")
    assert run_info["training"]["apology"]["by_coder"]["A"]["statements"] == 135
    assert run_info["training"]["apology"]["by_coder"]["B"]["statements"] == 140
    preds = pd.read_csv(outputs / "bert_predictions_own.csv")
    assert set(preds.training_size[preds.construct == "apology"]) == {69, 138, 275}  # 5 items coded u
    assert len(preds) == 2 * 3 * 2 * 150
    assert preds.prob.between(0, 1).all()

    # Eaton & Theuer's codes: study-sample statements are dropped from training; the all-states
    # set adds the other states.
    _et_labels(corpus, other_states=20).to_csv(coding / "eaton_theuer_labels.csv", index=False)
    bert.run("eaton_theuer", model_name=str(model_dir), seeds=(1,))
    meta = pd.read_json(outputs / "bert_run_eaton_theuer.json", typ="series")
    assert meta["dropped_study_sample_statements"] == 150
    assert meta["training"]["apology"]["statements"] == 330
    bert.run("eaton_theuer_all", model_name=str(model_dir), seeds=(1,))
    meta = pd.read_json(outputs / "bert_run_eaton_theuer_all.json", typ="series")
    assert meta["training"]["apology"]["statements"] == 350

    for source in ("own", "eaton_theuer", "eaton_theuer_all"):
        tfidf.run(source)
    analyze.evaluate()
    metrics = pd.read_csv(outputs / "method_metrics.csv")
    assert {"tfidf", "tfidf_all", "tfidf_own"} <= set(metrics.method)
    assert {"bert", "bert_all", "bert_own"} <= set(metrics.method)
    seeds = pd.read_csv(outputs / "supervised_run_metrics.csv")
    assert set(seeds[seeds.method == "tfidf"].training_size) == {82, 165, 330}
    assert set(seeds[seeds.method == "bert_own"].training_size) == {69, 138, 275, 70, 140, 280}
    assert set(seeds[seeds.method == "bert"].training_size) == {82, 165, 330}  # 480 minus the 150 sample
    pairs = pd.read_csv(outputs / "method_agreement.csv")
    assert "dictionary vs bert" in set(pairs.methods)
    coder = pd.read_csv(outputs / "coder_specific_f1.csv")
    assert set(coder.coder) == {"A", "B"} and {"bert", "bert_own"} <= set(coder.method)
    agreement = pd.read_csv(outputs / "eaton_theuer_agreement.csv")
    assert (agreement.n_overlap == 150).all()
    assert agreement.set_index("construct").loc["condolence", "eaton_theuer_variable"] == "empathy"


@needs_data
def test_training_sheet_must_hold_the_coders_items(tmp_path, monkeypatch):
    monkeypatch.setattr(bert, "CODING", tmp_path)
    training = pd.read_csv(STUDY / "training_sample.csv")
    for coder in ("A", "B"):  # sheets swapped between coders
        other = "B" if coder == "A" else "A"
        pd.DataFrame({"item_id": training.item_id[training.coder == other], "apology": "0",
                      "innocence": "0"}).to_excel(tmp_path / f"train_{coder}_completed.xlsx",
                                                  sheet_name="coding", index=False)
    with pytest.raises(SystemExit, match="does not hold"):
        bert.training_labels("own")


@needs_data
def test_tfidf_baseline_is_deterministic_and_learns(tmp_path, monkeypatch):
    """Trained on dictionary labels, the baseline should recover the dictionary on the sample."""
    coding, outputs = tmp_path / "coding", tmp_path / "outputs"
    coding.mkdir()
    for module in (bert, tfidf):
        monkeypatch.setattr(module, "CODING", coding)
        monkeypatch.setattr(module, "OUTPUTS", outputs)
    for name in ("coder_A_completed.xlsx", "coder_B_completed.xlsx"):
        (coding / name).write_text("x")
    corpus = pd.read_csv(ROOT / "data/processed/person_corpus_exploratory_v1.csv", keep_default_na=False)
    _et_labels(corpus).to_csv(coding / "eaton_theuer_labels.csv", index=False)
    tfidf.run("eaton_theuer")
    first = pd.read_csv(outputs / "tfidf_predictions_eaton_theuer.csv")
    tfidf.run("eaton_theuer")
    assert first.equals(pd.read_csv(outputs / "tfidf_predictions_eaton_theuer.csv"))
    full = first[(first.construct == "apology") & (first.training_size == first.training_size.max())]
    sample = pd.read_csv(STUDY / "sample.csv").merge(corpus, on="execution_number")
    truth = sample.set_index("item_id").candidate_text.map(lambda t: methods.dictionary_label(t, "apology"))
    pred = (full.set_index("item_id").prob >= methods.SUPERVISED_THRESHOLD).astype(int)
    assert (pred == truth.reindex(pred.index)).mean() > 0.85


@pytest.mark.parametrize("et_ids, numbers, message", [
    ([1, 1], ["5", "6"], "Rows appear more than once"),
    ([1, 2], ["5", "5"], "Execution numbers appear more than once")])
def test_eaton_theuer_matching_is_checked(tmp_path, monkeypatch, et_ids, numbers, message):
    monkeypatch.setattr(bert, "CODING", tmp_path)
    pd.DataFrame({"et_id": et_ids, "state": "TX", "execution_number": numbers, "apology": "1",
                  "innocence": "0", "text": "x"}).to_csv(tmp_path / "eaton_theuer_labels.csv", index=False)
    with pytest.raises(SystemExit, match=message):
        bert.training_labels("eaton_theuer")


def test_eaton_theuer_sources_use_their_texts_and_states(tmp_path, monkeypatch):
    monkeypatch.setattr(bert, "CODING", tmp_path)
    sample_number = int(pd.read_csv(STUDY / "sample.csv").execution_number.iloc[0])
    pd.DataFrame({"et_id": [1, 2, 3, 4], "state": ["TX", "TX", "OK", "TX"],
                  "execution_number": [sample_number, 9001, None, 9002], "apology": "1", "innocence": "0",
                  "text": ["in sample", "texas", "oklahoma", " "]}).to_csv(
        tmp_path / "eaton_theuer_labels.csv", index=False)
    labels, dropped, coders, texts = bert.training_labels("eaton_theuer")
    assert list(texts) == ["texas"] and dropped == 1 and coders is None  # no text: left out
    labels, dropped, _, texts = bert.training_labels("eaton_theuer_all")
    assert list(texts) == ["texas", "oklahoma"] and list(labels.index) == [2, 3]


@needs_data
def test_single_class_runs_are_skipped_and_reported(tmp_path, monkeypatch):
    coding, outputs = tmp_path / "coding", tmp_path / "outputs"
    coding.mkdir()
    for module in (bert, tfidf):
        monkeypatch.setattr(module, "CODING", coding)
        monkeypatch.setattr(module, "OUTPUTS", outputs)
    for name in ("coder_A_completed.xlsx", "coder_B_completed.xlsx"):
        (coding / name).write_text("x")
    corpus = pd.read_csv(ROOT / "data/processed/person_corpus_exploratory_v1.csv", keep_default_na=False)
    # no innocence positives anywhere
    _et_labels(corpus, constructs={"innocence": "0"}).to_csv(coding / "eaton_theuer_labels.csv", index=False)
    tfidf.run("eaton_theuer")
    meta = pd.read_json(outputs / "tfidf_run_eaton_theuer.json", typ="series")
    assert {r["construct"] for r in meta["skipped_runs"]} == {"innocence"}
    assert len(meta["skipped_runs"]) == 3
    preds = pd.read_csv(outputs / "tfidf_predictions_eaton_theuer.csv")
    assert set(preds.construct) == {"apology"}


def test_training_labels_reject_invalid_values(tmp_path, monkeypatch):
    monkeypatch.setattr(bert, "CODING", tmp_path)
    pd.DataFrame({"et_id": [1], "state": ["TX"], "execution_number": [1], "apology": ["yes"],
                  "innocence": ["0"], "text": ["x"]}).to_csv(tmp_path / "eaton_theuer_labels.csv", index=False)
    with pytest.raises(SystemExit, match="1, 0 or u"):
        bert.training_labels("eaton_theuer")


# ---------------------------------------------------------------- import of Eaton & Theuer's data

imp = importlib.import_module("import_eaton_theuer")


def _docx(path, paragraphs):
    import zipfile
    body = "".join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                   f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')


def test_word_files_are_found_by_number_and_name(tmp_path):
    for name in ("1145 David Martinez", "1145 Jimmy Lee Dill", "1046 Robert Madrid Salazar Jr"):
        _docx(tmp_path / f"{name}.docx", [name, "second paragraph"])
    files = imp.statement_files(tmp_path)
    row = {"Inmate Number": 1159, "Filenumber": 1145, "last": "martinez"}
    assert imp.file_for(row, files).stem == "1145 David Martinez"
    assert imp.file_for({"Inmate Number": 1046, "Filenumber": None, "last": "salazer"}, files) is not None
    assert imp.file_for({"Inmate Number": 41, "Filenumber": None, "last": "russell"}, files) is None
    assert imp.docx_text(files[1145][0]).endswith("\nsecond paragraph")


def test_texas_rows_match_by_name_year_or_swapped_names():
    index = pd.DataFrame({"execution_number": [127, 133, 8], "last": ["losada", "davis", "milton"],
                          "first": ["davis", "james", "charles"], "year": [1997, 1997, 1985]})
    row = lambda first, last, year: {"first": first, "last": last, "year": year}  # noqa: E731
    assert imp.match(row("james", "davis", 1997), index) == (133, "name_year")
    assert imp.match(row("losada", "davis", 1997), index) == (127, "swapped_names")
    assert imp.match(row("charles", "milton", 1984), index) == (8, "corrected")
    assert imp.match(row("ann", "smith", 1997), index)[0] is None
    assert imp.label(1.0) == "1" and imp.label(None) == "u" and imp.label("?") == "u"
