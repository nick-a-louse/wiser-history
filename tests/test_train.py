"""TECH-100: the training script, run the way SageMaker runs it."""
import gzip
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
for folder in ("..", "../analysis", "../scripts"):
    sys.path.insert(0, os.path.join(HERE, folder))
pytest.importorskip("pandas")
import train  # noqa: E402
from wiser_ml import rooms as rm  # noqa: E402

TRAIN = os.path.join(HERE, "..", "analysis", "train.py")
FAST = ["--boot", "3", "--winter-from", "2026-11-20"]


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """An input folder holding only the gzipped backup, as in S3."""
    import demo_data
    built, out = tmp_path_factory.mktemp("built"), tmp_path_factory.mktemp("train")
    demo_data.build(str(built), days=35, end=datetime(2026, 12, 20, tzinfo=timezone.utc))
    with open(built / "wiser.db", "rb") as src, gzip.open(out / "wiser.db.gz", "wb", compresslevel=1) as dst:
        shutil.copyfileobj(src, dst)
    return out


def test_runs_as_sagemaker_runs_it(folder, tmp_path):
    """Folders come from SM_* variables, and the container has none of
    matplotlib, statsmodels or MLflow, so the script must not need them."""
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    for name in ("matplotlib", "statsmodels", "mlflow"):
        (blocked / (name + ".py")).write_text("raise ImportError('not in the container')")
    env = dict(os.environ, PYTHONPATH=str(blocked), SM_CHANNEL_TRAIN=str(folder),
               SM_MODEL_DIR=str(tmp_path / "model"), SM_OUTPUT_DATA_DIR=str(tmp_path / "out"))
    done = subprocess.run([sys.executable, TRAIN] + FAST, env=env, cwd=str(tmp_path), capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "not installed" in done.stdout
    model = json.loads((tmp_path / "model" / "model.json").read_text(encoding="utf-8"))
    metrics = json.loads((tmp_path / "out" / "metrics.json").read_text(encoding="utf-8"))["metrics"]
    assert len(model["rooms"]) == metrics["rooms"] == 10

    # The saved model is the one the notebook would fit.
    direct = rm.fit_room(rm.hourly(train.load(folder, rm.END), "Lounge"), winter_from="2026-11-20", boot=0)
    assert model["rooms"]["Lounge"]["values"]["loss"] == pytest.approx(direct.values["loss"])
    assert model["rooms"]["Lounge"]["values"]["bypass"] is None        # couldn't be worked out: null, not NaN

    # Scores and logs carry public labels only.
    assert "Master" not in json.dumps(metrics) + done.stdout
    assert "Bedroom 1/loss" in metrics


def test_run_is_recorded_in_mlflow(folder, tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.chdir(tmp_path)
    uri = "sqlite:///" + (tmp_path / "mlflow.db").as_posix()
    train.main(["--train", str(folder), "--model-dir", str(tmp_path / "m"), "--output-data-dir", str(tmp_path / "o"),
                "--tracking-uri", uri] + FAST)
    client = mlflow.MlflowClient(uri)
    runs = client.search_runs([client.get_experiment_by_name(train.EXPERIMENT).experiment_id])
    assert len(runs) == 1 and runs[0].info.status == "FINISHED"
    assert runs[0].data.params["boot"] == "3" and runs[0].data.metrics["rooms"] == 10
    saved = {f.path for f in client.list_artifacts(runs[0].info.run_id)}
    assert {"model.json", "metrics.json", "charts"} <= saved


def test_says_when_there_is_no_database(tmp_path):
    with pytest.raises(FileNotFoundError, match="wiser.db"):
        train.load(tmp_path, rm.END)
