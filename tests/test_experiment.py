"""TECH-98: before-and-after comparisons."""
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "analysis"))
pd = pytest.importorskip("pandas")
pytest.importorskip("statsmodels")
from wiser_ml import data, experiment  # noqa: E402

START, END = "2026-03-01", "2026-03-28"


def test_a_large_saving_is_detected_and_no_change_is_not():
    daily, hourly = data.demo_daily()
    same = experiment.gas_effect(daily, hourly, START, END)
    assert not same["detected"]

    cut = daily.copy()
    cut.loc[START:END, "gas_kwh"] -= 8.0
    saved = experiment.gas_effect(cut, hourly, START, END)
    assert saved["detected"]
    assert saved["diff_kwh_per_day"] == pytest.approx(same["diff_kwh_per_day"] - 8.0)
    assert saved["effect_low"] < -8.0 < saved["effect_high"]


def test_overnight_cooling_finds_the_room_that_changed():
    idx = pd.date_range("2026-01-01", "2026-01-21", freq="5min")
    hourly = pd.DataFrame({"temp_c": 5.0}, index=pd.date_range(idx[0], idx[-1], freq="h"))
    boiler = pd.DataFrame({"boiler_relay": np.where(idx.hour.isin([23, 0, 1, 2, 3, 4, 5]), "Off", "On")},
                          index=idx)
    # Each evening restarts at 19 C and cools; "A" cools 30% slower from day 11.
    hours = ((idx.hour + idx.minute / 60) - 23) % 24
    frames = []
    for room in ("A", "B"):
        rate = np.where((room == "A") & (idx >= "2026-01-11"), 0.14, 0.2)
        frames.append(pd.DataFrame({"room": room, "temp_c": 19 - rate * hours}, index=idx))
    nights = experiment.night_cooling(pd.concat(frames).sort_index(), boiler, hourly)

    table = experiment.cooling_change(nights, {"A": "2026-01-11"})
    assert table.loc["A", "controls_pct"] == pytest.approx(0, abs=3)
    assert table.loc["A", "against_controls_pct"] == pytest.approx(-30, abs=4)

    with pytest.raises(ValueError):
        experiment.cooling_change(nights, {"Nowhere": "2026-01-11"})


def test_nights_after_an_unheated_evening_are_left_out():
    idx = pd.date_range("2026-01-01", "2026-01-11", freq="5min")
    hourly = pd.DataFrame({"temp_c": 5.0}, index=pd.date_range(idx[0], idx[-1], freq="h"))
    # Heating runs 17:00 to 23:00, but only from 6 January.
    on = (idx.hour >= 17) & (idx.hour < 23) & (idx >= "2026-01-06")
    boiler = pd.DataFrame({"boiler_relay": np.where(on, "On", "Off")}, index=idx)
    rooms = pd.DataFrame({"room": "A", "temp_c": 19.0}, index=idx)

    heated = experiment.night_cooling(rooms, boiler, hourly)
    assert heated["night"].min() == pd.Timestamp("2026-01-06")
    every = experiment.night_cooling(rooms, boiler, hourly, min_evening_heating=0)
    assert every["night"].min() < pd.Timestamp("2026-01-06")
