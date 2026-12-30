"""TECH-100: predictions, made the way SageMaker's container makes them."""
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "analysis"))
pd = pytest.importorskip("pandas")
import numpy as np  # noqa: E402
import predict  # noqa: E402
import train  # noqa: E402
from wiser_ml import rooms as rm  # noqa: E402

FROM = "2026-12-06"


@pytest.fixture(scope="module")
def raw():
    return rm.demo_raw()


@pytest.fixture(scope="module")
def fits(raw):
    return {room: rm.fit_room(rm.hourly(raw, room), room, room in rm.BYPASS_ROOMS, boot=0) for room in raw["temp"]}


@pytest.fixture(scope="module")
def model_dir(fits, tmp_path_factory):
    folder = tmp_path_factory.mktemp("model")
    rooms = {room: {"values": train._clean(fit.values)} for room, fit in fits.items()}
    (folder / "model.json").write_text(json.dumps({"rooms": rooms}), encoding="utf-8")
    return folder


def answer(body, model_dir):
    text, kind = predict.output_fn(predict.predict_fn(predict.input_fn(body, "text/csv"), predict.model_fn(model_dir)),
                                   "text/csv")
    assert kind == "text/csv"
    return text


def test_gives_the_same_answers_as_the_notebooks_model(raw, fits, model_dir):
    """The formula is written out again in predict.py: this keeps them in step."""
    import io
    body = predict.make_input(raw, FROM).to_csv(index=False)
    got = pd.read_csv(io.StringIO(answer(body, model_dir)))
    assert answer(body.encode("utf-8"), model_dir) == answer(body, model_dir)       # bytes or text
    assert set(got["room"]) == set(fits)
    for room, fit in fits.items():
        h = rm.hourly(raw, room)
        want = fit.predict_change(h[h.index >= pd.Timestamp(FROM)]).to_numpy()
        np.testing.assert_allclose(got.loc[got["room"] == room, "change_c"], want, atol=1e-12)


def test_works_as_a_lone_file(raw, model_dir, tmp_path):
    """The container may install predict.py without the wiser_ml folder."""
    shutil.copy(predict.__file__, tmp_path / "predict.py")
    body = predict.make_input(raw, "2026-12-19").to_csv(index=False, lineterminator="\n")
    (tmp_path / "in.csv").write_text(body, encoding="utf-8", newline="\n")
    code = ("import sys, predict as p; body = open('in.csv', encoding='utf-8').read();"
            "print(p.output_fn(p.predict_fn(p.input_fn(body, 'text/csv'), p.model_fn(sys.argv[1])), 'text/csv')[0], end='')")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run([sys.executable, "-c", code, str(model_dir)], cwd=str(tmp_path), env=env,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout == answer(body, model_dir)


def test_writes_files_and_compares_a_batch_jobs_output(raw, model_dir, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(train, "load", lambda folder, end: raw)
    args = ["--out", str(tmp_path)]
    assert predict.main(args + ["--model-dir", str(model_dir)]) == 0
    ours = pd.read_csv(tmp_path / "predictions.csv")
    other = tmp_path / "input.csv.out"

    ours.iloc[::-1].to_csv(other, index=False)                    # same answers, another order
    assert predict.main(args + ["--compare", str(other)]) == 0
    ours.assign(change_c=ours["change_c"] + 0.01).to_csv(other, index=False)
    assert predict.main(args + ["--compare", str(other)]) == 1
    assert "DIFFERENT" in capsys.readouterr().out
    ours.iloc[1:].to_csv(other, index=False)                      # a lost row is an error, not a match
    with pytest.raises(ValueError, match="same rooms"):
        predict.main(args + ["--compare", str(other)])


def test_refuses_input_it_would_get_wrong(raw, model_dir):
    rows = predict.make_input(raw, "2026-12-19")
    with pytest.raises(ValueError, match="text/csv"):
        predict.input_fn("{}", "application/json")
    with pytest.raises(ValueError, match="gap_wind"):
        predict.input_fn(rows.drop(columns="gap_wind").to_csv(index=False), "text/csv")
    with pytest.raises(ValueError, match="aren't in the model"):
        predict.predict_fn(rows.assign(room="Attic"), predict.model_fn(model_dir))
