# Measurement study: apology, condolence and innocence claims

**Status: version 1.3 is a draft under review by the supervising professor; the last frozen version is 1.2 (`protocol_lock.json`). Coding has not started. Eaton & Theuer's codes arrived on 27 November 2026 and are matched (`eaton_theuer_matching.json`).**

Can a keyword dictionary, a topic model, an LLM and a BERT classifier trained on Eaton & Theuer's coding measure apology and innocence claims in Texas last statements as well as blind two-coder human coding? The full design is in [PROTOCOL.md](PROTOCOL.md) and the definitions are in [CODEBOOK.md](CODEBOOK.md).

## Steps

| # | Who | Step | Command or file |
|---|---|---|---|
| 1 | Dora | Check both definitions in `CODEBOOK.md` against Eaton & Theuer (2009, pp. 334–335). Edit them if needed, and fill in "Differences from Eaton & Theuer". | `CODEBOOK.md` |
| 2 | Dora | Freeze the design and commit the lock file (done: version 1.2). | `python study/measurement_validity/freeze.py` |
| 3 | Both coders | Read the codebook, code `coding/practice.xlsx` separately, then discuss the 10 practice items together. | `coding/practice.xlsx` |
| 4 | Each coder alone | Code all 150 items: `apology`, `condolence`, `innocence` and, when innocence is 1, `innocence_type` (F or L). Do not discuss them. Save as `coder_A_completed.xlsx` / `coder_B_completed.xlsx` in `coding/`. | `coding/coder_A.xlsx`, `coding/coder_B.xlsx` |
| 5 | Dora | Compute agreement and create the adjudication sheet. | `python study/measurement_validity/analyze.py agreement` |
| 6 | Both coders | Discuss each listed item and enter the agreed value. Save as `coding/adjudication_completed.xlsx`. | `coding/adjudication.xlsx` |
| 7 | Dora | Convert Eaton & Theuer's codes and texts (done; rerun only if the data change). | `python study/measurement_validity/import_eaton_theuer.py --xlsx <file> --docx <folder>` |
| 8 | Dora | Run the LLM classifier (needs an Anthropic API key; about 450 requests). | `python study/measurement_validity/llm_classify.py` |
| 9 | Dora | Train BERT on a GPU (Colab): Texas, then all states. | `python study/measurement_validity/bert_classify.py --labels eaton_theuer` and `--labels eaton_theuer_all` |
| 9b | Dora | Train the TF-IDF baseline on the same labels (CPU, seconds). | `python study/measurement_validity/tfidf_classify.py --labels eaton_theuer` and `--labels eaton_theuer_all` |
| 10 | Dora | Evaluate all methods. | `python study/measurement_validity/analyze.py evaluate` |

Each coder needs about 2–3 hours for 150 statements (median 71 words each).

**Blinding.** Coders should open only their own sheet, never `sample.csv` or `exposure.csv` (they link item codes to execution records), and must not run or look at any automated method before step 6. Nobody looks up study-sample statements in Eaton & Theuer's spreadsheet, which holds their codes for 144 of them, and coder B does not receive it. 35 items appear in earlier project records; see "Prior project exposure" in the protocol.

## Files

| File | Purpose |
|---|---|
| `PROTOCOL.md`, `CODEBOOK.md` | Design and definitions (version 1.3 draft; 1.2 frozen in `protocol_lock.json`) |
| `methods.py` | Dictionary rules, topic-model rule, LLM prompt and schema |
| `make_sample.py` | Drew the 150-item sample and wrote the coding sheets |
| `build_exposure.py`, `exposure.csv` | Flags the 35 items that appear in earlier project records |
| `sample.csv` | Item code to execution number |
| `coding/` | Coding sheets, practice items, adjudication |
| `freeze.py` | Creates, amends and checks `protocol_lock.json` |
| `llm_classify.py` | Runs the LLM classifier |
| `import_eaton_theuer.py`, `eaton_theuer_matching.json` | Converts Eaton & Theuer's codes and texts (kept out of Git) and records the matching counts and the file's hash |
| `make_training_sample.py`, `training_sample.csv` | Fallback training set, used only if Eaton & Theuer's codes cannot be used: 280 statements, 140 per coder |
| `bert_classify.py` | Fine-tunes and applies the BERT classifier |
| `tfidf_classify.py` | Supervised baseline: TF-IDF with logistic regression, same training labels |
| `analyze.py` | Agreement, adjudication sheet, method evaluation |
| `outputs/` | Results (created by the scripts) |

Tests: `python -m pytest tests/test_measurement_study.py tests/test_bert_method.py`. They include a full simulated run of the agreement, adjudication and evaluation steps, and of BERT training with a tiny locally built model (needs `torch` and `transformers`).
