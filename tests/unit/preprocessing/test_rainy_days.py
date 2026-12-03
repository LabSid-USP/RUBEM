"""Monthly rainy-day climatology on a two-year, two-station series.

Station 1 averages January 10 and 11 (10.5) and station 2 has only 6, so the
basin mean is 8.25. February counts 2020-02-29. March leaves out station 2,
whose missing share is 10/31. With a 1 mm threshold, April counts a 1 mm day
and ignores 0.999 mm.
The long file is ``date;Station;Value`` with those numeric station ids.
"""

import calendar
import csv
from datetime import date

import pytest

from rubem.preprocessing.rainy_days import build_rainy_days
from rubem.validation.lookup_tables import read_lookup_table

pytestmark = pytest.mark.unit


def add_year(observations, year, station, months, skip=None):
    skip = {month: set(days) for month, days in (skip or {}).items()}
    for month in range(1, 13):
        rainy_days = months.get(month, 2)
        for day in range(1, calendar.monthrange(year, month)[1] + 1):
            if day in skip.get(month, ()):
                continue
            value = 5.0 if day <= rainy_days else 0.0
            observations[(date(year, month, day), station)] = value


def scenario():
    observations = {}
    for year, january in ((2019, 10), (2020, 11)):
        add_year(observations, year, "1", {1: january, 2: 1, 3: 3, 4: 4})
    add_year(observations, 2019, "2", {2: 4, 3: 4, 4: 4}, skip={1: range(1, 32), 3: range(22, 32)})
    add_year(observations, 2020, "2", {1: 6, 2: 4, 3: 4, 4: 4}, skip={3: range(22, 32)})
    observations[(date(2020, 2, 28), "1")] = 0.999
    observations[(date(2020, 2, 29), "1")] = 1.0
    for year in (2019, 2020):
        for station in ("1", "2"):
            observations[(date(year, 4, 1), station)] = 1.0
            observations[(date(year, 4, 2), station)] = 0.999
    return observations


def write_series(path, layout):
    observations = scenario()
    stations = ("1", "2")
    if layout == "long":
        rows = [["date", "Station", "Value"]]
        for (day, station), value in sorted(observations.items()):
            rows.append([day.isoformat(), station, format(value, "g")])
    else:
        rows = [["date", *stations]]
        for day in sorted({day for day, _station in observations}):
            rows.append(
                [
                    day.isoformat(),
                    *(str(observations.get((day, station), "")) for station in stations),
                ]
            )
    path.write_text("".join(";".join(row) + "\n" for row in rows), encoding="utf-8")


def model_means(path):
    means = {int(keys[0]): value for keys, value in read_lookup_table(path)}
    assert list(means) == list(range(1, 13))
    return means


def inspection_table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["station", "month", "rainy_days"]
    return {(station, int(month)): rainy for station, month, rainy in rows[1:]}


def run(tmp_path, layout="long", **options):
    source = tmp_path / "precip.csv"
    write_series(source, layout)
    options.setdefault("threshold", 1.0)
    return build_rainy_days(source, tmp_path / "rainydays.txt", **options)


FULL = {1: 8.25, 2: 2.75, 3: 3.0, 4: 3.0, **{month: 2.0 for month in range(5, 13)}}


@pytest.mark.parametrize("layout", ["long", "wide"])
def test_climatology_averages_stations_after_years(tmp_path, layout):
    output, inspection = run(tmp_path, layout)

    assert model_means(output) == FULL
    per_station = inspection_table(inspection)
    assert float(per_station["1", 1]) == 10.5
    assert float(per_station["2", 1]) == 6
    assert per_station["2", 3] == ""
    assert len(per_station) == 24


def test_threshold_is_inclusive(tmp_path):
    output, inspection = run(tmp_path, threshold=5)

    means = model_means(output)
    assert means[1] == 8.25
    assert means[2] == 2.5
    assert means[4] == 2

    previous = output.read_bytes(), inspection.read_bytes()
    with pytest.raises(ValueError, match="threshold"):
        run(tmp_path, threshold=0)
    assert (output.read_bytes(), inspection.read_bytes()) == previous


def test_period_limits_years_and_skips_years_without_rows(tmp_path):
    output, _inspection = run(tmp_path, period=(2020, 2020))

    assert model_means(output)[1] == 8.5
    assert model_means(output)[2] == 3

    output, _inspection = run(tmp_path, period=(2018, 2020))

    assert model_means(output) == FULL


def test_gap_within_the_missing_allowance_counts_observed_days(tmp_path):
    output, inspection = run(tmp_path, "wide", max_missing=0.33)

    assert model_means(output)[3] == 3.5
    assert float(inspection_table(inspection)["2", 3]) == 4


def test_comma_delimiter(tmp_path):
    source = tmp_path / "precip.csv"
    write_series(source, "long")
    source.write_text(source.read_text(encoding="utf-8").replace(";", ","), encoding="utf-8")
    output = tmp_path / "rainydays.txt"

    assert build_rainy_days(source, output, delimiter=",", threshold=1.0) == (
        output,
        tmp_path / "rainydays_stations.csv",
    )

    assert model_means(output)[1] == 8.25


def _year(header, cells):
    lines = [header]
    for month in range(1, 13):
        for day in range(1, calendar.monthrange(2019, month)[1] + 1):
            lines.append(f"2019-{month:02d}-{day:02d};{cells(day)}")
    return "\n".join(lines) + "\n"


def test_default_threshold_counts_a_tenth_of_a_millimetre(tmp_path):
    source = tmp_path / "precip.csv"
    readings = {1: "0.1", 2: "0.09"}
    source.write_text(
        _year("date;Station;Value", lambda day: f"1;{readings.get(day, '0')}"), encoding="utf-8"
    )

    output, _inspection = build_rainy_days(source, tmp_path / "rainydays.txt")

    assert model_means(output) == dict.fromkeys(range(1, 13), 1.0)


def test_missing_source_or_clone_is_reported_as_missing(tmp_path):
    with pytest.raises(FileNotFoundError, match="Input not found"):
        build_rainy_days(tmp_path / "grids", tmp_path / "table.txt", clone=tmp_path / "clone.map")
    (tmp_path / "grids").mkdir()
    with pytest.raises(FileNotFoundError, match="Raster not found"):
        build_rainy_days(tmp_path / "grids", tmp_path / "table.txt", clone=tmp_path / "clone.map")


def test_output_under_a_file_is_rejected_before_reading_input(tmp_path):
    source = tmp_path / "precip.csv"
    source.write_text("not a station csv\n", encoding="utf-8")

    with pytest.raises(ValueError, match="not a directory"):
        build_rainy_days(source, source / "rainydays.txt")


@pytest.mark.parametrize(
    ("body", "extra", "diagnostic"),
    [
        ("date;Station;Value\n2019-01-01;1;1\n2019-01-01;1;4\n", {}, "duplicate"),
        ("date;A;B\n2019-06-01;1;0\n2019-06-01;2;3\n", {}, "duplicate"),
        ("date;A;A\n2019-06-01;1;2\n", {}, "unique"),
        ("date;station;value\n2019-02-29;1;1\n", {}, "date"),
        ("date;station;value\n2019-01-01;1;abc\n", {}, "precipitation"),
        ("date;station;value\n2019-01-01;1;-1\n", {}, "nonnegative"),
        ("date;station;value\n2019-01-01;1\n", {}, "columns"),
        ("date;station;value\n", {}, "coverage"),
        (_year("date;Station;Value", lambda _day: "1;0"), {}, "zero"),
        (
            _year("date;station;value;qc", lambda day: "1;5;0" if day == 1 else "1;0;0"),
            {},
            "long station csv",
        ),
        ("date;Station;Value\n2019-01-01;1;1\n", {"period": (2020, 2019)}, "period"),
        ("date;Station;Value\n2019-01-01;1;1\n", {"threshold": -1}, "threshold"),
        ("date;Station;Value\n2019-01-01;1;1\n", {"max_missing": 1.1}, "missing fraction"),
    ],
    ids=[
        "duplicate-long",
        "duplicate-wide",
        "duplicate-header",
        "invalid-date",
        "nonnumeric",
        "negative-rain",
        "short-row",
        "no-months",
        "zero-month",
        "ambiguous-schema",
        "reversed-years",
        "negative-threshold",
        "missing-fraction",
    ],
)
def test_rejects_invalid_input(tmp_path, body, extra, diagnostic):
    source = tmp_path / "precip.csv"
    output = tmp_path / "rainydays.txt"
    inspection = tmp_path / "stations.csv"
    source.write_text(body, encoding="utf-8")

    with pytest.raises(ValueError, match=f"(?i){diagnostic}"):
        build_rainy_days(source, output, inspection=inspection, **extra)

    assert not output.exists()
    assert not inspection.exists()


@pytest.mark.parametrize("inspection_is_input", [False, True])
def test_rejects_overwriting_source_from_python(tmp_path, inspection_is_input):
    source = tmp_path / "input.csv"
    write_series(source, "long")
    previous = source.read_bytes()
    output = tmp_path / "table.txt" if inspection_is_input else source
    inspection = source if inspection_is_input else tmp_path / "inspection.csv"

    with pytest.raises(ValueError, match="overwrite an input"):
        build_rainy_days(source, output, inspection=inspection)
    assert source.read_bytes() == previous
