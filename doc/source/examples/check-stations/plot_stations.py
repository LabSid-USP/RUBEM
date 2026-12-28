"""Plot the two reports from the eight-gauge check-stations example."""

import csv
from collections import defaultdict

import matplotlib.pyplot as plt

with open("summary.csv", newline="", encoding="utf-8") as f:
    flagged = {row["station"] for row in csv.DictReader(f) if row["flagged"] == "True"}

stations = defaultdict(list)
with open("series.csv", newline="", encoding="utf-8") as f:
    for row in csv.DictReader(f):
        stations[row["station"]].append(row)

fig, axes = plt.subplots(4, 4, figsize=(10, 7.8), sharey="row", layout="constrained")
for i, (station, rows) in enumerate(stations.items()):
    group, column = divmod(i, 4)
    mass, deviation = axes[2 * group : 2 * group + 2, column]
    year = [int(row["year"]) for row in rows]
    expected = [float(row["cumulative_expected"]) for row in rows]
    observed = [float(row["cumulative_observed"]) for row in rows]
    values = [float(row["cumulative_deviation"]) for row in rows]

    k = year.index(1999)
    title = f"Station {station}"
    if station in flagged:
        title += " (flagged)"
        slope = observed[k] / expected[k]
        mass.plot(
            [expected[k], expected[-1]],
            [observed[k], slope * expected[-1]],
            "--",
            color="#b5410c",
        )
    mass.set_title(title, fontsize=10, fontweight="bold")
    mass.set(xticks=[0, 10000, 20000], xlim=(0, 30500), ylim=(0, 30500))
    deviation.set(xticks=[1990, 1999, 2009], xlim=(1988, 2011), ylim=(-2.3, 2.3))
    deviation.axhline(0, color="0.75", linewidth=1)
    for ax, x, y in [(mass, expected, observed), (deviation, year, values)]:
        ax.plot(x, y, color="#12577D", linewidth=2)
        ax.plot(x[k], y[k], "o", color="#c54410", markeredgecolor="white", markersize=7)
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(labelsize=9)
    if column == 0:
        mass.set_ylabel("Cumulative\nobserved (mm)")
        deviation.set_ylabel("Cumulative\ndeviation")
    mass.set_xlabel("Cumulative expected (mm)", fontsize=9)
    deviation.set_xlabel("Year")

fig.savefig("stations.png", dpi=150)
