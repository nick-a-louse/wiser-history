"""Predict with a trained room model, here or in a SageMaker batch job (TECH-100).

    python predict.py                              # predict the held-back weeks with output/model
    python predict.py --compare cloud/input.csv.out    # do a batch job's answers match those?

For each room and hour, it predicts how much the room's temperature changes in
that hour. It writes two files to output/predict (real room names: keep private):

    input.csv         what to predict: upload this to a batch job
    predictions.csv   the answers worked out here

The *_fn functions are the ones SageMaker's scikit-learn container calls. It may
install this file on its own, so they use nothing from wiser_ml. Both ways of
running go through them, so a match means the cloud ran the same model.

This checks that two runs agree. It doesn't measure how good the model is: a
model trained on all the data has already seen these weeks. See metrics.json.
"""
import argparse
import io
import json
import pathlib

import pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
# Each number in the model, and the column it multiplies (see wiser_ml/rooms.py).
COLUMNS = {"loss": "gap", "wind": "gap_wind", "sun": "sun", "radiator": "radiator", "bypass": "bypass",
           "daytime": "awake"}
CSV = "text/csv"


# ---------------------------------------------------------------- called by SageMaker

def model_fn(model_dir):
    """{room: {term: number}} from model.json. A number that couldn't be worked
    out is null there, and counts as no effect."""
    saved = json.loads((pathlib.Path(model_dir) / "model.json").read_text(encoding="utf-8"))
    return {room: {term: r["values"][term] or 0.0 for term in COLUMNS} for room, r in saved["rooms"].items()}


def input_fn(body, content_type):
    if content_type.split(";")[0].strip() != CSV:
        raise ValueError("send %s, not %s" % (CSV, content_type))
    if isinstance(body, (bytes, bytearray)):
        body = bytes(body).decode("utf-8")
    rows = pd.read_csv(io.StringIO(body))
    missing = {"room", "hour", *COLUMNS.values()} - set(rows)
    if missing:
        raise ValueError("missing columns: %s" % ", ".join(sorted(missing)))
    return rows


def predict_fn(rows, model):
    unknown = set(rows["room"]) - set(model)
    if unknown:
        raise ValueError("%d room(s) in the input aren't in the model" % len(unknown))
    numbers = pd.DataFrame.from_dict(model, orient="index").reindex(rows["room"])
    change = sum(numbers[term].to_numpy() * rows[column].to_numpy() for term, column in COLUMNS.items())
    return rows[["room", "hour"]].assign(change_c=change)


def output_fn(predictions, accept):
    return predictions.to_csv(index=False, lineterminator="\n"), CSV


# ---------------------------------------------------------------- run here

def make_input(raw, test_from):
    """One row per room and complete hour from `test_from` on."""
    from wiser_ml import rooms as rm
    parts = []
    for room in raw["temp"]:
        h = rm.hourly(raw, room)
        h = h[h.index >= pd.Timestamp(test_from)]
        parts.append(h[list(COLUMNS.values())].assign(room=room, hour=h.index.strftime("%Y-%m-%dT%H:%M:%SZ")))
    rows = pd.concat(parts, ignore_index=True)
    if rows.empty:
        raise ValueError("no complete hours from %s on" % test_from)
    return rows[["room", "hour", *COLUMNS.values()]]


def largest_difference(ours, theirs):
    """In C. The rows must be the same rooms and hours, in any order."""
    a, b = (pd.read_csv(f).set_index(["room", "hour"])["change_c"] for f in (ours, theirs))
    if len(a) != len(b) or not a.index.sort_values().equals(b.index.sort_values()):
        raise ValueError("the two files don't cover the same rooms and hours (%d and %d rows)" % (len(a), len(b)))
    gap = (a - b.reindex(a.index)).abs()
    if gap.isna().any():
        raise ValueError("%d predictions are blank" % gap.isna().sum())
    return float(gap.max())


def main(argv=None):
    from wiser_ml import rooms as rm
    p = argparse.ArgumentParser(description="Predict hourly temperature changes with a trained room model.")
    p.add_argument("--train", default=str(HERE / "data"), help="folder holding wiser.db.gz or wiser.db")
    p.add_argument("--model-dir", default=str(HERE / "output" / "model"), help="folder holding model.json")
    p.add_argument("--out", default=str(HERE / "output" / "predict"))
    p.add_argument("--test-from", default=rm.TEST_FROM)
    p.add_argument("--end", default=rm.END)
    p.add_argument("--compare", metavar="FILE", help="compare a batch job's output with predictions.csv, and stop")
    p.add_argument("--tolerance", type=float, default=1e-6, help="largest difference, in C, that counts as a match")
    args = p.parse_args(argv)
    out = pathlib.Path(args.out)

    if args.compare:
        worst = largest_difference(out / "predictions.csv", args.compare)
        same = worst <= args.tolerance
        print("%s: largest difference %.3g C" % ("match" if same else "DIFFERENT", worst))
        return 0 if same else 1

    import train
    body = make_input(train.load(args.train, args.end), args.test_from).to_csv(index=False, lineterminator="\n")
    answer, _ = output_fn(predict_fn(input_fn(body, CSV), model_fn(args.model_dir)), CSV)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in (("input.csv", body), ("predictions.csv", answer)):
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    print("%d predictions in %s" % (answer.count("\n") - 1, out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
