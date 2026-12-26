"""Compare the house before and after a change. Prints to the terminal only.

    python run_experiment.py data/wiser.db \\
        --room "Bedroom A=2026-10-20" --room "Bedroom B=2026-10-28" \\
        --control Office --control Lounge --end 2026-11-20

--room is a changed room and its first night with the change. --control rooms
were left alone (default: all the others). --skip "Bedroom A=2026-10-19:2026-10-21"
leaves out nights when the fitting time is uncertain. --end is the last day
before anything else changed (default: all the data). --evening-heating is how
many hours the boiler must have fired the evening before for a night to count
(default 1; 0 keeps every night). Whole-house gas is judged
from the date the last room was done, against a model trained before the first.
data/away_days.txt is used if present.
"""
import argparse
import os

from wiser_ml import data, experiment

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db")
    ap.add_argument("--room", action="append", required=True, metavar="NAME=DATE")
    ap.add_argument("--control", action="append", metavar="NAME")
    ap.add_argument("--skip", action="append", default=[], metavar="NAME=FIRST:LAST")
    ap.add_argument("--end")
    ap.add_argument("--evening-heating", type=float, default=1.0, metavar="HOURS")
    a = ap.parse_args()
    changed = dict(r.rsplit("=", 1) for r in a.room)
    skip = {k: v.split(":") for k, v in (r.rsplit("=", 1) for r in a.skip)}

    away = "data/away_days.txt"
    daily, hourly = data.load_daily(a.db, away if os.path.exists(away) else None)

    print("Whole-house gas")
    try:
        g = experiment.gas_effect(daily, hourly, max(changed.values()),
                                  a.end or daily.index.max(), train_before=min(changed.values()))
        print("  %(days)d days: used %(actual_kwh).0f kWh, expected %(expected_kwh).0f kWh" % g)
        print("  difference %(diff_kwh_per_day)+.1f kWh/day; plausible effect "
              "%(effect_low)+.1f to %(effect_high)+.1f" % g)
        print("  outside the model's usual error" if g["detected"]
              else "  within the model's usual error: no effect can be claimed")
    except ValueError as e:
        print("  cannot judge:", e)

    print("\nOvernight cooling (negative change = holds heat better)")
    try:
        rooms, boiler = experiment.load_rooms(a.db)
        if a.end:
            rooms, boiler = rooms.loc[:a.end + " 23:59"], boiler.loc[:a.end + " 23:59"]
        nights = experiment.night_cooling(rooms, boiler, hourly,
                                          min_evening_heating=a.evening_heating)
        table = experiment.cooling_change(nights, changed, a.control, skip)
        print(table.round(4).to_string() if len(table) else "  too few usable nights")
        for room in changed:
            if len(table) and room not in table.index:
                print("  %s: too few usable nights before or after to judge" % room)
    except ValueError as e:
        print("  cannot judge:", e)
