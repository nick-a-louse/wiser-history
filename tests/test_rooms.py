"""TECH-98: the room-by-room heat model."""
import json
import os
import re
import sys
from datetime import datetime, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "analysis"))
pd = pytest.importorskip("pandas")
import numpy as np  # noqa: E402
from wiser_ml import rooms as rm, rooms_report as rr  # noqa: E402


@pytest.fixture(scope="module")
def raw():
    return rm.demo_raw()


@pytest.fixture(scope="module")
def result(raw):
    return rm.analyse(raw, boot=40)


def test_recovers_the_made_up_house(result):
    for room, truth in rm.DEMO_TRUTH.items():
        v = result[room]["fit"].values
        loss, wind, sun, radiator, bypass, _ = truth
        assert v["loss"] == pytest.approx(loss, rel=0.1), room
        assert v["wind"] == pytest.approx(wind, abs=0.001), room
        assert v["sun"] == pytest.approx(sun, abs=0.1), room
        assert v["radiator"] == pytest.approx(radiator, rel=0.1), room
        if bypass:
            assert v["bypass"] == pytest.approx(bypass, rel=0.1)
    assert list(result)[0] == "Conservatory"                     # leakiest first
    assert np.isnan(result["Lounge"]["fit"].values["bypass"])     # only where there is one


def test_radiator_valve_sensors_fool_the_all_at_once_fit(raw):
    """A sensor beside the radiator reads high while it's hot. The staged fit
    must still find the true loss, and do better than one big regression."""
    fooled = dict(raw, temp=raw["temp"].copy())
    heat = raw["boiler"] * raw["demand"]["Lounge"] / 100
    fooled["temp"]["Lounge"] += 2.0 * heat.ewm(halflife=6).mean()
    h = rm.hourly(fooled, "Lounge")
    true = rm.DEMO_TRUTH["Lounge"][0]
    staged = rm.fit_room(h, boot=0).values["loss"]
    assert staged == pytest.approx(true, rel=0.12)
    assert abs(staged - true) < abs(rm.all_at_once_loss(h) - true)


def test_hours_with_missing_readings_are_left_out(raw):
    holed = dict(raw, temp=raw["temp"].copy())
    gap = pd.Timestamp("2026-11-10 14:20")
    holed["temp"].loc[gap, "Lounge"] = np.nan
    h = rm.hourly(holed, "Lounge")
    assert gap.floor("h") not in h.index
    assert gap.floor("h") + pd.Timedelta(hours=1) in h.index


def test_model_is_tested_only_on_nights_it_has_not_seen(raw, monkeypatch):
    h = rm.hourly(raw, "Bathroom")
    split = pd.Timestamp(rm.TEST_FROM)
    before = rm.held_out_nights(h, split)
    changed = h.copy()
    changed.loc[changed.index >= split, "change"] = -5.0          # later data must not affect the fit
    after = rm.held_out_nights(changed, split)
    assert after["model"] > before["model"] and before["nights"] >= 10


def test_too_little_data_gives_no_number(raw):
    h = rm.hourly(raw, "Office")
    few = h[(h.index >= "2026-11-20") & (h.index < "2026-11-23")]
    assert np.isnan(rm.fit_room(few, boot=0).values["loss"])


def test_public_names_name_nobody():
    names = rm.public_names(["Zed's Bedroom", "Conservatory", "Amy's Bedroom", "Top Bathroom", "Master Bedroom", "Amy"])
    assert names == {"Zed's Bedroom": "Bedroom 1", "Conservatory": "Conservatory", "Amy's Bedroom": "Bedroom 2",
                     "Top Bathroom": "Top bathroom", "Master Bedroom": "Bedroom 3", "Amy": "Bedroom 4"}


def test_results_page_is_written_without_private_names(raw, tmp_path):
    renamed = dict(raw, temp=raw["temp"].rename(columns={"Office": "Zed's Bedroom"}),
                   demand=raw["demand"].rename(columns={"Office": "Zed's Bedroom"}))
    page, _ = rr.write_results_page(renamed, tmp_path, "December 2026", "MADE-UP DEMO DATA", boot=10)
    text = page.read_text(encoding="utf-8")
    assert "Zed" not in text and "Bedroom 1" in text
    for img in ("loss", "nights"):
        assert (tmp_path / "img" / "02_rooms" / (img + ".png")).stat().st_size > 1000
    for block in text.split("\n\n"):
        rows = [line for line in block.splitlines() if line.startswith("|")]
        if rows:
            assert len({r.count("|") for r in rows}) == 1, rows[0]


def test_committed_page_names_no_one():
    page = open(os.path.join(HERE, "..", "analysis", "results", "02_rooms.md"), encoding="utf-8").read()
    rooms = re.findall(r"^\| ([^|]+?) \|", page, re.M)
    assert rooms and all(r == "Room" or r.lower() in rm.ORDINARY_ROOMS or re.fullmatch(r"Bedroom \d", r) for r in rooms)


def test_runs_on_the_websites_demo_database(tmp_path):
    """scripts/demo_data.py has made-up temperatures with no real physics, so
    this checks only that the whole path runs, and admits what it can't tell."""
    sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
    import demo_data
    demo_data.build(str(tmp_path), days=45, end=datetime(2026, 12, 20, tzinfo=timezone.utc))
    raw = rm.load(str(tmp_path / "wiser.db"))
    one = {k: (v[["Lounge", "Conservatory"]] if k in ("temp", "demand") else v) for k, v in raw.items()}
    result = rm.analyse(one, boot=5)
    main, behind, tests = rr.tables(result)
    assert len(main) == len(behind) == len(tests) == 2
    assert np.isnan(result["Lounge"]["fit"].values["sun"])        # the heating runs every day


def test_the_notebook_calls_things_that_exist():
    nb = json.load(open(os.path.join(HERE, "..", "analysis", "02_room_model.ipynb"), encoding="utf-8"))
    code = "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
    for module, prefix in ((rm, "rm"), (rr, "rr")):
        for name in set(re.findall(r"\b%s\.(\w+)" % prefix, code)):
            assert hasattr(module, name), name
