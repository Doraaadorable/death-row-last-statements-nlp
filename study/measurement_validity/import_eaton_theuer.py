"""Convert Eaton & Theuer's coded data into training labels (protocol version 1.3).

    python study/measurement_validity/import_eaton_theuer.py --xlsx <merge table .xlsx> --docx <statements folder>

Input, as received from Judy Eaton on 27 November 2026 (third-party data, kept out of version control):
  --xlsx   the "DeathRow Data" sheet: one row per execution, all states, with 0/1 codes
  --docx   one Word file per statement, named "<Inmate Number> <Name>.docx"

Texas statements are matched to TDCJ execution numbers by last name and execution year (±1),
with the first name as a tiebreak; a short list of spelling corrections is applied first.
Federal executions of people convicted in Texas are left out. A match found without both
names must also share most of its text with the TDCJ version.

Writes coding/eaton_theuer_labels.csv (gitignored): one row per statement, all states, with
et_id, state, year, execution_number (Texas only), apology, innocence, empathy (1/0/u),
text_similarity (Word text against the TDCJ text) and text (the Word text E&T coded).
Also writes eaton_theuer_matching.json: counts, the matches checked by text and the SHA-256 of the
labels file, with no codes per statement.
"""
import argparse
import difflib
import hashlib
import json
import re
import sys
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CODING = HERE / "coding"
INVENTORY = ROOT / "data/processed/execution_inventory.csv"
CORPUS = ROOT / "data/processed/person_corpus_exploratory_v1.csv"
REPORT = HERE / "eaton_theuer_matching.json"

COLUMNS = {"Apology": "apology", "Innocence": "innocence", "Empathy": "empathy"}
# Spellings or years in the table that differ from the TDCJ index: (last, first, year) -> TDCJ execution number.
CORRECTIONS = {
    ("milton", "charles", 1984): 8,
    ("pinkerton", "jay", 1985): 13,
    ("williams", "anthony", 1985): 23,
    ("gonzalez", "joe", 1996): 107,
    ("miguel", "jesse", 2000): 223,
    ("chappel", "william", 2002): 287,
    ("salazer", "robert", 2006): 361,
    ("martines", "james", 2009): 434,
    ("berkely", "william", 2010): 453,
}
# Federal executions of people convicted in Texas; they are not in the TDCJ index.
FEDERAL = {("bernard", "brandon"), ("bourgeois", "alfred"), ("hall", "orlando"), ("vialva", "christopher")}
MIN_TEXT_SIMILARITY = 0.6   # a match found without both names must also share most of its text
SAME_TEXT = 0.8             # E&T coded the same text as the TDCJ version: used for the comparison of coders
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def norm(name):
    name = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    name = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", name)
    return re.sub(r"[^a-z]", "", name)


def docx_text(path):
    """Paragraph text of a Word file, read with the standard library only."""
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    paragraphs = ("".join(t.text or "" for t in p.iter(f"{WORD}t")) for p in root.iter(f"{WORD}p"))
    return "\n".join(p.strip() for p in paragraphs if p.strip())


def statement_files(folder):
    """Word files by the number that starts their name (usually the row number, sometimes Filenumber)."""
    files = {}
    for path in Path(folder).rglob("*.docx"):
        number = re.match(r"\s*(\d+)\s", path.name)
        if number:
            files.setdefault(int(number.group(1)), []).append(path)
    return files


def file_for(row, files):
    """The Word file for a row: numbered with its Inmate Number (else its Filenumber), and named
    after the same last name allowing for spelling differences. None if there is no such file."""
    for number in (row["Inmate Number"], row["Filenumber"]):
        if pd.isna(number):
            continue
        hits = [p for p in files.get(int(number), [])
                if any(difflib.SequenceMatcher(None, row["last"], norm(w)).ratio() >= 0.8 for w in p.stem.split())
                or row["last"] in norm(p.stem)]
        if len(hits) == 1:
            return hits[0]
    return None


def similarity(a, b):
    words = lambda t: re.findall(r"[a-z']+", t.lower())  # noqa: E731
    return difflib.SequenceMatcher(None, words(a), words(b), autojunk=False).ratio()


def label(value):
    if pd.isna(value):
        return "u"
    text = str(value).strip()
    return {"1": "1", "1.0": "1", "0": "0", "0.0": "0"}.get(text, "u")


def tdcj_index():
    inv = pd.read_csv(INVENTORY)
    parts = inv.index_row_text.str.split(r" \| ")
    return pd.DataFrame({"execution_number": inv.execution_number, "last": parts.str[3].map(norm),
                         "first": parts.str[4].map(norm), "year": pd.to_datetime(inv.index_date).dt.year})


def match(row, index):
    """TDCJ execution number for a Texas row, and how it was found."""
    key = (row["last"], row["first"], row["year"])
    if key in CORRECTIONS:
        return CORRECTIONS[key], "corrected"
    near = index[(index.year - row["year"]).abs() <= 1]
    for how, last, first in (("name_year", row["last"], row["first"]), ("swapped_names", row["first"], row["last"])):
        cands = near[(near["last"] == last) & (near["first"].str[:3] == first[:3])]
        if len(cands) == 1:
            return int(cands.execution_number.iloc[0]), how
    cands = near[near["last"] == row["last"]]
    if len(cands) == 1:
        return int(cands.execution_number.iloc[0]), "last_name_year"
    return None, f"{len(cands)} candidates"


def convert(xlsx, docx_folder):
    data = pd.read_excel(xlsx, sheet_name="DeathRow Data")
    data = data[data.Laststatement == 1].copy()
    data["et_id"] = data["Inmate Number"].astype(int)
    data["last"], data["first"] = data.Lastname.map(norm), data.Firstname.map(norm)
    data["year"] = data.DateofExecution.astype(int)
    data["state"] = data.State.str.strip()
    for source, target in COLUMNS.items():
        data[target] = data[source].map(label)
    files = statement_files(docx_folder)
    data["text"] = data.apply(lambda r: file_for(r, files), axis=1).map(lambda f: docx_text(f) if f else "")

    index = tdcj_index()
    corpus = pd.read_csv(CORPUS, keep_default_na=False).set_index("execution_number").candidate_text
    federal = data.apply(lambda r: r.state == "TX" and (r["last"], r["first"]) in FEDERAL, axis=1)
    data = data[~federal].copy()
    data["execution_number"], data["text_similarity"] = pd.NA, float("nan")
    unmatched, checked, not_in_corpus = [], [], []
    for i, r in data[data.state == "TX"].iterrows():
        number, how = match(r, index)
        if number is None:
            unmatched.append({"et_id": int(r.et_id), "reason": how})
            continue
        sim = similarity(r.text, corpus[number]) if r.text and number in corpus.index else float("nan")
        if how != "name_year":
            checked.append({"et_id": int(r.et_id), "execution_number": number, "how": how,
                            "text_similarity": round(sim, 3)})
            if not sim >= MIN_TEXT_SIMILARITY:
                unmatched.append({"et_id": int(r.et_id), "reason": f"{how}, text similarity {sim:.2f}"})
                continue
        if number not in corpus.index:
            not_in_corpus.append(int(r.et_id))
        data.loc[i, ["execution_number", "text_similarity"]] = number, round(sim, 3)
    texas = data[data.state == "TX"]
    dup = sorted(set(texas.execution_number.dropna()[texas.execution_number.dropna().duplicated()]))
    if unmatched or dup:
        raise SystemExit(f"Matching stopped. Unmatched: {unmatched}; duplicated execution numbers: {dup}")

    out = data[["et_id", "state", "year", "execution_number", *COLUMNS.values(), "text_similarity", "text"]]
    sample = set(pd.read_csv(HERE / "sample.csv").execution_number)
    in_sample = out.execution_number.isin(sample)
    has_text = out.text.str.strip() != ""
    train = out[~in_sample & has_text]
    sims = out.text_similarity.dropna()

    def counts(df):
        return {c: {v: int((df[c] == v).sum()) for v in ("1", "0", "u")} for c in COLUMNS.values()}

    report = {
        "received": "2026-11-27",
        "statements": int(len(data) + federal.sum()),
        "federal_excluded": int(federal.sum()),
        "without_word_file": int((~has_text).sum()),
        "texas": {"statements": int((out.state == "TX").sum()),
                  "matched_to_tdcj": int(out.execution_number.notna().sum()),
                  "matched_but_not_in_corpus": len(not_in_corpus),
                  "matches_checked_by_text": checked,
                  "text_similarity_with_tdcj": {"median": float(sims.median()),
                                                "share_at_least_0.8": float((sims >= 0.8).mean())},
                  "in_study_sample": int(in_sample.sum()),
                  "in_study_sample_same_text": int((in_sample & (out.text_similarity >= SAME_TEXT)).sum())},
        "training": {"texas": {"statements": int((train.state == "TX").sum()), **counts(train[train.state == "TX"])},
                     "all_states": {"statements": int(len(train)), "states": int(train.state.nunique()),
                                    **counts(train)}},
    }
    return out, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--xlsx", required=True)
    parser.add_argument("--docx", required=True)
    args = parser.parse_args()
    labels, report = convert(args.xlsx, args.docx)
    CODING.mkdir(exist_ok=True)
    labels.to_csv(CODING / "eaton_theuer_labels.csv", index=False)
    # The labels file stays private; its hash, frozen with this report, pins the training data.
    report["labels_sha256"] = hashlib.sha256((CODING / "eaton_theuer_labels.csv").read_bytes()).hexdigest()
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    sys.exit(main())
