"""Regenerate the public-safe results pages in results/.

    python make_results.py data/wiser.db          # real data (copy of the server DB);
                                                   # data/away_days.txt is used if present
    python make_results.py                         # made-up house, for trying it out

Only summary figures and undated charts are written (see wiser_ml/report.py and
rooms_report.py), and bedrooms are numbered; the key is printed, not saved. Takes about a minute.
Commit results/ after checking it.
"""
import os
import sys
from datetime import date

from wiser_ml import data, report, rooms, rooms_report

if __name__ == "__main__":
    if len(sys.argv) > 1:
        away = "data/away_days.txt"
        daily, hourly = data.load_daily(sys.argv[1], away if os.path.exists(away) else None)
        raw = rooms.load(sys.argv[1])
        source = "the collector's database"
    else:
        daily, hourly = data.demo_daily()
        raw = rooms.demo_raw()
        source = "MADE-UP DEMO DATA"
    month = date.today().strftime("%B %Y")
    print("wrote", report.write_results_page(daily, hourly, "results", month, source))
    page, result = rooms_report.write_results_page(raw, "results", month, source)
    print("wrote", page)
    print("Key to the bedrooms (keep private):",
          ", ".join("%s = %s" % (v, k) for k, v in rooms.public_names(result).items()
                    if v.startswith("Bedroom")))
