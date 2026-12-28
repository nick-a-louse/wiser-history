# Results: room by room

*Generated December 2026 from the collector's database by `analysis/make_results.py` (TECH-98). Bedrooms are numbered, leakiest first. Terms are explained in the [glossary](../GLOSSARY.md); the method is in [`02_room_model.ipynb`](../02_room_model.ipynb).*

**Question:** how fast does each room lose heat, and how much do its radiator, the sun and the wind change that?

## How quickly each room loses heat

![Heat loss by room](img/02_rooms/loss.png)

Dots are the estimates, lines the 95% confidence intervals. Further right is leakier.

| Room | Hours to lose 63% of its lead over outside | Heat loss a (per hour, ×1000) | a, if heat from other rooms is counted separately | Wind d (per m/s, ×1000) | Sun c (°C/h per kW/m²) | Radiator b (°C/h at full power) |
|---|---:|---:|---:|---:|---:|---:|
| Conservatory | 13 | 76 (73 to 80) | 110 | 4.1 (1.8 to 6.9) | 3.88 (3.46 to 4.37) | 0.6 (0.4 to 0.8) |
| Bathroom | 31 | 32 (31 to 34) | 36 | 2.1 (1.1 to 2.9) | unclear | 2.8 (2.6 to 3.1) |
| Lounge | 40 | 25 (23 to 27) | 24 | unclear | unclear | 3.5 (3.3 to 3.9) |
| Bedroom 1 | 53 | 19 (18 to 20) | 18 | 1.3 (0.4 to 2.3) | 0.32 (0.28 to 0.36) | 3.7 (2.5 to 5.2) |
| Top bathroom | 62 | 16 (15 to 18) | 17 | 1.6 (0.8 to 2.5) | 0.16 (0.13 to 0.20) | 2.1 (1.9 to 2.4) |
| Kitchen | 67 | 15 (14 to 16) | 13 | 0.7 (0.1 to 1.2) | 0.14 (0.08 to 0.22) | unclear |
| Hall | 70 | 14 (13 to 16) | 10 | unclear | unclear | 4.5 (4.1 to 5.0) |
| Bedroom 2 | 79 | 13 (12 to 14) | 12 | unclear | unclear | 4.4 (3.3 to 5.6) |
| Office | 91 | 11 (10 to 12) | 10 | unclear | 0.09 (0.05 to 0.13) | unclear |
| Bedroom 3 | 128 | 8 (7 to 9) | 5 | unclear | 0.50 (0.42 to 0.57) | 1.6 (1.5 to 1.8) |

- **a**: the share of the inside-outside gap a room loses each hour, in thousandths, with its radiator off.
- **d**: how much each extra m/s of wind adds to *a* (measured from 3 m/s).
- **c**: warming per kW/m² of sunshine, which is roughly the strongest summer sun; the brightest hour this December was about 0.24.
- **b**: warming with the radiator fully open and the boiler firing.
- **unclear** means the figure can't be told apart from zero, two ways of estimating it disagree, or there's too little data.

**Conservatory:** its second radiator has no valve, so it warms the room at about **1.2 °C/h** (1.0 to 1.4) whenever the boiler fires for any room. About **10%** of the room's radiator heat arrived while its own valve was shut.

## The data behind each number

Readings from 04 Aug 2026 to 26 Dec 2026, in hourly steps. Heat loss and wind use winter nights (from 01 Nov 2026) at least 3 hours after the radiator last ran. Sun uses days when the heating never came on. The radiator figure uses every winter hour.

| Room | Sensor | Winter nights | Unheated days | Radiator hours (full-power equivalent) | Measured rise in first hour of heating (°C) | Power needed to hold 19 °C at 0 °C outside |
|---|---:|---:|---:|---:|---:|---:|
| Conservatory | room thermostat | 56 | 50 | 267 | 1.5 (57 times) | 81% |
| Bathroom | radiator valve | 56 | 50 | 95 | 1.9 (64 times) | 22% |
| Lounge | radiator valve | 56 | 50 | 70 | 2.4 (40 times) | 13% |
| Bedroom 1 | radiator valve | 53 | 50 | 42 | 1.8 (10 times) | 10% |
| Top bathroom | radiator valve | 56 | 50 | 59 | 1.0 (31 times) | 15% |
| Kitchen | radiator valve | 56 | 50 | 12 | too few | – |
| Hall | radiator valve | 56 | 50 | 45 | 2.0 (16 times) | 6% |
| Bedroom 2 | radiator valve | 56 | 50 | 39 | too few | 5% |
| Office | radiator valve | 56 | 50 | 1 | too few | – |
| Bedroom 3 | room thermostat | 56 | 50 | 63 | 0.8 (39 times) | 9% |

**Sensor matters.** A sensor on a radiator valve sits beside the radiator, so it warms and cools faster than the room. Those rooms' warm-up figures (*b* and the first-hour rise) are too optimistic, their 'power needed' is too low, and neither should be compared with rooms that have a room thermostat.

## Does it predict anything?

The model was fitted on data before 06 Dec 2026 and tested on the weeks after.

![Overnight prediction test](img/02_rooms/nights.png)

Typical miss in °C:

| Room | Night: average guess | Night: model | 24 h: same as yesterday | 24 h: model |
|---|---:|---:|---:|---:|
| Conservatory | 0.68 | 0.58 | 1.50 | 1.09 |
| Bathroom | 0.38 | 0.22 | 0.52 | 0.60 |
| Lounge | 0.70 | 0.55 | 0.65 | 1.09 |
| Bedroom 1 | 0.52 | 0.44 | 0.55 | 0.66 |
| Top bathroom | 0.36 | 0.27 | 0.40 | 0.47 |
| Kitchen | 0.33 | 0.25 | 0.44 | 1.19 |
| Hall | 0.37 | 0.45 | 0.45 | 0.78 |
| Bedroom 2 | 0.34 | 0.23 | 0.64 | 0.77 |
| Office | 0.38 | 0.24 | 0.32 | 0.33 |
| Bedroom 3 | 0.25 | 0.17 | 0.62 | 0.48 |

- **Overnight cooling (tests heat loss):** the model beat the simple guess, that a room cools at its average rate whatever the weather, in **9 of 10 rooms**.
- **A full day ahead (tests everything together):** the model beat "same as yesterday" in **2 of 10 rooms** (Conservatory, Bedroom 3). Thermostats hold rooms to a routine, so yesterday is a hard guess to beat. **Don't use this model to forecast room temperatures.**

## Caveats

- **Heat loss is net of the neighbours.** A room surrounded by warm rooms cools slowly, so a long time isn't proof of good insulation. The second heat-loss column shows how much that matters.
- **Bedrooms include their new blinds**, fitted in October. Winter nights here are all after fitting, so nothing is mixed, but these aren't before-blinds figures.
- **Sun was measured in late summer and early autumn.** The winter sun is lower and weaker.
- **Night figures assume no other heat**, so body heat in an occupied bedroom makes it look slightly better at holding heat.
- The confidence intervals cover chance variation between days, not these systematic effects.
