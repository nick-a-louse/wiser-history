"""Write the room-by-room results page (Markdown + charts) for GitHub.

The repo is public: bedrooms are numbered, not named (rooms.public_names), and no daily readings or routines are published.
"""
import pathlib

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from . import plots, rooms as rm


def _num(room, term, digits):
    """'value (low to high)', or 'unclear' when it can't be relied on."""
    fit = room["fit"]
    value = fit.values[term]
    if np.isnan(value):
        return "–"
    if not rm.clear(room, term):
        return "unclear"
    low, high = fit.intervals[term]
    return "%.*f (%.*f to %.*f)" % (digits, value, digits, low, digits, high)


def tables(result):
    """(what each room does, the data behind it, how well it predicts), one row per room."""
    names = rm.public_names(result)
    main, data, tests = {}, {}, {}
    for room, r in result.items():
        fit, label = r["fit"], names[room]
        hot = rm.clear(r, "radiator")
        main[label] = {
            "Hours to lose 63% of its lead over outside": "%.0f" % fit.time_constant_h,
            "Heat loss a (per hour, ×1000)": "%.0f (%.0f to %.0f)" % tuple(
                1000 * x for x in (fit.values["loss"],) + fit.intervals["loss"]),
            "a, if heat from other rooms is counted separately": "%.0f" % (1000 * r["loss_others"]),
            "Wind d (per m/s, ×1000)": _wind(r),
            "Sun c (°C/h per kW/m²)": _num(r, "sun", 2),
            "Radiator b (°C/h at full power)": _num(r, "radiator", 1),
        }
        data[label] = {
            "Sensor": "room thermostat" if r["source"] == "roomstat" else "radiator valve",
            "Winter nights": fit.data["nights"], "Unheated days": fit.data["unheated_days"],
            "Radiator hours (full-power equivalent)": "%.0f" % fit.data["radiator_hours"],
            "Measured rise in first hour of heating (°C)":
                "%.1f (%d times)" % (r["first_hour_c"], r["warm_ups"]) if r["warm_ups"] >= 10 else "too few",
            "Power needed to hold 19 °C at 0 °C outside":
                "%.0f%%" % (100 * rm.heating_needed(fit)) if hot else "–",
        }
        n, d = r["nights_test"], r["day_test"]
        tests[label] = {
            "Night: average guess": "%.2f" % n["average"] if n else "–",
            "Night: model": "%.2f" % n["model"] if n else "–",
            "24 h: same as yesterday": "%.2f" % d["yesterday"], "24 h: model": "%.2f" % d["model"]}
    return [pd.DataFrame.from_dict(t, orient="index") for t in (main, data, tests)]


def _wind(r):
    if not rm.clear(r, "wind"):
        return "unclear"
    return "%.1f (%.1f to %.1f)" % tuple(1000 * x for x in (r["fit"].values["wind"],) + r["fit"].intervals["wind"])


def _markdown(table):
    head = "| Room | " + " | ".join(table.columns) + " |"
    rule = "|---|" + "---:|" * len(table.columns)
    return [head, rule] + ["| %s | %s |" % (i, " | ".join(str(x) for x in row))
                           for i, row in zip(table.index, table.to_numpy())]


def loss_chart(result):
    plots.style()
    names = rm.public_names(result)
    rows = [(names[k], r["fit"]) for k, r in result.items() if r["fit"].intervals][::-1]
    fig, ax = plt.subplots(figsize=(9, 4.4))
    for i, (_, fit) in enumerate(rows):
        low, high = (1000 * x for x in fit.intervals["loss"])
        ax.plot([low, high], [i, i], color=plots.BLUE, linewidth=2)
        ax.scatter(1000 * fit.values["loss"], i, s=46, color=plots.BLUE, zorder=3)
        ax.annotate("%.0f h" % fit.time_constant_h, (high, i), textcoords="offset points",
                    xytext=(8, -4), color=plots.INK)
    ax.set_yticks(range(len(rows)), [n for n, _ in rows])
    ax.set_xlim(left=0)
    ax.grid(axis="y", visible=False)
    ax.set(title="How quickly each room loses heat overnight",
           xlabel="Heat loss (thousandths of the inside-outside gap lost per hour); label = hours to lose 63%")
    return fig


def night_chart(result):
    plots.style()
    names = rm.public_names(result)
    rows = [(names[k], r["nights_test"]) for k, r in result.items() if r["nights_test"]][::-1]
    fig, ax = plt.subplots(figsize=(9, 4.4))
    for i, (_, n) in enumerate(rows):
        ax.plot([n["average"], n["model"]], [i, i], color=plots.GRID, linewidth=2, zorder=1)
    ax.scatter([n["average"] for _, n in rows], range(len(rows)), s=46, color=plots.ORANGE, label="Average guess", zorder=3)
    ax.scatter([n["model"] for _, n in rows], range(len(rows)), s=46, color=plots.BLUE, label="Model", zorder=3)
    ax.set_yticks(range(len(rows)), [n for n, _ in rows])
    ax.set_xlim(left=0)
    ax.grid(axis="y", visible=False)
    ax.legend(loc="lower right")
    ax.set(title="Predicting how far each room cools on nights the model hadn't seen",
           xlabel="Typical miss (°C per night, lower is better)")
    return fig


def write_results_page(raw, out_dir, generated_label, source_label, boot=300):
    out_dir = pathlib.Path(out_dir)
    img = out_dir / "img" / "02_rooms"
    img.mkdir(parents=True, exist_ok=True)
    result = rm.analyse(raw, boot=boot)
    main, data, tests = tables(result)
    for fig, name in ((loss_chart(result), "loss"), (night_chart(result), "nights")):
        fig.savefig(img / (name + ".png"), bbox_inches="tight")
        plt.close(fig)

    names = rm.public_names(result)
    fits = {names[k]: r["fit"] for k, r in result.items()}
    better = [names[k] for k, r in result.items() if r["nights_test"] and r["nights_test"]["model"] < r["nights_test"]["average"]]
    tested = [r for r in result.values() if r["nights_test"]]
    day_wins = [names[k] for k, r in result.items() if r["day_test"]["model"] < r["day_test"]["yesterday"]]
    first, last = raw["temp"].index[0], raw["temp"].index[-1]
    rows = [
        "# Results: room by room",
        "",
        "*Generated %s from %s by `analysis/make_results.py` (TECH-98). Bedrooms are numbered, "
        "leakiest first. Terms are explained in the [glossary](../GLOSSARY.md); the method is in "
        "[`02_room_model.ipynb`](../02_room_model.ipynb).*" % (generated_label, source_label),
        "",
        "**Question:** how fast does each room lose heat, and how much do its radiator, the sun and the wind change that?",
        "",
        "## How quickly each room loses heat",
        "",
        "![Heat loss by room](img/02_rooms/loss.png)",
        "",
        "Dots are the estimates, lines the 95% confidence intervals. Further right is leakier.",
        "",
    ] + _markdown(main) + [
        "",
        "- **a**: the share of the inside-outside gap a room loses each hour, in thousandths, with its radiator off.",
        "- **d**: how much each extra m/s of wind adds to *a* (measured from 3 m/s).",
        "- **c**: warming per kW/m² of sunshine, which is roughly the strongest summer sun; the brightest hour this "
        "December was about %.2f." % (raw["weather"]["shortwave_wm2"][raw["weather"].index.month == 12].max() / 1000),
        "- **b**: warming with the radiator fully open and the boiler firing.",
        "- **unclear** means the figure can't be told apart from zero, two ways of estimating it disagree, "
        "or there's too little data.",
        "",
    ]
    for label, fit in fits.items():
        if not np.isnan(fit.values["bypass"]):
            room = next(k for k in result if names[k] == label)
            share = rm.bypass_share(fit, result[room]["hours"])
            rows += [
                "**%s:** its second radiator has no valve, so it warms the room at about **%.1f °C/h** (%.1f to %.1f) "
                "whenever the boiler fires for any room. About **%.0f%%** of the room's radiator heat arrived while "
                "its own valve was shut." % ((label, fit.values["bypass"]) + fit.intervals["bypass"] + (100 * share,)),
                ""]
    rows += [
        "## The data behind each number",
        "",
        "Readings from %s to %s, in hourly steps. Heat loss and wind use winter nights (from %s) at least %d hours "
        "after the radiator last ran. Sun uses days when the heating never came on. The radiator figure uses every "
        "winter hour." % (first.strftime("%d %b %Y"), last.strftime("%d %b %Y"),
                          pd.Timestamp(rm.WINTER_FROM).strftime("%d %b %Y"), rm.SETTLED_HOURS),
        "",
    ] + _markdown(data) + [
        "",
        "**Sensor matters.** A sensor on a radiator valve sits beside the radiator, so it warms and cools faster than "
        "the room. Those rooms' warm-up figures (*b* and the first-hour rise) are too optimistic, their "
        "'power needed' is too low, and neither should be compared with rooms that have a room thermostat.",
        "",
        "## Does it predict anything?",
        "",
        "The model was fitted on data before %s and tested on the weeks after." % pd.Timestamp(rm.TEST_FROM).strftime("%d %b %Y"),
        "",
        "![Overnight prediction test](img/02_rooms/nights.png)",
        "",
        "Typical miss in °C:",
        "",
    ] + _markdown(tests) + [
        "",
        "- **Overnight cooling (tests heat loss):** the model beat the simple guess, that a room cools at its average "
        "rate whatever the weather, in **%d of %d rooms**." % (len(better), len(tested)),
        "- **A full day ahead (tests everything together):** the model beat \"same as yesterday\" in **%d of %d rooms**%s. "
        "Thermostats hold rooms to a routine, so yesterday is a hard guess to beat. **Don't use this model to "
        "forecast room temperatures.**" % (len(day_wins), len(result),
                                          " (%s)" % ", ".join(day_wins) if day_wins else ""),
        "",
        "## Caveats",
        "",
        "- **Heat loss is net of the neighbours.** A room surrounded by warm rooms cools slowly, so a long time isn't "
        "proof of good insulation. The second heat-loss column shows how much that matters.",
        "- **Bedrooms include their new blinds**, fitted in October. Winter nights here are all after fitting, so "
        "nothing is mixed, but these aren't before-blinds figures.",
        "- **Sun was measured in late summer and early autumn.** The winter sun is lower and weaker.",
        "- **Night figures assume no other heat**, so body heat in an occupied bedroom makes it look slightly better "
        "at holding heat.",
        "- The confidence intervals cover chance variation between days, not these systematic effects.",
        "",
    ]
    page = out_dir / "02_rooms.md"
    page.write_text("\n".join(rows), encoding="utf-8")
    return page, result
