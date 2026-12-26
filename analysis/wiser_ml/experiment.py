"""Did a change to the house make a difference? (TECH-98, blinds experiment)

Two measures, because they have very different sensitivity:

gas_effect      Whole house. Train the full model on days BEFORE the change,
                predict the days after, compare with the gas really used.
                The uncertainty comes from "placebo windows": how far off the
                model is over the same number of days when nothing changed.
                Small effects will not show here.

night_cooling   Room by room. On nights with the heating off, how fast does
                each room cool per degree of inside-outside difference?
                Rooms that had the change are compared with rooms that didn't,
                so weather and season differences largely cancel.
                Only nights after a heated evening count: a room cools
                differently after a day without heating, so mild-season
                nights are no baseline for winter ones.
"""
import numpy as np
import pandas as pd

from . import signature as sg
from .data import connect, home_days, hot_water_kwh


def gas_effect(daily, hourly, start, end, train_before=None):
    """Actual minus expected gas for [start, end]. Negative means a saving.
    `train_before` ends the training data earlier than `start`, for a change
    made in stages."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    before = daily[daily.index < pd.Timestamp(train_before or start)]
    during = home_days(daily[(daily.index >= start) & (daily.index <= end)])
    if during.empty:
        raise ValueError("no complete days at home between %s and %s" % (start.date(), end.date()))

    hw = hot_water_kwh(before)
    hw = hw["kwh"] if hw else None
    model = sg.fit(before, hourly, "full", hot_water=hw)
    expected = model.predict(during, hourly)
    diff = (during["gas_kwh"] - expected).dropna()
    n = len(diff)

    _, _, held_out = sg.leave_one_month_out(before, hourly, "full", hot_water=hw)
    resid = (held_out["actual"] - held_out["predicted"]).sort_index()
    if len(resid) < 2 * n:
        raise ValueError("window of %d days is too long to judge from %d earlier days" % (n, len(resid)))
    placebo = resid.rolling(n).mean().dropna()
    low, high = placebo.quantile([0.025, 0.975])

    mean = float(diff.mean())
    return {
        "days": n,
        "actual_kwh": float(during.loc[diff.index, "gas_kwh"].sum()),
        "expected_kwh": float(expected.loc[diff.index].sum()),
        "diff_kwh_per_day": mean,
        # What the change itself could plausibly be, once the model's usual
        # error over a window this long is taken off.
        "effect_low": mean - float(high),
        "effect_high": mean - float(low),
        "detected": bool(mean < low or mean > high),
    }


def load_rooms(db_path):
    """(room readings, boiler samples), indexed by UTC time."""
    conn = connect(db_path)
    try:
        rooms = pd.read_sql_query(
            "SELECT r.ts_utc, m.name AS room, r.temp_c FROM room_reading r"
            " JOIN room m USING (room_id) WHERE r.temp_c IS NOT NULL", conn)
        boiler = pd.read_sql_query("SELECT ts_utc, boiler_relay FROM sample", conn)
    finally:
        conn.close()
    for df in (rooms, boiler):
        df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True).dt.tz_convert(None)
    return rooms.set_index("ts_utc").sort_index(), boiler.set_index("ts_utc").sort_index()


def _off_stretch(relay, min_hours):
    """Longest unbroken heating-off run (no collection gaps), or None."""
    off = relay != "On"
    gap = relay.index.to_series().diff() > pd.Timedelta(minutes=15)
    run = (off.ne(off.shift()) | gap).cumsum()
    best = None
    for _, part in relay[off].groupby(run[off]):
        length = part.index[-1] - part.index[0]
        if length >= pd.Timedelta(hours=min_hours) and (best is None or length > best[1] - best[0]):
            best = (part.index[0], part.index[-1])
    return best


def _heated_hours(relay):
    """Hours the boiler was firing, from 5-minute samples."""
    return float((relay == "On").sum()) / 12


def night_cooling(rooms, boiler, hourly, min_hours=4, min_delta_c=5.0, min_evening_heating=1.0):
    """One row per room per usable night (23:00 to 07:00 UTC):
    k = temperature drop per hour / mean inside-outside difference.
    Nights with under `min_evening_heating` hours of boiler firing between
    17:00 and 23:00 UTC beforehand are left out (0 keeps them all)."""
    outside = hourly["temp_c"].resample("5min").interpolate(limit=11)
    rows = []
    night_of = (boiler.index - pd.Timedelta(hours=12)).floor("D")
    for night, samples in boiler.groupby(night_of):
        at = samples.index - night
        evening = samples[(at >= pd.Timedelta(hours=17)) & (at < pd.Timedelta(hours=23))]
        if _heated_hours(evening["boiler_relay"]) < min_evening_heating:
            continue
        window = samples.loc[night + pd.Timedelta(hours=23): night + pd.Timedelta(hours=31)]
        stretch = _off_stretch(window["boiler_relay"], min_hours) if len(window) else None
        if not stretch:
            continue
        t0, t1 = stretch
        hours = (t1 - t0).total_seconds() / 3600
        out = outside.loc[t0:t1].mean()
        for room, part in rooms.loc[t0:t1].groupby("room"):
            temps = part["temp_c"]
            if len(temps) < 0.9 * (hours * 12):
                continue
            delta = temps.mean() - out
            if not delta >= min_delta_c:
                continue
            drop = temps.iloc[:3].mean() - temps.iloc[-3:].mean()
            rows.append({"night": night, "room": room, "k": drop / hours / delta})
    return pd.DataFrame(rows, columns=["night", "room", "k"])


def cooling_change(nights, changed, controls=None, skip=(), min_nights=5):
    """Median cooling rate per room before and after its change.

    changed   {room: first night with the change}
    controls  rooms left alone (default: every other room). Each changed room
              is set against the controls split on that same date, so that
              weather and season differences largely cancel.
    skip      (first, last) night ranges to leave out, per room:
              {room: (first, last)}
    """
    seen = set(nights["room"])
    controls = sorted(seen - set(changed)) if controls is None else list(controls)
    unknown = (set(changed) | set(controls)) - seen
    if unknown:
        raise ValueError("no usable nights for: %s (rooms seen: %s)"
                         % (", ".join(sorted(unknown)), ", ".join(sorted(seen))))

    def change(room, start, window):
        part = nights[nights["room"] == room]
        if window:
            part = part[~part["night"].between(pd.Timestamp(window[0]), pd.Timestamp(window[1]))]
        before = part.loc[part["night"] < pd.Timestamp(start), "k"]
        after = part.loc[part["night"] >= pd.Timestamp(start), "k"]
        if min(len(before), len(after)) < min_nights or before.median() <= 0:
            return None
        return {"before": before.median(), "after": after.median(),
                "nights_before": len(before), "nights_after": len(after),
                "change_pct": 100 * (after.median() / before.median() - 1)}

    skip = dict(skip)
    rows = {}
    for room, start in changed.items():
        row = change(room, start, skip.get(room))
        if not row:
            continue
        others = [change(c, start, skip.get(room)) for c in controls]
        others = [o["change_pct"] for o in others if o]
        row["controls_pct"] = float(np.median(others)) if others else np.nan
        row["against_controls_pct"] = row["change_pct"] - row["controls_pct"]
        rows[room] = row
    return pd.DataFrame.from_dict(rows, orient="index")
