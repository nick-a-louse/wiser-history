"""Run the room model once in AWS SageMaker, compare it with this computer, tidy up (TECH-100).

    python train.py && python predict.py            # the local answers to compare with
    python sagemaker_run.py check   --bucket NAME   # look only: who am I, is anything there already?
    python sagemaker_run.py run     --bucket NAME --yes      # costs money
    python sagemaker_run.py cleanup --bucket NAME --yes      # delete what `run` made

`run` uploads the data and code to sagemaker-run/<run id>/ in the bucket, then:
training job -> Model Registry -> batch transform -> download -> compare.
It creates no endpoint, so nothing keeps running. Both jobs have time limits.

Everything made is written to output/aws/run.json as it's made, and `cleanup`
deletes only what's listed there. Needs the AWS CLI, signed in with
`aws login --profile wiser-sagemaker`; there are no keys or account details here.
"""
import argparse
import datetime
import json
import math
import os
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import time

import predict

HERE = pathlib.Path(__file__).resolve().parent
REGION = "eu-west-2"
ROLE = "wiser-sagemaker-job"
FOLDER = "sagemaker-run"
GROUP = "wiser-room-heat-model"
MACHINE = "ml.m5.xlarge"
USD_PER_HOUR = 0.266                    # London, training and batch transform, AWS price list December 2026
TRAIN_LIMIT_S, TRANSFORM_LIMIT_S = 1800, 1500
MAX_USD = 1.0
# AWS's own scikit-learn container. The number is AWS's public registry for London, not a private account.
IMAGE = "764974769150.dkr.ecr.eu-west-2.amazonaws.com/sagemaker-scikit-learn:1.9-0-cpu-py3"
LOG_GROUPS = ("/aws/sagemaker/TrainingJobs", "/aws/sagemaker/TransformJobs")
POLL_S = 15
MAX_MISSES = 20                         # about 5 minutes


class AwsError(RuntimeError):
    pass


def aws(*args, body=None, profile="wiser-sagemaker"):
    """Run one AWS CLI command and return its JSON answer (None if it gives none)."""
    exe = shutil.which("aws") or os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Amazon", "AWSCLIV2", "aws.exe")
    command = [exe, *args, "--profile", profile, "--region", REGION, "--output", "json", "--no-cli-pager"]
    with tempfile.TemporaryDirectory() as tmp:
        if body is not None:
            request = pathlib.Path(tmp) / "request.json"
            request.write_text(json.dumps(body), encoding="utf-8")
            command += ["--cli-input-json", "file://" + request.as_posix()]
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise AwsError("aws %s: %s" % (" ".join(args[:2]), done.stderr.strip()))
    try:
        return json.loads(done.stdout) if done.stdout.strip() else None
    except ValueError:
        return None                     # `aws s3 cp` prints progress, not JSON


class Record:
    """What has been made so far, saved after every step so cleanup always knows."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def set(self, **values):
        self.data.update(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")


def bundle(path, names):
    """A tarball of code only. Never the whole folder: data/ holds the database."""
    def code_only(info):
        return info if info.isdir() and "__pycache__" not in info.name or info.name.endswith(".py") else None
    with tarfile.open(path, "w:gz") as tar:
        for name in names:
            tar.add(HERE / name, arcname=name, filter=code_only)


def wait(describe, status_key, limit_s, stop):
    """Poll a job until it ends. If it outlasts limit_s, stop it. A few failed
    looks in a row (Wi-Fi dropping, say) are let pass, since the job carries on."""
    began, last, misses = time.monotonic(), None, 0
    while True:
        try:
            job, misses = describe(), 0
        except AwsError as e:
            misses += 1
            if misses > MAX_MISSES:
                raise AwsError("lost sight of the job, which may still be running: run `cleanup`. %s" % e)
            time.sleep(POLL_S)
            continue
        status = job[status_key]
        if status != last:
            print("  %s (%.0f s)" % (status, time.monotonic() - began), flush=True)
            last = status
        if status == "Completed":
            return job
        if status in ("Failed", "Stopped"):
            raise AwsError("job %s: %s" % (status.lower(), job.get("FailureReason", "no reason given")))
        if time.monotonic() - began > limit_s and status != "Stopping":
            stop()
        time.sleep(POLL_S)


def machine_seconds(job, waited):
    """How long a batch job's machine ran, which is what's billed. The wait for
    AWS to find a machine isn't. Falls back to the whole wait if AWS doesn't say."""
    try:
        start, end = (datetime.datetime.fromisoformat(job[k]) for k in ("TransformStartTime", "TransformEndTime"))
        return math.ceil((end - start).total_seconds())
    except KeyError:
        return math.ceil(waited)


def check(aws=aws):
    who = aws("sts", "get-caller-identity")
    print("signed in as", who["Arn"].split(":", 5)[5])
    there = {
        "training jobs": aws("sagemaker", "list-training-jobs")["TrainingJobSummaries"],
        "models": aws("sagemaker", "list-models")["Models"],
        "batch jobs": aws("sagemaker", "list-transform-jobs")["TransformJobSummaries"],
        "model groups": aws("sagemaker", "list-model-package-groups")["ModelPackageGroupSummaryList"]}
    for name, items in there.items():
        print("%s: %d" % (name, len(items)))
    return who["Account"], sum(len(x) for x in there.values())


def numbers(x, path=""):
    """{path: number or None} for everything in a nested structure."""
    if isinstance(x, dict):
        return {k: v for key, value in x.items() for k, v in numbers(value, "%s/%s" % (path, key)).items()}
    if isinstance(x, list):
        return {k: v for i, value in enumerate(x) for k, v in numbers(value, "%s/%d" % (path, i)).items()}
    return {path: x}


def compare_models(ours, theirs):
    """Largest relative difference between two model.json files. Anything that
    isn't a number, and which numbers are missing, must be identical."""
    a, b = (numbers(json.loads(pathlib.Path(f).read_text(encoding="utf-8"))) for f in (ours, theirs))
    if set(a) != set(b):
        raise ValueError("the two models don't hold the same things")
    worst = 0.0
    for k in a:
        if isinstance(a[k], (int, float)) and isinstance(b[k], (int, float)):
            worst = max(worst, 0.0 if a[k] == b[k] else abs(a[k] - b[k]) / max(abs(a[k]), abs(b[k])))
        elif a[k] != b[k]:
            raise ValueError("the two models differ at a value that isn't a number")
    return worst


def run(bucket, data, local, out, boot=300, aws=aws):
    local, out, record = pathlib.Path(local), pathlib.Path(out), Record(pathlib.Path(out) / "run.json")
    if record.data and not record.data.get("cleaned"):
        raise SystemExit("an earlier run hasn't been cleaned up: run `cleanup` first")
    ours = [local / "model" / "model.json", local / "predict" / "input.csv", local / "predict" / "predictions.csv"]
    for f in [pathlib.Path(data)] + ours:
        if not f.exists():
            raise SystemExit("missing %s: run train.py and predict.py first" % f)
    most = (TRAIN_LIMIT_S + TRANSFORM_LIMIT_S) / 3600 * USD_PER_HOUR
    if most > MAX_USD:
        raise SystemExit("the time limits allow $%.2f, over the $%.2f limit" % (most, MAX_USD))
    print("the time limits cap the two jobs at about $%.2f before tax" % most)
    account, already = check(aws)
    if already:
        raise SystemExit("SageMaker isn't empty: look at what's there before running")

    run_id = "wiser-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    key = "%s/%s" % (FOLDER, run_id)
    s3 = "s3://%s/%s" % (bucket, key)
    role = "arn:aws:iam::%s:role/%s" % (account, ROLE)
    record.data = {}
    record.set(run_id=run_id, s3=s3)

    print("uploading")
    with tempfile.TemporaryDirectory() as tmp:
        bundle(pathlib.Path(tmp) / "train.tar.gz", ["train.py", "wiser_ml"])
        bundle(pathlib.Path(tmp) / "predict.tar.gz", ["predict.py"])
        for source, name in ((pathlib.Path(tmp) / "train.tar.gz", "code/train.tar.gz"),
                             (pathlib.Path(tmp) / "predict.tar.gz", "code/predict.tar.gz"),
                             (pathlib.Path(data), "data/wiser.db.gz"), (ours[1], "input/input.csv")):
            aws("s3", "cp", str(source), "%s/%s" % (s3, name), "--only-show-errors")

    print("training")
    record.set(training_job=run_id)
    aws("sagemaker", "create-training-job", body={
        "TrainingJobName": run_id, "RoleArn": role,
        "AlgorithmSpecification": {"TrainingImage": IMAGE, "TrainingInputMode": "File"},
        # The container reads each setting as JSON, so text needs its own quotes.
        "HyperParameters": {k: json.dumps(v) for k, v in {
            "sagemaker_program": "train.py", "sagemaker_submit_directory": s3 + "/code/train.tar.gz",
            "sagemaker_region": REGION, "sagemaker_container_log_level": 20, "boot": boot}.items()},
        "InputDataConfig": [{"ChannelName": "train", "DataSource": {"S3DataSource": {
            "S3DataType": "S3Prefix", "S3Uri": s3 + "/data/", "S3DataDistributionType": "FullyReplicated"}}}],
        "OutputDataConfig": {"S3OutputPath": s3 + "/trained"},
        "ResourceConfig": {"InstanceType": MACHINE, "InstanceCount": 1, "VolumeSizeInGB": 10},
        "StoppingCondition": {"MaxRuntimeInSeconds": TRAIN_LIMIT_S}})
    job = wait(lambda: aws("sagemaker", "describe-training-job", "--training-job-name", run_id), "TrainingJobStatus",
               TRAIN_LIMIT_S + 900, lambda: aws("sagemaker", "stop-training-job", "--training-job-name", run_id))
    record.set(training_seconds=job.get("BillableTimeInSeconds", 0))
    trained = job["ModelArtifacts"]["S3ModelArtifacts"]

    print("registering")
    record.set(group=GROUP)
    aws("sagemaker", "create-model-package-group", body={"ModelPackageGroupName": GROUP})
    package = aws("sagemaker", "create-model-package", body={
        "ModelPackageGroupName": GROUP, "ModelApprovalStatus": "Approved",
        "InferenceSpecification": {
            "Containers": [{"Image": IMAGE, "ModelDataUrl": trained, "Environment": {
                "SAGEMAKER_PROGRAM": "predict.py", "SAGEMAKER_SUBMIT_DIRECTORY": s3 + "/code/predict.tar.gz",
                "SAGEMAKER_REGION": REGION, "SAGEMAKER_CONTAINER_LOG_LEVEL": "20"}}],
            "SupportedTransformInstanceTypes": [MACHINE],
            "SupportedContentTypes": ["text/csv"], "SupportedResponseMIMETypes": ["text/csv"]}})["ModelPackageArn"]
    record.set(package=package, model=run_id)
    aws("sagemaker", "create-model", body={
        "ModelName": run_id, "ExecutionRoleArn": role, "Containers": [{"ModelPackageName": package}]})

    print("predicting")
    record.set(transform_job=run_id)
    began = time.monotonic()
    aws("sagemaker", "create-transform-job", body={
        "TransformJobName": run_id, "ModelName": run_id, "BatchStrategy": "SingleRecord", "MaxPayloadInMB": 5,
        "ModelClientConfig": {"InvocationsTimeoutInSeconds": 300, "InvocationsMaxRetries": 0},
        "TransformInput": {"DataSource": {"S3DataSource": {"S3DataType": "S3Prefix", "S3Uri": s3 + "/input/"}},
                           "ContentType": "text/csv", "SplitType": "None"},
        "TransformOutput": {"S3OutputPath": s3 + "/predicted", "Accept": "text/csv"},
        "TransformResources": {"InstanceType": MACHINE, "InstanceCount": 1}})
    job = wait(lambda: aws("sagemaker", "describe-transform-job", "--transform-job-name", run_id), "TransformJobStatus",
         TRANSFORM_LIMIT_S, lambda: aws("sagemaker", "stop-transform-job", "--transform-job-name", run_id))
    record.set(transform_seconds=machine_seconds(job, time.monotonic() - began))

    print("comparing")
    cloud = out / "cloud"
    cloud.mkdir(parents=True, exist_ok=True)
    aws("s3", "cp", trained, str(cloud / "model.tar.gz"), "--only-show-errors")
    aws("s3", "cp", s3 + "/predicted/input.csv.out", str(cloud / "input.csv.out"), "--only-show-errors")
    with tarfile.open(cloud / "model.tar.gz") as tar:
        (cloud / "model.json").write_bytes(tar.extractfile(
            next(m for m in tar.getmembers() if pathlib.PurePosixPath(m.name).name == "model.json")).read())
    model_gap = compare_models(ours[0], cloud / "model.json")
    predicted_gap = predict.largest_difference(ours[2], cloud / "input.csv.out")
    usd = (record.data["training_seconds"] + record.data["transform_seconds"]) / 3600 * USD_PER_HOUR
    record.set(model_gap=model_gap, predicted_gap_c=predicted_gap, estimated_usd=round(usd, 3))
    same = model_gap <= 1e-6 and predicted_gap <= 1e-6
    print("%s: model numbers within %.2g (relative), predictions within %.2g C"
          % ("match" if same else "DIFFERENT", model_gap, predicted_gap))
    print("estimated cost $%.3f before tax; now run `cleanup`" % usd)
    return same


def cleanup(out, aws=aws):
    """Delete what the last run made. Safe to repeat. Returns what's still there."""
    record = Record(pathlib.Path(out) / "run.json")
    made, left = record.data, []
    if not made:
        print("nothing recorded, so nothing to delete")
        return left

    def attempt(what, *args):
        try:
            aws(*args)
            print("deleted", what)
        except AwsError as e:
            gone = any(s in str(e).lower() for s in ("could not find", "does not exist", "not found", "notfound"))
            if not gone:
                left.append(what)
                print("NOT deleted: %s\n  %s" % (what, e))

    for kind, name in (("training", made.get("training_job")), ("transform", made.get("transform_job"))):
        if name:
            try:
                job = aws("sagemaker", "describe-%s-job" % kind, "--%s-job-name" % kind, name)
                if job["%sJobStatus" % kind.title()] in ("InProgress", "Stopping"):
                    aws("sagemaker", "stop-%s-job" % kind, "--%s-job-name" % kind, name)
                    left.append("%s job (stopping: run cleanup again in a few minutes)" % kind)
            except AwsError:
                pass                    # never started, or already deleted
    if left:
        print("\n".join(left))
        return left
    if made.get("model"):
        attempt("model", "sagemaker", "delete-model", "--model-name", made["model"])
    if made.get("package"):
        attempt("registered model", "sagemaker", "delete-model-package", "--model-package-name", made["package"])
    if made.get("group"):
        attempt("model group", "sagemaker", "delete-model-package-group", "--model-package-group-name", made["group"])
    if made.get("training_job"):
        attempt("training job", "sagemaker", "delete-training-job", "--training-job-name", made["training_job"])
    if "/%s/wiser-" % FOLDER not in made["s3"]:
        raise SystemExit("won't delete %s: it isn't one of this script's folders" % made["s3"])
    attempt("files", "s3", "rm", made["s3"] + "/", "--recursive", "--only-show-errors")
    for group in LOG_GROUPS:            # shared by every job in the account, so only delete it if it's all ours
        try:
            streams = aws("logs", "describe-log-streams", "--log-group-name", group)["logStreams"]
        except AwsError:
            continue
        if all(s["logStreamName"].startswith(made["run_id"]) for s in streams):
            attempt("logs " + group, "logs", "delete-log-group", "--log-group-name", group)
        else:
            left.append("logs " + group)
            print("kept %s: it holds other jobs' logs too" % group)
    if not left:
        record.set(cleaned=True)
        print("everything deleted. AWS keeps a record of the batch job, which costs nothing")
    return left


def main(argv=None):
    p = argparse.ArgumentParser(description="Run the room model once in SageMaker, compare, and tidy up.")
    p.add_argument("action", choices=("check", "run", "cleanup"))
    p.add_argument("--bucket", default=os.environ.get("WISER_BUCKET"), help="or set WISER_BUCKET")
    p.add_argument("--data", default=str(HERE / "data" / "wiser.db.gz"), help="the backup the local run used")
    p.add_argument("--local", default=str(HERE / "output"), help="where train.py and predict.py wrote their results")
    p.add_argument("--out", default=str(HERE / "output" / "aws"))
    p.add_argument("--boot", type=int, default=300, help="must match the local run")
    p.add_argument("--yes", action="store_true", help="needed for run and cleanup")
    args = p.parse_args(argv)
    if args.action == "check":
        check()
        return 0
    if not args.yes:
        p.error("add --yes to %s" % args.action)
    if args.action == "cleanup":
        return 1 if cleanup(args.out) else 0
    if not args.bucket:
        p.error("give --bucket or set WISER_BUCKET")
    return 0 if run(args.bucket, args.data, args.local, args.out, args.boot) else 1


if __name__ == "__main__":
    raise SystemExit(main())
