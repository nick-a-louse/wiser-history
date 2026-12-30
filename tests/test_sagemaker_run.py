"""TECH-100: the AWS run, against a pretend AWS that really runs the uploaded code."""
import gzip
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
for folder in ("..", "../analysis", "../scripts"):
    sys.path.insert(0, os.path.join(HERE, folder))
pytest.importorskip("pandas")
import predict  # noqa: E402
import sagemaker_run as sr  # noqa: E402
import train  # noqa: E402

BUCKET = "made-up-bucket"
BOOT = 2


class PretendAws:
    """Keeps files in a folder, and runs jobs by unpacking the uploaded code."""

    def __init__(self, root, training_status="Completed"):
        self.root, self.calls, self.jobs, self.training_status = pathlib.Path(root), [], {}, training_status
        self.streams = {g: [] for g in sr.LOG_GROUPS}

    def path(self, url):
        assert url.startswith("s3://%s/%s/" % (BUCKET, sr.FOLDER)), "outside the folder the policy allows: " + url
        return self.root / url[len("s3://"):]

    def unpack(self, url, name):
        where = self.root / name
        with tarfile.open(self.path(url)) as tar:
            names = tar.getnames()
            tar.extractall(where, filter="data")
        assert not [n for n in names if "data/" in n or ".db" in n or "output" in n], names
        return where

    def __call__(self, service, action, *args, body=None):
        self.calls.append(action)
        if (service, action) == ("s3", "cp"):
            source, target = (self.path(a) if a.startswith("s3://") else pathlib.Path(a) for a in args[:2])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, target)
        elif (service, action) == ("s3", "rm"):
            shutil.rmtree(self.path(args[0]))
        elif action == "get-caller-identity":
            return {"Arn": "arn:aws:iam::000000000000:user/wiser-sagemaker-laptop", "Account": "000000000000"}
        elif action == "list-training-jobs":
            return {"TrainingJobSummaries": []}
        elif action == "list-models":
            return {"Models": []}
        elif action == "list-transform-jobs":
            return {"TransformJobSummaries": []}
        elif action == "list-model-package-groups":
            return {"ModelPackageGroupSummaryList": []}
        elif action == "create-training-job":
            return self.train(body)
        elif action == "create-model-package":
            self.package = body["InferenceSpecification"]["Containers"][0]
            return {"ModelPackageArn": "arn:pretend"}
        elif action == "create-model":
            assert body["Containers"] == [{"ModelPackageName": "arn:pretend"}]
        elif action == "create-transform-job":
            return self.transform(body)
        elif action in ("describe-training-job", "describe-transform-job"):
            return self.jobs[action.split("-")[1]]
        elif action == "describe-log-streams":
            return {"logStreams": [{"logStreamName": s} for s in self.streams[args[1]]]}

    def train(self, body):
        assert body["ResourceConfig"]["InstanceType"] == "ml.m5.xlarge"
        self.streams[sr.LOG_GROUPS[0]].append(body["TrainingJobName"] + "/algo-1")
        if self.training_status != "Completed":
            self.jobs["training"] = {"TrainingJobStatus": self.training_status, "FailureReason": "pretend reason"}
            return
        settings = {k: json.loads(v) for k, v in body["HyperParameters"].items()}
        code = self.unpack(settings["sagemaker_submit_directory"], "opt-train")
        model = self.root / "opt-model"
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env.update(SM_MODEL_DIR=str(model), SM_OUTPUT_DATA_DIR=str(self.root / "opt-out"),
                   SM_CHANNEL_TRAIN=str(self.path(body["InputDataConfig"][0]["DataSource"]["S3DataSource"]["S3Uri"])),
                   MLFLOW_TRACKING_URI="sqlite:///" + (self.root / "ml.db").as_posix())
        subprocess.run([sys.executable, settings["sagemaker_program"], "--boot", str(settings["boot"])],
                       cwd=code, env=env, check=True, capture_output=True)
        url = "%s/%s/output/model.tar.gz" % (body["OutputDataConfig"]["S3OutputPath"], body["TrainingJobName"])
        self.path(url).parent.mkdir(parents=True)
        with tarfile.open(self.path(url), "w:gz") as tar:
            tar.add(model / "model.json", arcname="model.json")
        self.jobs["training"] = {"TrainingJobStatus": "Completed", "BillableTimeInSeconds": 120,
                                 "ModelArtifacts": {"S3ModelArtifacts": url}}

    def transform(self, body):
        code = self.unpack(self.package["Environment"]["SAGEMAKER_SUBMIT_DIRECTORY"], "opt-predict")
        assert os.listdir(code) == ["predict.py"] == [self.package["Environment"]["SAGEMAKER_PROGRAM"]]
        source = next(self.path(body["TransformInput"]["DataSource"]["S3DataSource"]["S3Uri"]).iterdir())
        rows = predict.input_fn(source.read_bytes(), body["TransformInput"]["ContentType"])
        text, _ = predict.output_fn(predict.predict_fn(rows, predict.model_fn(self.root / "opt-model")), "text/csv")
        out = self.path(body["TransformOutput"]["S3OutputPath"] + "/" + source.name + ".out")
        out.parent.mkdir(parents=True)
        out.write_text(text, encoding="utf-8", newline="\n")
        self.jobs["transform"] = {"TransformJobStatus": "Completed"}


@pytest.fixture(scope="module")
def local(tmp_path_factory):
    """The run on this computer: data, model and predictions."""
    import demo_data
    root = tmp_path_factory.mktemp("local")
    demo_data.build(str(root / "built"), days=35, end=datetime(2026, 12, 20, tzinfo=timezone.utc))
    (root / "data").mkdir()
    with open(root / "built" / "wiser.db", "rb") as src, gzip.open(root / "data" / "wiser.db.gz", "wb", compresslevel=1) as dst:
        shutil.copyfileobj(src, dst)
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(root)                  # MLflow leaves its files in the current folder
        train.main(["--train", str(root / "data"), "--model-dir", str(root / "model"), "--boot", str(BOOT),
                    "--output-data-dir", str(root / "out"), "--tracking-uri", "sqlite:///" + (root / "ml.db").as_posix()])
    predict.main(["--train", str(root / "data"), "--model-dir", str(root / "model"), "--out", str(root / "predict")])
    return root


def start(local, out, pretend):
    return sr.run(BUCKET, local / "data" / "wiser.db.gz", local, out, boot=BOOT, aws=pretend)


def test_whole_run_matches_then_cleans_up(local, tmp_path, capsys):
    pretend = PretendAws(tmp_path / "s3")
    assert start(local, tmp_path / "aws", pretend) is True
    assert "match" in capsys.readouterr().out
    assert not [c for c in pretend.calls if "endpoint" in c]
    with pytest.raises(SystemExit, match="cleaned up"):                # one run at a time
        start(local, tmp_path / "aws", pretend)

    other = tmp_path / "s3" / BUCKET / sr.FOLDER / "someone-elses.txt"
    other.write_text("keep")
    pretend.streams[sr.LOG_GROUPS[1]] = ["another-job/algo-1"]
    assert sr.cleanup(tmp_path / "aws", aws=pretend) == ["logs " + sr.LOG_GROUPS[1]]      # not all ours, so kept
    assert os.listdir(other.parent) == ["someone-elses.txt"]
    for action in ("delete-model", "delete-model-package", "delete-model-package-group", "delete-training-job"):
        assert action in pretend.calls
    assert pretend.calls.count("delete-log-group") == 1


def test_a_failed_job_stops_the_run_and_can_be_cleaned_up(local, tmp_path):
    pretend = PretendAws(tmp_path / "s3", training_status="Failed")
    with pytest.raises(sr.AwsError, match="pretend reason"):
        start(local, tmp_path / "aws", pretend)
    assert "create-transform-job" not in pretend.calls
    assert sr.cleanup(tmp_path / "aws", aws=pretend) == []
    assert "delete-training-job" in pretend.calls and "delete-model" not in pretend.calls


def test_a_job_that_runs_too_long_is_stopped(monkeypatch):
    monkeypatch.setattr(sr, "POLL_S", 0)
    state = {"s": "InProgress"}
    with pytest.raises(sr.AwsError, match="stopped"):
        sr.wait(lambda: dict(state), "s", -1, lambda: state.update(s="Stopped"))


def test_a_dropped_connection_is_let_pass_but_not_for_ever(monkeypatch):
    monkeypatch.setattr(sr, "POLL_S", 0)
    answers = [sr.AwsError("no network")] * 3 + [{"s": "Completed"}]

    def describe():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert sr.wait(describe, "s", 60, None) == {"s": "Completed"}
    answers = [sr.AwsError("no network")] * (sr.MAX_MISSES + 1)
    with pytest.raises(sr.AwsError, match="may still be running"):
        sr.wait(describe, "s", 60, None)


def test_cost_counts_the_machine_not_the_queue():
    job = {"TransformStartTime": "2026-12-01T10:03:00.500000+00:00", "TransformEndTime": "2026-12-01T10:04:00+00:00"}
    assert sr.machine_seconds(job, 300) == 60
    assert sr.machine_seconds({}, 299.2) == 300


def test_time_limits_keep_the_cost_under_the_agreed_dollar():
    assert (sr.TRAIN_LIMIT_S + sr.TRANSFORM_LIMIT_S) / 3600 * sr.USD_PER_HOUR < sr.MAX_USD == 1.0


def test_run_and_cleanup_need_a_yes():
    for action in ("run", "cleanup"):
        with pytest.raises(SystemExit):
            sr.main([action, "--bucket", BUCKET])


def test_different_models_are_noticed(tmp_path):
    for name, loss in (("a", 0.02), ("b", 0.02), ("c", 0.03), ("d", None)):
        (tmp_path / name).write_text(json.dumps({"rooms": {"Lounge": {"loss": loss, "sun": None}}}))
    assert sr.compare_models(tmp_path / "a", tmp_path / "b") == 0
    assert sr.compare_models(tmp_path / "a", tmp_path / "c") > 0.3
    with pytest.raises(ValueError):
        sr.compare_models(tmp_path / "a", tmp_path / "d")
