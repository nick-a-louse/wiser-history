# Analysis (TECH-98)

Machine-learning notebooks on the collector's database. They run on a laptop
(or anywhere with Python), never inside the containers, and read a **copy** of
`wiser.db` opened read-only.

| Notebook | What it answers | Results |
|---|---|---|
| `01_energy_signature.ipynb` | How much gas the whole house burns for the weather: base load (hot water), heat-loss slope, balance temperature, wind and sun effects, tested month by month. Also the yardstick for the blinds and flow-temperature experiments. | [`results/01_energy_signature.md`](results/01_energy_signature.md) |
| `02_room_model.ipynb` | How fast each room loses heat, and how much its radiator, the sun and the wind change that, tested on later weeks. Written up in [`docs/heating-ml-rooms.md`](../docs/heating-ml-rooms.md). | [`results/02_rooms.md`](results/02_rooms.md) |

The code behind the notebooks is in `wiser_ml/` (`data.py` loads tidy daily tables,
`signature.py` holds the whole-house models, `rooms.py` the room-by-room one, and
`report.py` and `rooms_report.py` write the results pages), and is covered by
`tests/test_analysis.py` and `tests/test_rooms.py`. `train.py` and `predict.py` are covered by `tests/test_train.py` and `tests/test_predict.py`,
and `sagemaker_run.py` by `tests/test_sagemaker_run.py`, against a pretend AWS.

## Running it

```bash
pip install -r analysis/requirements.txt
mkdir -p analysis/data
# copy the database from the server (the daily backup is a gzipped snapshot)
scp you@your-server:/opt/appdata/wiser/published/backup/wiser.db.gz analysis/data/
gunzip analysis/data/wiser.db.gz
cd analysis && jupyter lab
```

Without `analysis/data/wiser.db` the notebooks run on a **made-up house**
(`wiser_ml.data.demo_daily`, `wiser_ml.rooms.demo_raw`), so they can be tried anywhere.
Set `WISER_DB` to use another database. `scripts/demo_data.py` makes one that the room
notebook runs on, but its temperatures follow no real physics, so the numbers mean nothing.

## Results

`make_results.py` writes the results pages in [`results/`](results/): findings,
model scores, charts and the most surprising days, with real dates. Bedrooms
are numbered, not named: the script prints the key to the terminal and never saves it.

```bash
cd analysis && python make_results.py data/wiser.db
```

## Training as one command

`train.py` fits the room-by-room model without a notebook (TECH-100):

```bash
cd analysis && python train.py          # reads data/, writes output/, takes about a minute
mlflow ui --backend-store-uri sqlite:///output/mlflow.db     # compare runs at http://localhost:5000
```

It follows SageMaker's *script mode*: the data comes from an input folder and the model goes to an
output folder, both passed in as settings, so the same file is meant to run unchanged on a laptop or in AWS.
Each run's settings, scores and charts are recorded with [MLflow](https://mlflow.org), in `output/`.
Where MLflow isn't installed, as in SageMaker's scikit-learn container, they go only to `metrics.json`.

`model.json` uses the real room names, so keep it private. Scores and printed output number the bedrooms.

`predict.py` uses the saved model to predict each room's hourly temperature change for the held-back weeks.
It holds the functions SageMaker's batch jobs call, and `--compare` checks a batch job's answers against
the ones worked out here. It shows that two runs agree, not how good the model is. Its files in
`output/predict/` also use real room names.

## Running it once in AWS SageMaker

`sagemaker_run.py` runs the same `train.py` and `predict.py` in SageMaker, checks that the answers match
the local ones, and deletes what it made (TECH-100). It needs the AWS CLI, an IAM role for the jobs and a bucket.

```bash
cd analysis && python train.py && python predict.py        # the local answers
python sagemaker_run.py check --bucket NAME                 # looks only
python sagemaker_run.py run --bucket NAME --yes             # costs money
python sagemaker_run.py cleanup --bucket NAME --yes
```

It uploads a copy of the database backup to the private bucket, so that both runs use exactly the same data,
and `cleanup` deletes that copy. Time limits cap the two jobs at about $0.24. It never creates an endpoint.

## Before-and-after experiments

`run_experiment.py` compares the house before and after a change such as new blinds:
whole-house gas against the model's expectation, and each room's overnight cooling rate.
It prints to the terminal and writes nothing. The options are at the top of the file.

## Data and privacy

The database itself never goes in the repo: `analysis/data/` and `analysis/output/`
are gitignored. Notebooks are committed **without outputs** (a test enforces it), so
the code reads cleanly and the results pages are the one published view. Clear outputs
before committing: `jupyter nbconvert --clear-output --inplace *.ipynb`.

Words used are explained in [`GLOSSARY.md`](GLOSSARY.md).
