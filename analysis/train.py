"""Train the room-by-room heat model as one command (TECH-100).

    python train.py                                # data/ in, output/ out, tracked in MLflow
    python train.py --train some/folder --boot 50  # another data folder, quicker and rougher

Follows SageMaker's script mode: the data comes from an input folder and the model
goes to an output folder. SageMaker passes both in as SM_* environment variables,
and without them the local defaults apply, so the same file runs in either place.

The input folder holds a copy of the collector's database, as wiser.db.gz (the
nightly backup) or wiser.db. If both are there, the .gz is used.

Written to --model-dir:        model.json     every room's fitted numbers (real room names: private)
Written to --output-data-dir:  metrics.json   settings and scores, with bedrooms numbered

Runs are tracked with MLflow when it's installed. SageMaker's scikit-learn
container doesn't have it, so there the run is recorded only in the two files.
"""
import argparse
import gzip
import json
import math
import os
import pathlib
import shutil
import tempfile

from wiser_ml import rooms as rm

HERE = pathlib.Path(__file__).resolve().parent
EXPERIMENT = "room-heat-model"


def read_args(argv=None):
    env = os.environ.get
    p = argparse.ArgumentParser(description="Train the room-by-room heat model.")
    p.add_argument("--train", default=env("SM_CHANNEL_TRAIN", env("SM_CHANNEL_TRAINING", str(HERE / "data"))),
                   help="folder holding wiser.db.gz or wiser.db")
    p.add_argument("--model-dir", default=env("SM_MODEL_DIR", str(HERE / "output" / "model")))
    p.add_argument("--output-data-dir", default=env("SM_OUTPUT_DATA_DIR", str(HERE / "output" / "data")))
    p.add_argument("--boot", type=int, default=300, help="bootstrap refits behind each confidence interval")
    p.add_argument("--winter-from", default=rm.WINTER_FROM)
    p.add_argument("--test-from", default=rm.TEST_FROM, help="weeks from here on are kept back for testing")
    p.add_argument("--end", default=rm.END, help="ignore readings from this date on")
    p.add_argument("--tracking-uri", default=env("MLFLOW_TRACKING_URI"),
                   help="where MLflow keeps its runs (default: output/mlflow.db)")
    return p.parse_args(argv)


def load(folder, end):
    """The tables from the database in `folder`. It's copied to a temporary
    folder first: SQLite may need to write beside a database even to read it."""
    folder = pathlib.Path(folder)
    packed, plain = folder / "wiser.db.gz", folder / "wiser.db"
    if not packed.exists() and not plain.exists():
        raise FileNotFoundError("no wiser.db.gz or wiser.db in %s" % folder)
    with tempfile.TemporaryDirectory() as tmp:
        db = pathlib.Path(tmp) / "wiser.db"
        if packed.exists():
            with gzip.open(packed, "rb") as src, open(db, "wb") as dst:
                shutil.copyfileobj(src, dst)
        else:
            for suffix in ("", "-wal"):             # -wal holds the newest readings of a live copy
                if plain.with_name(plain.name + suffix).exists():
                    shutil.copyfile(plain.with_name(plain.name + suffix), str(db) + suffix)
        return rm.load(db.as_posix(), end)


def _clean(x):
    """JSON has no NaN: a number the model couldn't work out is saved as null."""
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return float(x) if hasattr(x, "dtype") else x


def model_of(result, settings):
    names = rm.public_names(result)
    return _clean({"settings": settings, "rooms": {
        room: {"label": names[room], "values": r["fit"].values, "intervals": r["fit"].intervals,
               "data": r["fit"].data}
        for room, r in result.items()}})


def metrics_of(result):
    """{name: number}. Rooms go by their public labels, since logs get shared."""
    names, out = rm.public_names(result), {}
    nights = [r["nights_test"] for r in result.values() if r["nights_test"]]
    out["rooms"] = len(result)
    out["rooms_night_tested"] = len(nights)
    out["rooms_beating_night_guess"] = sum(n["model"] < n["average"] for n in nights)
    out["rooms_beating_yesterday"] = sum(r["day_test"]["model"] < r["day_test"]["yesterday"] for r in result.values())
    if nights:
        out["night_miss_c"] = sum(n["model"] for n in nights) / len(nights)
        out["night_guess_miss_c"] = sum(n["average"] for n in nights) / len(nights)
    for room, r in result.items():
        label = names[room]
        for term, value in r["fit"].values.items():
            out["%s/%s" % (label, term)] = value
        if r["nights_test"]:
            out["%s/night_miss_c" % label] = r["nights_test"]["model"]
        out["%s/day_miss_c" % label] = r["day_test"]["model"]
    return {k: float(v) for k, v in out.items() if math.isfinite(v)}


def track(args, settings, metrics, result, files):
    """Record the run in MLflow. Returns False if MLflow isn't installed."""
    try:
        import mlflow
    except ImportError:
        return False
    import matplotlib
    matplotlib.use("Agg")
    from wiser_ml import rooms_report as rr

    uri = args.tracking_uri
    if not uri:
        store = HERE / "output"
        store.mkdir(parents=True, exist_ok=True)
        uri = "sqlite:///" + (store / "mlflow.db").as_posix()
    mlflow.set_tracking_uri(uri)
    if mlflow.get_experiment_by_name(EXPERIMENT) is None:
        where = None if args.tracking_uri else (HERE / "output" / "mlartifacts").as_uri()
        mlflow.create_experiment(EXPERIMENT, artifact_location=where)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run():
        mlflow.log_params(settings)
        mlflow.log_metrics(metrics)
        for f in files:
            mlflow.log_artifact(str(f))
        for name, fig in (("loss", rr.loss_chart(result)), ("nights", rr.night_chart(result))):
            mlflow.log_figure(fig, "charts/%s.png" % name)
            rr.plt.close(fig)
    return True


def main(argv=None):
    args = read_args(argv)
    raw = load(args.train, args.end)
    settings = {"boot": args.boot, "winter_from": args.winter_from, "test_from": args.test_from, "end": args.end,
                "data_from": str(raw["temp"].index[0]), "data_to": str(raw["temp"].index[-1])}
    result = rm.analyse(raw, winter_from=args.winter_from, test_from=args.test_from, boot=args.boot)
    metrics = metrics_of(result)

    model_file = pathlib.Path(args.model_dir) / "model.json"
    metrics_file = pathlib.Path(args.output_data_dir) / "metrics.json"
    for path, content in ((model_file, model_of(result, settings)),
                          (metrics_file, {"settings": settings, "metrics": metrics})):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content, indent=2, allow_nan=False), encoding="utf-8")

    tracked = track(args, settings, metrics, result, (model_file, metrics_file))
    for name in ("rooms", "rooms_beating_night_guess", "rooms_beating_yesterday", "night_miss_c", "night_guess_miss_c"):
        if name in metrics:
            print("%s=%.4g" % (name, metrics[name]))
    print("model:", model_file)
    print("MLflow:", "run recorded" if tracked else "not installed, so not tracked")
    return result


if __name__ == "__main__":
    main()
