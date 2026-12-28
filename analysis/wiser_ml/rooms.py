"""Room by room: how fast each room loses heat, and what warms it (TECH-98).

The physics, as a formula for how a room's temperature changes in an hour:

    change = loss  * (outside - room)            heat leaking out
           + wind  * (outside - room) * (wind speed - 3 m/s)      draughts
           + sun   * sunshine (kW/m2)
           + radiator * (how far open its valve is, while the boiler fires)
           + bypass * (boiler firing)            only a room with an always-on radiator
           + daytime                             people, cooking, appliances (6:00 to 22:00 UTC)

Fitting all of that at once gives bad answers on real data (2026-12-27: loss
came out up to three times what the rooms measurably lose at night). The gap
to outside barely varies within a day, so the regression can trade loss off
against its constant; and most rooms are measured by a sensor on the radiator
valve, whose own quick cooling looks like the room losing heat. So each number is
learned from the hours that show it most clearly, then held fixed:

    1. loss, wind         winter nights, 3+ hours after the radiator last ran
    2. sun                days when the heating never came on
    3. radiator, daytime  every winter hour, given 1 and 2

Confidence intervals come from a bootstrap over whole days: refit all three
steps on days drawn at random with repeats, many times. Neighbouring hours are
too alike to be drawn separately.

Rows are hours, not 5-minute readings: sensors report to 0.1 C, about as much
as a room changes in 5 minutes, and that rounding biases the loss upwards.
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .data import ELECTRICITY, connect

END = "2027-01-04"            # boiler temperature experiment starts: later data is a different system
WINTER_FROM = "2026-11-01"    # after the last of the blinds went in, so no room changes part way through
RADIATOR_LAG_MIN = 15         # radiators warm up and cool down over about this long
SETTLED_HOURS = 3
CALM_WIND = 3.0
NIGHT_HOURS = (22, 23, 0, 1, 2, 3, 4, 5)       # UTC
TEST_FROM = "2026-12-06"      # weeks from here on are kept back to test the model
BYPASS_ROOMS = ("Conservatory",)   # rooms with a radiator that has no valve, so it's on whenever the boiler fires
MIN_HOURS = 60                # fewer usable hours than this and a number isn't reported
MIN_RADIATOR_HOURS = 15       # full-power hours needed before trusting a radiator figure
TERMS = ("loss", "wind", "sun", "radiator", "bypass", "daytime")

# The repo is public. Ordinary rooms keep their names; every other room (above
# all bedrooms, often named after people) becomes "Bedroom 1", "Bedroom 2"...
# Numbers follow the order the rooms are given in, so pass them in results order
# (leakiest first): alphabetical order would hint at the real names.
ORDINARY_ROOMS = {"lounge", "living room", "kitchen", "dining room", "conservatory", "hall", "landing", "office",
                  "study", "bathroom", "top bathroom", "en suite", "utility"}


def public_names(rooms):
    """{room: a label that names nobody}."""
    out, n = {}, 0
    for room in rooms:
        plain = room.strip().lower()
        if plain in ORDINARY_ROOMS:
            out[room] = plain.capitalize()
        else:
            n += 1
            out[room] = "Bedroom %d" % n
    return out


# ---------------------------------------------------------------- loading

def load(db_path, end=END):
    """5-minute tables from a copy of the database, indexed by UTC time:
    dict of temp and demand (one column per room), boiler (1 = firing),
    weather (hourly) and source ({room: 'trv' or 'roomstat'})."""
    conn = connect(db_path)
    try:
        r = pd.read_sql_query(
            "SELECT r.ts_utc, m.name AS room, r.temp_c, r.demand_pct, r.temp_source FROM room_reading r"
            " JOIN room m USING (room_id) WHERE r.ts_utc < ?", conn, params=(end,))
        s = pd.read_sql_query("SELECT ts_utc, boiler_relay FROM sample WHERE ts_utc < ?", conn, params=(end,))
        w = pd.read_sql_query("SELECT ts_utc, temp_c, wind_speed, shortwave_wm2 FROM weather_hourly"
                              " WHERE ts_utc < ? ORDER BY ts_utc", conn, params=(end,))
        e = pd.read_sql_query("SELECT ts_utc, value FROM energy_halfhourly WHERE classifier = ? AND ts_utc < ?"
                              " ORDER BY ts_utc", conn, params=(ELECTRICITY, end))
    finally:
        conn.close()
    for df in (r, s, w, e):
        df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True).dt.tz_convert(None).dt.floor("5min")
    if r.empty or w.empty:
        raise ValueError("no room readings with weather before %s in %s" % (end, db_path))
    temp = r.pivot_table(index="ts_utc", columns="room", values="temp_c")
    grid = pd.date_range(temp.index[0], temp.index[-1], freq="5min")
    demand = r.pivot_table(index="ts_utc", columns="room", values="demand_pct")
    boiler = (s.drop_duplicates("ts_utc").set_index("ts_utc")["boiler_relay"] == "On").astype(float)
    return {"temp": temp.reindex(grid), "demand": demand.reindex(grid), "boiler": boiler.reindex(grid),
            "weather": w.set_index("ts_utc"),
            "electricity": e.set_index("ts_utc")["value"],
            "source": r.dropna(subset=["temp_source"]).groupby("room")["temp_source"].last().str.lower().to_dict()}


def _lagged(x, minutes):
    return x.ewm(alpha=1 - np.exp(-5.0 / minutes), adjust=False).mean() if minutes else x


def hourly(raw, room):
    """One row per complete hour for one room. Hours with any missing reading
    are left out, never filled in."""
    temp, boiler = raw["temp"][room], raw["boiler"]
    grid = temp.index
    w = raw["weather"]
    now = w[["temp_c", "wind_speed"]].resample("5min").interpolate(limit=11).reindex(grid)
    sun = w["shortwave_wm2"].copy()
    sun.index = sun.index - pd.Timedelta(hours=1)          # stored as the mean of the hour BEFORE its label
    sun = sun.resample("5min").ffill(limit=11).reindex(grid)
    firing = boiler.fillna(0.0)
    heat = firing * raw["demand"][room].fillna(0.0) / 100.0
    others = raw["temp"].drop(columns=[room] + [c for c in raw["temp"] if c.lower() == "conservatory"],
                              errors="ignore")
    smooth = temp.rolling(3, center=True, min_periods=2).mean()

    f = pd.DataFrame({"temp": temp, "outside": now["temp_c"], "wind_ms": now["wind_speed"], "sun": sun / 1000.0,
                      "radiator": _lagged(heat, RADIATOR_LAG_MIN), "bypass": _lagged(firing, RADIATOR_LAG_MIN),
                      "others": others.mean(axis=1)}, index=grid)
    complete = temp.notna() & boiler.notna()
    by_hour = grid.floor("h")
    h = f.groupby(by_hour).mean()
    h["start"] = smooth.reindex(h.index)
    h["change"] = h["start"].shift(-1) - h["start"]
    h["next_hour_there"] = h.index.to_series().diff().shift(-1) == pd.Timedelta(hours=1)
    window = SETTLED_HOURS * 12
    for name, on in (("radiator_recent", heat), ("boiler_recent", firing)):
        recent = (on > 0).astype(float).rolling(window, min_periods=1).max()
        h[name] = recent.groupby(by_hour).max() > 0
    h["firing_hours"] = firing.groupby(by_hour).sum() / 12.0
    h = h[(complete.groupby(by_hour).sum() == 12) & h["next_hour_there"]]
    h = h.drop(columns="next_hour_there").dropna(subset=["change", "outside", "wind_ms", "sun"])
    h["awake"] = (~h.index.hour.isin(NIGHT_HOURS)).astype(float)
    h["gap"] = h["outside"] - h["temp"]
    h["gap_wind"] = h["gap"] * (h["wind_ms"] - CALM_WIND)
    # A "day" runs noon to noon, so that one night isn't split across two.
    h["day"] = (h.index - pd.Timedelta(hours=12)).floor("D")
    return h


# ---------------------------------------------------------------- fitting

@dataclass
class RoomFit:
    room: str
    values: dict                       # the TERMS; NaN = not enough data to say
    intervals: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)       # nights, unheated days, full-power radiator hours

    @property
    def time_constant_h(self):
        """Hours for the room to lose about 63% of its lead over outside."""
        return 1.0 / self.values["loss"] if self.values["loss"] > 0 else np.nan

    def predict_change(self, h):
        v = {k: (0.0 if np.isnan(x) else x) for k, x in self.values.items()}
        return (v["loss"] * h["gap"] + v["wind"] * h["gap_wind"] + v["sun"] * h["sun"]
                + v["radiator"] * h["radiator"] + v["bypass"] * h["bypass"] + v["daytime"] * h["awake"])


def _solve(X, y):
    return np.linalg.lstsq(X, y, rcond=None)[0]


def _parts(h, bypass, winter_from):
    """The hours each step learns from."""
    winter = h[h.index >= pd.Timestamp(winter_from)] if winter_from else h
    recent = winter["boiler_recent"] if bypass else winter["radiator_recent"]
    nights = winter[winter.index.hour.isin(NIGHT_HOURS) & ~recent & (winter["sun"] < 0.001)]
    daily = h["firing_hours"].groupby(h["day"]).sum()
    cold_boiler = daily.index[(daily == 0) & (daily.shift(1, fill_value=0) == 0)]
    unheated = h[h["day"].isin(cold_boiler)]
    if winter_from:
        unheated = unheated[unheated.index < pd.Timestamp(winter_from)]
    return nights, unheated, winter


def _fit_parts(nights, unheated, winter, bypass, with_others=False):
    v = dict.fromkeys(TERMS, np.nan)
    if len(nights) < MIN_HOURS:
        return v
    cols = ["gap", "gap_wind"]
    if with_others:
        nights = nights.dropna(subset=["others"])
        if len(nights) < MIN_HOURS:
            return v
    X = nights[cols].to_numpy(float)
    if with_others:
        X = np.column_stack([X, nights["others"] - nights["temp"]])
    beta = _solve(X, nights["change"].to_numpy())
    v["loss"], v["wind"] = beta[0], beta[1]

    def left_over(h):
        return (h["change"] - v["loss"] * h["gap"] - v["wind"] * h["gap_wind"]).to_numpy()

    if len(unheated) >= MIN_HOURS:
        v["sun"] = _solve(unheated[["sun", "awake"]].to_numpy(), left_over(unheated))[0]
    if winter["radiator"].sum() > 0:
        sun = 0.0 if np.isnan(v["sun"]) else v["sun"]
        cols = ["radiator"] + (["bypass"] if bypass else []) + ["awake"]
        beta = _solve(winter[cols].to_numpy(), left_over(winter) - sun * winter["sun"].to_numpy())
        v["radiator"], v["daytime"] = beta[0], beta[-1]
        if bypass:
            v["bypass"] = beta[1]
    return v


def _drawer(part, rng):
    """A function giving the same number of days, drawn with repeats."""
    rows = list(part.groupby("day").indices.values())
    if not rows:
        return lambda: part
    return lambda: part.take(np.concatenate([rows[i] for i in rng.integers(0, len(rows), len(rows))]))


def fit_room(h, room="", bypass=False, winter_from=WINTER_FROM, boot=300, seed=1, with_others=False):
    parts = _parts(h, bypass, winter_from)
    values = _fit_parts(*parts, bypass, with_others)
    nights, unheated, winter = parts
    info = {"nights": int(nights["day"].nunique()), "night_hours": len(nights),
            "unheated_days": int(unheated["day"].nunique()),
            "radiator_hours": float(winter["radiator"].sum()), "winter_days": int(winter["day"].nunique())}
    if boot:
        rng = np.random.default_rng(seed)
        keep = ["gap", "gap_wind", "change", "sun", "radiator", "bypass", "awake", "others", "temp", "day"]
        slim = [p[keep] for p in parts]
        draw = [_drawer(p, rng) for p in slim]
        draws = pd.DataFrame([_fit_parts(*[d() for d in draw], bypass, with_others) for _ in range(boot)])
        low, high = draws.quantile(0.025), draws.quantile(0.975)
        intervals = {k: (float(low[k]), float(high[k])) for k in TERMS}
    else:
        intervals = {}
    return RoomFit(room, values, intervals, info)


def all_at_once_loss(h, bypass=False, winter_from=WINTER_FROM):
    """Heat loss from the textbook version, everything in one regression with a
    constant: kept to show why it isn't used."""
    winter = h[h.index >= pd.Timestamp(winter_from)] if winter_from else h
    cols = ["gap", "gap_wind", "sun", "radiator"] + (["bypass"] if bypass else [])
    X = np.column_stack([winter[cols], np.ones(len(winter))])
    return float(_solve(X, winter["change"].to_numpy())[0])


# ---------------------------------------------------------------- testing

def day_ahead(fit, h, test_from):
    """Each day from `test_from`: start from the real midnight temperature and
    let the model run 24 hours on its own, given the weather and the heating.
    Two simple guesses to beat: the room stays at its midnight temperature,
    and the room does what it did at the same hour yesterday."""
    rows, test = [], h[h.index >= pd.Timestamp(test_from)]
    for _, d in test.groupby(test.index.floor("D")):
        if len(d) < 24:
            continue
        yesterday = h["start"].reindex(d.index + pd.Timedelta(hours=1) - pd.Timedelta(days=1)).to_numpy()
        t = t0 = d["start"].iloc[0]
        actual = (d["start"] + d["change"]).to_numpy()
        warming = fit.predict_change(d.assign(gap=0.0, gap_wind=0.0)).to_numpy()      # all but the heat loss
        leak = (fit.values["loss"] + fit.values["wind"] * (d["wind_ms"] - CALM_WIND)).to_numpy()
        outside = d["outside"].to_numpy()
        for i, when in enumerate(d.index):
            t = t + warming[i] + leak[i] * (outside[i] - t)
            rows.append((when, actual[i], t, t0, yesterday[i]))
    return pd.DataFrame(rows, columns=["hour", "actual", "model", "no_change", "yesterday"]).set_index("hour")


def held_out_nights(h, split, bypass=False, winter_from=WINTER_FROM):
    """The test that matters for `loss`: learn it from nights before `split`,
    then predict how far the room cools on each later night. The simple guess
    to beat: it cools at its average rate, whatever the weather."""
    train = _parts(h[h.index < pd.Timestamp(split)], bypass, winter_from)[0]
    test = _parts(h[h.index >= pd.Timestamp(split)], bypass, None)[0]
    if len(train) < MIN_HOURS or test.empty:
        return None
    cols = ["gap", "gap_wind"]
    model = test[cols].to_numpy() @ _solve(train[cols].to_numpy(), train["change"].to_numpy())
    nights = pd.DataFrame({"actual": test["change"], "model": model, "average": train["change"].mean(),
                           "day": test["day"]}).groupby("day").sum()
    miss = nights[["model", "average"]].sub(nights["actual"], axis=0).abs().mean()
    return {"nights": len(nights), "drop": float(-nights["actual"].mean()),
            "model": float(miss["model"]), "average": float(miss["average"])}


def score(forecast):
    """Typical miss (MAE, C) of the model and of the two simple guesses."""
    f = forecast.dropna()
    return {k: float((f[k] - f["actual"]).abs().mean()) for k in ("model", "no_change", "yesterday")}


def heavy_electricity(raw, over_kw=1.0):
    """Hours using well over the usual electricity for that time of day: a
    plug-in heater may have been on. Hours with no meter data aren't flagged."""
    kw = raw["electricity"].resample("h").mean() * 2
    return kw.index[(kw - kw.groupby(kw.index.hour).transform("median")) > over_kw]


def bypass_share(fit, h, winter_from=WINTER_FROM):
    """Share of the room's radiator heat that arrived while its own valve was shut."""
    w = h[h.index >= pd.Timestamp(winter_from)] if winter_from else h
    always_on, own = fit.values["bypass"] * w["bypass"], fit.values["radiator"] * w["radiator"]
    return float(always_on[w["radiator"] < 0.01].sum() / (always_on + own).sum())


def warm_up(raw, room, winter_from=WINTER_FROM, min_demand=50, hours=1.0):
    """Measured, no model: how much the room's reading rises in the first hour
    of heating after 3+ hours without. Returns the rises, one per warm-up."""
    heat = (raw["boiler"].fillna(0) > 0) & (raw["demand"][room].fillna(0) >= min_demand)
    any_heat = (raw["boiler"].fillna(0) * raw["demand"][room].fillna(0) > 0)
    quiet = ~(any_heat.shift(1, fill_value=False).astype(float).rolling(SETTLED_HOURS * 12).max() > 0)
    starts = heat.index[heat & quiet]
    n = int(hours * 12)
    t = raw["temp"][room]
    rises = {}
    for s in starts[starts >= pd.Timestamp(winter_from or heat.index[0])]:
        span = heat.loc[s:s + pd.Timedelta(minutes=5 * (n - 1))]
        end = s + pd.Timedelta(minutes=5 * n)
        if len(span) == n and span.mean() >= 0.75 and end in t.index:
            rises[s] = t[end] - t[s]
    return pd.Series(rises, dtype=float).dropna()


def analyse(raw, bypass_rooms=BYPASS_ROOMS, winter_from=WINTER_FROM, test_from=TEST_FROM, boot=300):
    """Everything for every room: {room: dict}, leakiest room first."""
    out = {}
    for room in raw["temp"]:
        bypass = room in bypass_rooms
        h = hourly(raw, room)
        fit = fit_room(h, room, bypass, winter_from, boot)
        early = fit_room(h[h.index < pd.Timestamp(test_from)], room, bypass, winter_from, boot=0)
        rises = warm_up(raw, room, winter_from)
        out[room] = {
            "fit": fit, "hours": h, "source": raw["source"].get(room, "unknown"),
            "loss_others": fit_room(h, room, bypass, winter_from, boot=0, with_others=True).values["loss"],
            "sun_check": sun_check(h, bypass, winter_from),
            "nights_test": held_out_nights(h, test_from, bypass, winter_from),
            "day_test": score(day_ahead(early, h, test_from)),
            "warm_ups": len(rises), "first_hour_c": float(rises.median()) if len(rises) else np.nan}
    return dict(sorted(out.items(), key=lambda kv: -np.nan_to_num(kv[1]["fit"].values["loss"], nan=-1)))


def sun_check(h, bypass=False, winter_from=WINTER_FROM):
    """The sun effect again, but letting unheated days choose their own heat
    loss. If the two versions disagree, the sun figure isn't dependable."""
    unheated = _parts(h, bypass, winter_from)[1]
    if len(unheated) < MIN_HOURS:
        return np.nan
    X = np.column_stack([unheated[["sun", "gap", "gap_wind"]], np.ones(len(unheated))])
    return float(_solve(X, unheated["change"].to_numpy())[0])


def clear(room, term):
    """Is this number well enough supported to act on?"""
    fit = room["fit"]
    value, (low, high) = fit.values[term], fit.intervals.get(term, (np.nan, np.nan))
    if np.isnan(value) or not low > 0:
        return False
    if term == "sun":
        return bool(0.5 <= room["sun_check"] / value <= 2)
    if term in ("radiator", "bypass"):
        return fit.data["radiator_hours"] >= MIN_RADIATOR_HOURS
    return True


def heating_needed(fit, inside=19.0, outside=0.0):
    """Share of full radiator power needed to hold `inside` in still-ish air,
    ignoring sun and people. Too low for rooms whose sensor is on the radiator
    valve, because their radiator figure is too high."""
    v = fit.values
    full = v["radiator"] + (0.0 if np.isnan(v["bypass"]) else v["bypass"])
    return v["loss"] * (inside - outside) / full


# ---------------------------------------------------------------- made-up house

DEMO_TRUTH = {   # loss, wind, sun, radiator, bypass, daytime
    "Lounge": (0.025, 0.0015, 0.05, 3.5, 0.0, 0.08),
    "Office": (0.012, 0.0005, 0.15, 3.0, 0.0, 0.05),
    "Bathroom": (0.033, 0.0020, 0.25, 4.0, 0.0, 0.05),
    "Conservatory": (0.080, 0.0040, 3.50, 0.8, 1.2, 0.00),
}


def demo_raw(seed=5, start="2026-08-10", end="2026-12-20"):
    """A made-up house that follows the formula above exactly, with sensors
    that round to 0.1 C, so the fitting can be checked against known answers."""
    rng = np.random.default_rng(seed)
    hours = pd.date_range(start, end, freq="h")
    age = np.arange(len(hours)) / len(hours)
    spell = pd.Series(rng.normal(0, 1, len(hours))).ewm(halflife=36).mean().to_numpy() * 14
    outside = 18 - 14 * age + spell + 3 * np.sin((hours.hour - 9) / 24 * 2 * np.pi)
    wind = np.clip(3.2 + pd.Series(rng.normal(0, 1, len(hours))).ewm(halflife=10).mean().to_numpy() * 9, 0.2, None)
    cloud = np.repeat(rng.uniform(0.2, 1.0, len(hours) // 24 + 1), 24)[:len(hours)]
    sun = np.clip(np.sin((hours.hour - 6.5) / 12 * np.pi), 0, None) * (650 - 520 * age) * cloud
    weather = pd.DataFrame({"temp_c": outside, "wind_speed": wind, "shortwave_wm2": sun}, index=hours)

    grid = pd.date_range(start, end, freq="5min")
    now = weather[["temp_c", "wind_speed"]].resample("5min").interpolate().reindex(grid).to_numpy()
    s = weather["shortwave_wm2"].copy()
    s.index = s.index - pd.Timedelta(hours=1)
    light = s.resample("5min").ffill().reindex(grid).fillna(0).to_numpy() / 1000.0
    rooms = list(DEMO_TRUTH)
    truth = np.array([DEMO_TRUTH[r] for r in rooms])
    t = np.full(len(rooms), 20.0)
    temps, demands, firing = np.zeros((len(grid), len(rooms))), np.zeros((len(grid), len(rooms))), np.zeros(len(grid))
    warm = np.zeros(len(rooms))
    bypass_warm, mix = 0.0, 1 - np.exp(-5.0 / RADIATOR_LAG_MIN)
    season = grid >= pd.Timestamp("2026-10-12")
    target_hours = np.isin(grid.hour, (6, 7, 17, 18, 19, 20))
    drift = np.zeros(len(rooms))
    for i in range(len(grid)):
        target = 19.5 if target_hours[i] else 15.0
        demand = np.clip((target - t) * 60, 0, 100) if season[i] else np.zeros(len(rooms))
        on = float(demand.max() > 5)
        temps[i], demands[i], firing[i] = t, demand, on
        warm += mix * (on * demand / 100 - warm)
        bypass_warm += mix * (on - bypass_warm)
        gap = now[i, 0] - t
        drift = 0.97 * drift + rng.normal(0, 0.03, len(rooms))        # doors, people, cooking
        t = t + (truth[:, 0] * gap + truth[:, 1] * gap * (now[i, 1] - CALM_WIND) + truth[:, 2] * light[i]
                 + truth[:, 3] * warm + truth[:, 4] * bypass_warm
                 + truth[:, 5] * (6 <= grid[i].hour < 22) + drift) / 12.0
    return {"temp": pd.DataFrame(temps, index=grid, columns=rooms).round(1),
            "demand": pd.DataFrame(demands, index=grid, columns=rooms).round(0),
            "boiler": pd.Series(firing, index=grid), "weather": weather,
            "electricity": pd.Series(0.2, index=pd.date_range(start, end, freq="30min")),
            "source": {r: "roomstat" if r == "Conservatory" else "trv" for r in rooms}}
