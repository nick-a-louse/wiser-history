# Machine learning on my heating data, part 2: room by room

*December 2026. Follows [part 1, the whole house](heating-ml.md). All the figures and charts are on the [results page](../analysis/results/02_rooms.md), the method is in the [notebook](../analysis/02_room_model.ipynb), and terms are explained in the [glossary](../analysis/GLOSSARY.md). The code and this write-up were produced by Claude, an AI coding agent.*

## The question

Which rooms lose heat fastest, and how much do the radiators, the sun and the wind change that? (Bedrooms are numbered from the fastest to lose heat to the slowest.)

![How quickly each room loses heat](../analysis/results/img/02_rooms/loss.png)

## What the numbers say

- **The Conservatory loses heat more than twice as fast as any other room.** With the heating off, it loses 63% of its lead over the outside temperature in about 13 hours. The next leakiest, the Bathroom, takes 31 hours, and the slowest, Bedroom 3, 128.
- **The Conservatory has the least heating to spare.** At 0 °C outside, holding it at 19 °C would take about 80% of what its two radiators can give. Bedroom 3 would need about 9%.
- **Its always-on radiator does most of the work.** One of its two radiators has no valve, so it's hot whenever the boiler fires for any room. It warms the room about twice as fast as the radiator with a valve. About 10% of the room's radiator heat arrived when the room hadn't asked for any.
- **Wind matters most in the Conservatory, the two bathrooms and Bedroom 1.** In the Bathroom, 5 m/s more wind raises heat loss by about a third.
- **Sun matters most in the Conservatory by far**, then Bedrooms 3 and 1.

## How far to trust it

- **Heat loss: fairly well.** On three weeks of nights the model hadn't seen, it predicted cooling better than a simple guess in 9 of 10 rooms (not the Hall). A separate method, measuring each night's cooling directly, agrees to within about 20% in every room.
- **Forecasting temperatures: no.** Over a whole day, "the same as yesterday" beat the model in 8 of 10 rooms. It's a tool for comparing rooms and measuring changes.
- **Warm-up speeds: only in two rooms.** Most rooms are measured by a sensor on the radiator valve, which heats up faster than the room. Only the Conservatory and Bedroom 3 have a proper room thermostat. They rose about 1.5 °C and 0.8 °C in their first hour of heating.
- **A slow-cooling room isn't proof of good insulation.** Warm rooms around it help. That's why these figures compare rooms in this house, and shouldn't be compared with another house.

## Where the obvious method went wrong

The plan was one regression per room, with every effect in it. It ran, fitted well, and gave the wrong answer: for two rooms, heat loss came out at two and a half to three times what those rooms measurably lose at night.

The fix was to learn each number from the hours that show it most clearly. Heat loss comes from winter nights with the radiator long off, sun from days when the heating never ran, and the radiators from everything else. On a made-up house with known answers, that recovers the right numbers.

The lesson matches part 1: a good fit isn't evidence that the numbers mean what they're labelled as.

## What to act on

1. **Watch the Conservatory and Bedroom 3 in the lower flow temperature experiment.** Cooler radiators give less heat, and these two are the likeliest to feel it.
2. **Look at the Conservatory before any other room** for draughts, glazing or when it's heated.
3. **Check the Bathroom for draughts**, since it's second for heat loss and sensitive to wind.

## Is it worth running every week?

**Yes for heat loss, no for the rest.** A weekly heat-loss figure per room would show whether a change such as draught-proofing worked. It needs only simple sums, so it could run in the existing nightly job without adding a machine-learning library. The day-ahead predictions aren't good enough to publish.
