import csv
import math
from pathlib import Path

import numpy as np
import pytest

from rubem.preprocessing._io import PreprocessingError
from rubem.preprocessing.station_consistency import (
    SERIES_COLUMNS,
    SUMMARY_COLUMNS,
    _nearest_existing,
    _regional_vector,
    _test_station,
    check_stations,
    critical_values,
    cumulative_deviations,
)
from tests.helpers.config import REPO_ROOT

pytestmark = pytest.mark.unit

LEVELS = (80, 95, 70, 110, 100, 85, 120, 90, 75, 105, 115, 88)
FIRST_YEAR = 1981


def monthly_values(yearly_levels):
    return [level for level in yearly_levels for _ in range(12)]


def write_matrix(path, station_values):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        for station, values in enumerate(station_values, start=1):
            writer.writerow([-46, -23 + station / 10, *values])


def noisy_network(seed=2, stations=8, years=30, noise=0.04):
    """Annual totals of a homogeneous region, rounded as monthly depths of 0.1 mm."""
    rng = np.random.RandomState(seed)  # The legacy generator keeps its stream across releases.
    regional = rng.gamma(20, 60, years)
    scales = np.linspace(0.7, 1.4, stations)
    annual = np.outer(regional, scales) * rng.normal(1, noise, (years, stations))
    return np.round(annual / 12, 1) * 12


def write_annual(path, annual):
    write_matrix(path, [monthly_values(column / 12) for column in annual.T])


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def run(stations, tmp_path, **options):
    summary, series = tmp_path / "summary.csv", tmp_path / "series.csv"
    options.setdefault("start_year", FIRST_YEAR)
    assert check_stations(stations, summary, series=series, **options) == summary
    summary_rows = read_csv(summary)
    series_rows = read_csv(series)
    assert tuple(summary_rows[0]) == SUMMARY_COLUMNS
    assert tuple(series_rows[0]) == SERIES_COLUMNS
    by_station_year = {(row["station"], int(row["year"])): row for row in series_rows}
    assert len(by_station_year) == len(series_rows)
    return {row["station"]: row for row in summary_rows}, by_station_year


def flagged(row):
    return {"True": True, "False": False, "": None}[row["flagged"]]


def proportional_network(factors, stations=6):
    """Noise-free annual totals of 12 years; ``factors`` multiplies the first station."""
    annual = np.outer(np.array(LEVELS, dtype=float) * 12, np.linspace(1.0, 1.5, stations))
    annual[:, 0] *= factors
    return annual


def test_proportional_network_has_no_break_to_test(tmp_path):
    stations = tmp_path / "stations.csv"
    scales = (1, 2, 3, 4, 5)
    write_matrix(stations, [monthly_values(scale * level for level in LEVELS) for scale in scales])

    summary, series = run(stations, tmp_path)

    for station in map(str, scales):
        row = summary[station]
        assert (int(row["first_year"]), int(row["last_year"]), int(row["years"])) == (
            1981,
            1992,
            12,
        )
        assert float(row["correlation"]) == pytest.approx(1)
        assert row["q"] == row["r"] == row["extreme_year"] == row["shift"] == ""
        weight = (1 / math.sqrt(10) - 1 / math.sqrt(12)) / (1 / math.sqrt(10) - 1 / math.sqrt(20))
        assert float(row["q_critical"]) == pytest.approx(1.29 + 0.13 * weight)
        assert flagged(row) is False
        assert "constant" in row["note"]
    for station in scales:
        cumulative = 0
        for year, level in enumerate(LEVELS, start=FIRST_YEAR):
            row = series[str(station), year]
            cumulative += 12 * level * station
            assert int(row["months"]) == 12
            assert int(row["reference_stations"]) == 4
            assert float(row["expected"]) == pytest.approx(12 * level * station)
            assert float(row["ratio"]) == pytest.approx(1)
            assert float(row["cumulative_observed"]) == pytest.approx(cumulative)
            assert float(row["cumulative_expected"]) == pytest.approx(cumulative)
            assert row["cumulative_deviation"] == ""


def test_homogeneous_noisy_network_flags_no_station(tmp_path):
    stations = tmp_path / "stations.csv"
    write_annual(stations, noisy_network())

    summary, _ = run(stations, tmp_path)

    assert len(summary) == 8
    for row in summary.values():
        assert int(row["years"]) == 30
        assert row["note"] == ""
        assert float(row["q"]) < float(row["q_critical"])
        assert float(row["r"]) < float(row["r_critical"])
        assert flagged(row) is False


def test_step_change_flags_the_station_and_the_last_year_before_it(tmp_path):
    stations = tmp_path / "stations.csv"
    annual = noisy_network()
    annual[15:, 3] *= 0.85
    write_annual(stations, annual)

    summary, series = run(stations, tmp_path)

    assert {station for station, row in summary.items() if flagged(row)} == {"4"}
    shifted = summary["4"]
    assert int(shifted["extreme_year"]) == FIRST_YEAR + 14
    assert float(shifted["q"]) > float(shifted["q_critical"])
    assert float(shifted["shift"]) == pytest.approx(-0.15, abs=0.02)
    deviations = [float(series["4", year]["cumulative_deviation"]) for year in range(1981, 2011)]
    assert float(shifted["q"]) == pytest.approx(max(map(abs, deviations)))
    assert float(shifted["r"]) == pytest.approx(max(deviations) - min(deviations))
    assert deviations[-1] == 0


def test_one_anomalous_year_flags_no_other_station(tmp_path):
    stations = tmp_path / "stations.csv"
    annual = noisy_network()
    annual[10, 2] *= 1.8
    write_annual(stations, annual)

    summary, _ = run(stations, tmp_path)

    assert [flagged(row) for row in summary.values()] == [False] * 8


def test_a_shift_at_several_stations_flags_the_whole_network():
    annual = noisy_network(stations=7)
    annual[15:, :3] *= 0.8
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 30)
    ids = list("ABCDEFG")

    tests = [_test_station(annual, years, ids, col, 0.01) for col in range(7)]

    # Each unchanged station's reference holds three of the changed ones.
    assert [test.flagged for test in tests] == [True] * 7
    assert {test.extreme_year for test in tests} == {FIRST_YEAR + 14}


def test_a_dry_first_segment_keeps_the_statistics_without_a_shift(tmp_path):
    stations = tmp_path / "stations.csv"
    annual = np.full((20, 6), 1200.0)
    annual[:10, 0] = 0
    write_annual(stations, annual)

    summary, _ = run(stations, tmp_path)

    dry = summary["1"]
    assert float(dry["q"]) == pytest.approx(math.sqrt(5))
    assert int(dry["extreme_year"]) == FIRST_YEAR + 9
    assert flagged(dry) is True
    assert dry["shift"] == ""
    assert "shift is undefined" in dry["note"]
    assert all(flagged(summary[str(station)]) is not None for station in range(2, 7))


def test_two_opposite_shifts_flag_the_station_through_r_alone():
    annual = proportional_network([1] * 4 + [1.3] * 4 + [1] * 4)
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 12)

    test = _test_station(annual, years, list("ABCDEF"), 0, 0.01)

    # In blocks of four years the ratios deviate by -0.1, +0.2 and -0.1 from
    # their mean, so S** falls to -sqrt(2/3) and then climbs to +sqrt(2/3).
    q_critical, r_critical = critical_values(12, 0.01)
    assert test.critical == (q_critical, r_critical)
    assert test.q == pytest.approx(math.sqrt(2 / 3))
    assert test.r == pytest.approx(2 * math.sqrt(2 / 3))
    assert test.q < q_critical < r_critical < test.r
    assert test.flagged is True


def test_a_noise_free_step_gives_the_exact_shift_and_year():
    # Neither segment is constant, so dropping or adding a year at either end
    # of a segment changes its mean.
    ratios = np.array([1] * 5 + [1.1] + [0.8, 0.85, 0.85, 0.85, 0.85, 0.9])
    annual = proportional_network(ratios)
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 12)

    test = _test_station(annual, years, list("ABCDEF"), 0, 0.01)

    centered = ratios - ratios.mean()
    assert test.q == pytest.approx(centered[:6].sum() / (centered.std() * math.sqrt(12)))
    assert test.extreme_year == FIRST_YEAR + 5
    # The mean up to the extreme year includes it; the mean after it does not.
    assert test.shift == pytest.approx(ratios[6:].mean() / ratios[:6].mean() - 1, abs=1e-12)
    assert test.flagged is True


@pytest.mark.parametrize("significance, expected", [(0.1, True), (0.01, False)])
def test_the_significance_level_sets_the_critical_values_and_the_flag(
    tmp_path, significance, expected
):
    stations = tmp_path / "stations.csv"
    write_annual(stations, proportional_network([1] * 2 + [0.85] * 10))

    summary, _ = run(stations, tmp_path, significance=significance)

    row = summary["1"]
    q_critical, r_critical = critical_values(12, significance)
    assert float(row["q_critical"]) == pytest.approx(q_critical)
    assert float(row["r_critical"]) == pytest.approx(r_critical)
    # A step after two of twelve years gives Q = R = sqrt(12 * 2/12 * 10/12).
    assert float(row["q"]) == pytest.approx(math.sqrt(12 * 2 / 12 * 10 / 12))
    assert float(row["r"]) == pytest.approx(float(row["q"]))
    assert flagged(row) is expected


def test_reference_stations_counts_only_the_stations_in_the_fit():
    annual = noisy_network(stations=6, years=20)
    annual[2:, 5] = np.nan
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 20)
    ids = list("ABCDEF")

    test = _test_station(annual, years, ids, 0, 0.01)
    without = _test_station(annual[:, :5], years, ids[:5], 0, 0.01)

    np.testing.assert_array_equal(test.reference, without.reference)
    np.testing.assert_array_equal(test.reference_stations, np.full(20, 4))


def test_the_tested_station_is_not_part_of_its_reference():
    annual = noisy_network()
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 30)
    ids = [str(station) for station in range(1, 9)]
    changed = annual.copy()
    changed[15:, 3] *= 0.85
    changed[10, 3] *= 3

    before = _test_station(annual, years, ids, 3, 0.01)
    after = _test_station(changed, years, ids, 3, 0.01)

    np.testing.assert_array_equal(after.reference, before.reference)
    np.testing.assert_array_equal(after.reference_stations, before.reference_stations)


def test_check_stations_documented_example(tmp_path):
    stations = Path(REPO_ROOT) / "doc/source/examples/check-stations/stations.csv"

    summary, series = run(stations, tmp_path, start_year=1990)

    assert len(summary) == 8
    assert all(flagged(row) is not None for row in summary.values())
    assert {station for station, row in summary.items() if flagged(row)} == {"4", "7"}
    for station, shift, extreme in (("4", -0.173, 2.02), ("7", 0.038, -1.45)):
        assert summary[station]["extreme_year"] == "1999"
        assert round(float(summary[station]["shift"]), 3) == shift
        assert round(float(series[station, 1999]["cumulative_deviation"]), 2) == extreme
        assert round(float(summary[station]["q"]), 2) == abs(extreme)

    revised, _ = run(stations, tmp_path, start_year=1990, exclude_from_reference=["4"])

    assert {station for station, row in revised.items() if flagged(row)} == {"4"}
    assert flagged(revised["7"]) is False
    assert round(float(revised["7"]["q"]), 2) == 1.24


def test_a_station_excluded_from_the_reference_is_still_tested(tmp_path):
    stations = tmp_path / "stations.csv"
    annual = noisy_network()
    annual[15:, 3] *= 0.85
    write_annual(stations, annual)
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 30)
    ids = [str(station) for station in range(1, 9)]
    clean = np.delete(annual, 3, axis=1)

    summary, series = run(stations, tmp_path, exclude_from_reference=["4"])

    assert {station for station, row in summary.items() if flagged(row)} == {"4"}
    assert {int(series["1", year]["reference_stations"]) for year in years} == {6}
    expected = _test_station(clean, years, [i for i in ids if i != "4"], 0, 0.01)
    assert float(summary["1"]["q"]) == pytest.approx(expected.q)
    with pytest.raises(PreprocessingError, match="Unknown stations"):
        check_stations(stations, tmp_path / "x.csv", start_year=1981, exclude_from_reference=["9"])


def test_a_single_station_id_excludes_that_station_only(tmp_path):
    stations = tmp_path / "stations.csv"
    write_annual(stations, noisy_network(stations=12))
    (tmp_path / "list").mkdir()
    (tmp_path / "id").mkdir()

    by_list = run(stations, tmp_path / "list", exclude_from_reference=["12"])
    by_id = run(stations, tmp_path / "id", exclude_from_reference="12")

    assert by_id == by_list
    # Station 3 keeps stations 1 and 2 in its reference: 12 minus itself and 12.
    series = by_id[1]
    assert {int(series["3", year]["reference_stations"]) for year in range(1981, 2011)} == {10}


def test_station_coefficient_does_not_change_the_statistics(tmp_path):
    annual = noisy_network()
    annual[15:, 3] *= 0.85
    scaled = annual.copy()
    scaled[:, 3] *= 3
    write_annual(tmp_path / "a.csv", annual)
    write_annual(tmp_path / "b.csv", scaled)
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()

    first, _ = run(tmp_path / "a.csv", tmp_path / "one")
    second, _ = run(tmp_path / "b.csv", tmp_path / "two")

    assert float(second["4"]["coefficient"]) == pytest.approx(3 * float(first["4"]["coefficient"]))
    for column in ("q", "r", "shift"):
        assert float(second["4"][column]) == pytest.approx(float(first["4"][column]))
    assert second["4"]["extreme_year"] == first["4"]["extreme_year"]


def test_cumulative_deviations_follow_the_rescaled_partial_sums():
    # Mean 1.5, standard deviation 0.5 (denominator n), n = 6.
    deviations = cumulative_deviations([1, 1, 1, 2, 2, 2])
    np.testing.assert_allclose(deviations, np.array([-1, -2, -3, -2, -1, 0]) / math.sqrt(6))
    assert cumulative_deviations([2.0] * 12) is None
    assert cumulative_deviations([1.0, 1.0 + 1e-9] * 6) is None
    assert cumulative_deviations([]) is None


def test_q_and_r_match_an_independent_implementation():
    # Q/sqrt(n) and R/sqrt(n) from pyhomogeneity 1.1 (buishand_q_test and
    # buishand_range_test) for this series.
    series = [1.0, 1.3, 0.9, 1.2, 1.05, 0.8, 0.7, 1.1, 0.8, 0.75, 1.25, 0.8]
    deviations = cumulative_deviations(series)
    assert np.abs(deviations).max() == pytest.approx(0.8624479015846475, abs=1e-12)
    assert deviations.max() - deviations.min() == pytest.approx(1.0192566109636787, abs=1e-12)
    # pyhomogeneity reports the change point as the length of the first segment.
    assert np.argmax(np.abs(deviations)) + 1 == 5


@pytest.mark.parametrize(
    "years, significance, expected",
    [
        # Rows of Buishand (1982), Table 1.
        (10, 0.1, (1.05, 1.21)),
        (20, 0.01, (1.42, 1.60)),
        (30, 0.05, (1.24, 1.50)),
        (40, 0.1, (1.13, 1.42)),
        (50, 0.01, (1.52, 1.78)),
        (100, 0.05, (1.29, 1.62)),
    ],
)
def test_critical_values_match_the_table_at_its_sample_sizes(years, significance, expected):
    assert critical_values(years, significance) == pytest.approx(expected, abs=1e-12)


@pytest.mark.parametrize(
    "years, significance, expected",
    [
        # Leander and Buishand (2004), Table 3.2: 1% criteria for 53 and 71 years.
        (53, 0.01, (1.52, 1.78)),
        (71, 0.01, (1.53, 1.81)),
        # Wijngaard et al. (2003), Table IV: simulated R/sqrt(n) for n = 70.
        (70, 0.01, (None, 1.81)),
        (70, 0.05, (None, 1.59)),
    ],
)
def test_critical_values_between_the_sizes_agree_with_published_criteria(
    years, significance, expected
):
    for value, published in zip(critical_values(years, significance), expected):
        if published is not None:
            assert value == pytest.approx(published, abs=0.015)


@pytest.mark.parametrize("years", [15, 70])
def test_interpolated_critical_values_keep_their_level(years):
    rng = np.random.default_rng(years)
    centered = rng.normal(size=(40_000, years))
    centered -= centered.mean(axis=1, keepdims=True)
    spread = np.sqrt(np.mean(centered**2, axis=1, keepdims=True))
    deviations = np.cumsum(centered, axis=1) / (spread * math.sqrt(years))
    q, r = critical_values(years, 0.01)
    assert 0.008 < np.mean(np.abs(deviations).max(axis=1) > q) < 0.012
    assert 0.008 < np.mean(np.ptp(deviations, axis=1) > r) < 0.012


def test_critical_values_beyond_the_table():
    assert critical_values(9) is None
    q, r = critical_values(400)
    assert (q, r) == pytest.approx(((1.63 + 1.55) / 2, (2.00 + 1.86) / 2))
    assert critical_values(10**12) == pytest.approx((1.63, 2.00), abs=1e-4)
    with pytest.raises(PreprocessingError, match="significance"):
        critical_values(30, 0.02)


def test_missing_year_does_not_advance_either_double_mass_axis(tmp_path):
    stations = tmp_path / "stations.csv"
    with stations.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["step", "id", "x", "y", "value"])
        for step, value in enumerate(monthly_values(LEVELS), start=1):
            for scale, station in enumerate("ABCDE", start=1):
                if station != "D" or not 25 <= step <= 36:
                    writer.writerow([step, station, -46, -23 + scale / 10, scale * value])

    summary, series = run(stations, tmp_path, stations_format="long")

    assert int(summary["D"]["years"]) == 11
    missing = series["D", 1983]
    assert int(missing["months"]) == 0
    for column in ("annual_total", "ratio", "cumulative_observed", "cumulative_expected"):
        assert missing[column] == ""
    assert int(series["A", 1983]["reference_stations"]) == 3
    assert float(series["A", 1983]["cumulative_expected"]) == pytest.approx(12 * sum(LEVELS[:3]))
    for year, last in [(1982, 2), (1984, 4), (1992, 12)]:
        row = series["D", year]
        cumulative = 4 * 12 * (sum(LEVELS[:last]) - (LEVELS[2] if last > 2 else 0))
        assert float(row["cumulative_observed"]) == pytest.approx(cumulative)
        assert float(row["cumulative_expected"]) == pytest.approx(cumulative)


def test_hydrological_year_starts_in_october_and_uses_start_year_label(tmp_path):
    stations = tmp_path / "stations.csv"
    write_matrix(stations, [[scale * (1 + v % 7) for v in range(1, 145)] for scale in range(1, 6)])

    _, series = run(stations, tmp_path, start_month=9, year_start_month=10, min_months=11)

    assert int(series["1", 1980]["months"]) == 1
    assert series["1", 1980]["annual_total"] == ""
    for year, first_step in enumerate(range(2, 134, 12), start=1981):
        row = series["1", year]
        assert int(row["months"]) == 12
        steps = range(first_step, first_step + 12)
        assert float(row["annual_total"]) == pytest.approx(sum(1 + v % 7 for v in steps))
    assert int(series["1", 1992]["months"]) == 11


def test_constant_station_has_blank_correlation(tmp_path):
    stations = tmp_path / "stations.csv"
    variable = [monthly_values(scale * level for level in LEVELS) for scale in (1, 2, 3, 4)]
    write_matrix(stations, [*variable, monthly_values((100,) * 12)])

    summary, _ = run(stations, tmp_path)

    assert summary["5"]["correlation"] == ""
    assert float(summary["1"]["correlation"]) > 0.9


def test_reports_cannot_overwrite_the_input_or_each_other(tmp_path):
    stations = tmp_path / "stations.csv"
    write_annual(stations, noisy_network())
    original = stations.read_bytes()

    for output, series in [
        (stations, None),
        (tmp_path / "summary.csv", stations),
        (tmp_path / "same.csv", tmp_path / "same.csv"),
        (tmp_path / "reports.csv", tmp_path / "reports.csv" / "series.csv"),
        (tmp_path / "series.csv" / "summary.csv", tmp_path / "series.csv"),
        (stations / "summary.csv", None),
    ]:
        with pytest.raises(PreprocessingError, match="different files"):
            check_stations(stations, output, series=series, start_year=FIRST_YEAR)
    (tmp_path / "folder").mkdir()
    for output, series in [
        (tmp_path / "folder", None),
        (tmp_path / "summary.csv", tmp_path / "folder"),
    ]:
        with pytest.raises(PreprocessingError, match="cannot replace a directory"):
            check_stations(stations, output, series=series, start_year=FIRST_YEAR)
    with pytest.raises(PreprocessingError, match="needs a file name"):
        check_stations(stations, tmp_path / "missing" / "..", start_year=FIRST_YEAR)
    assert stations.read_bytes() == original
    assert sorted(path.name for path in tmp_path.iterdir()) == ["folder", "stations.csv"]
    assert not any((tmp_path / "folder").iterdir())


def test_a_report_cannot_be_written_inside_a_file(tmp_path):
    stations = tmp_path / "stations.csv"
    write_annual(stations, noisy_network())
    archive = tmp_path / "archive.csv"
    archive.write_text("kept\n", encoding="utf-8")

    for output, series in [
        (archive / "summary.csv", None),
        (tmp_path / "summary.csv", archive / "nested" / "series.csv"),
    ]:
        with pytest.raises(PreprocessingError, match="inside a file"):
            check_stations(stations, output, series=series, start_year=FIRST_YEAR)
    assert archive.read_text(encoding="utf-8") == "kept\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["archive.csv", "stations.csv"]


def test_a_report_folder_without_an_existing_ancestor_is_left_to_the_writer(tmp_path, monkeypatch):
    # As on a Windows drive that is not mounted: no ancestor exists.
    monkeypatch.setattr(Path, "exists", lambda self, **kwargs: False)
    assert _nearest_existing(tmp_path / "offline" / "summary.csv") is None


def test_a_parent_step_in_a_report_path_creates_no_folder(tmp_path):
    stations = tmp_path / "stations.csv"
    write_annual(stations, noisy_network())
    series = tmp_path / "series.csv"
    series.write_text("old\n", encoding="utf-8")

    written = check_stations(
        stations,
        tmp_path / "summary.csv",
        series=tmp_path / "summary.csv" / ".." / "series.csv",
        start_year=FIRST_YEAR,
    )

    assert written == tmp_path / "summary.csv"
    assert written.is_file() and len(read_csv(written)) == 8
    assert tuple(read_csv(series)[0]) == SERIES_COLUMNS
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "series.csv",
        "stations.csv",
        "summary.csv",
    ]


def test_correlation_uses_the_years_with_a_positive_reference(tmp_path):
    stations = tmp_path / "stations.csv"
    annual = noisy_network(stations=6, years=20)
    annual[5, :5] = 0  # Dry at every other gauge, wet at gauge 6.
    annual[5, 5] *= 3
    write_annual(stations, annual)

    summary, series = run(stations, tmp_path)

    rows = [series["6", year] for year in range(FIRST_YEAR, FIRST_YEAR + 20)]
    totals = np.array([float(row["annual_total"]) for row in rows])
    index = np.array([float(row["reference_index"]) for row in rows])
    positive = index > 0
    assert positive.sum() == int(summary["6"]["years"]) == 19
    expected = np.corrcoef(totals[positive], index[positive])[0, 1]
    assert float(summary["6"]["correlation"]) == pytest.approx(expected)
    assert expected != pytest.approx(np.corrcoef(totals, index)[0, 1], abs=0.05)


def test_series_is_optional(tmp_path):
    stations = tmp_path / "stations.csv"
    write_annual(stations, noisy_network())
    summary = tmp_path / "summary.csv"

    check_stations(stations, summary, start_year=FIRST_YEAR)

    assert len(read_csv(summary)) == 8
    assert sorted(path.name for path in tmp_path.iterdir()) == ["stations.csv", "summary.csv"]


def test_station_with_too_few_years_is_reported_untested(tmp_path):
    stations = tmp_path / "stations.csv"
    annual = noisy_network(years=14)
    annual[:6, 0] = np.nan
    write_matrix(
        stations,
        [
            [None if math.isnan(value) else value for value in monthly_values(column / 12)]
            for column in annual.T
        ],
    )

    summary, series = run(stations, tmp_path)

    untested = summary["1"]
    assert int(untested["years"]) == 8
    assert untested["q"] == untested["q_critical"] == untested["flagged"] == ""
    assert "needs 10" in untested["note"]
    assert float(untested["coefficient"]) > 0
    assert all(flagged(summary[str(station)]) is not None for station in range(2, 9))
    # The station still gets its double mass curve.
    last = series["1", FIRST_YEAR + 13]
    assert float(last["cumulative_observed"]) == pytest.approx(np.nansum(annual[:, 0]))
    assert float(last["cumulative_expected"]) > 0
    assert last["cumulative_deviation"] == ""


@pytest.mark.parametrize(
    "ratios, notes",
    [
        ([0] * 8, ["no positive rainfall"]),
        ([0] * 15, ["no positive rainfall"]),
        ([0] * 7 + [1], ["Nonpositive modal rainfall estimate", "the test needs 10"]),
    ],
)
def test_a_station_without_a_positive_scale_is_reported_untested(ratios, notes):
    annual = np.full((15, 6), 1200.0)
    annual[:, 0] = np.nan
    annual[: len(ratios), 0] = 1200.0 * np.array(ratios)

    test = _test_station(annual, np.arange(FIRST_YEAR, FIRST_YEAR + 15), list("ABCDEF"), 0, 0.01)

    assert test.coefficient is None and test.flagged is None
    assert not np.isfinite(test.expected).any()
    assert all(note in test.note for note in notes)


def test_a_station_without_a_modal_scale_is_still_tested(tmp_path):
    stations = tmp_path / "stations.csv"
    # A varying reference: the test series is the ratio to it, not the depth.
    annual = np.outer(np.resize(LEVELS, 20) * 12.0, np.linspace(1.0, 1.5, 6))
    annual[3:, 0] = 0  # The gauge records zeros after three years.
    write_annual(stations, annual)

    summary, series = run(stations, tmp_path, exclude_from_reference="1")

    failed = summary["1"]
    ratios = np.array([1.0] * 3 + [0.0] * 17)
    centered = ratios - ratios.mean()
    q = centered[:3].sum() / (centered.std() * math.sqrt(20))
    assert "Nonpositive modal rainfall estimate for station 1" in failed["note"]
    assert failed["coefficient"] == ""
    assert float(failed["q"]) == pytest.approx(q)
    # S** rises for three years and falls back to zero, so R equals Q.
    assert float(failed["r"]) == pytest.approx(q)
    assert int(failed["extreme_year"]) == FIRST_YEAR + 2
    assert float(failed["shift"]) == pytest.approx(-1)
    assert q > critical_values(20)[0]
    assert flagged(failed) is True
    year = series["1", FIRST_YEAR + 2]
    assert year["expected"] == year["ratio"] == ""
    assert year["cumulative_observed"] == year["cumulative_expected"] == ""
    assert float(year["cumulative_deviation"]) == pytest.approx(q)
    # Kept out of the other references, the failed gauge leaves them testable.
    assert all(flagged(summary[str(station)]) is False for station in range(2, 7))


def test_a_station_without_a_modal_scale_keeps_every_note():
    annual = np.full((20, 6), 1200.0)
    annual[:17, 0] = 0  # The gauge records rain only in its last three years.

    test = _test_station(annual, np.arange(FIRST_YEAR, FIRST_YEAR + 20), list("ABCDEF"), 0, 0.01)

    assert test.flagged is True and test.shift is None
    assert "Nonpositive modal rainfall estimate" in test.note
    assert "shift is undefined" in test.note


@pytest.mark.parametrize("depth", [1e-170, 1e170])
def test_a_station_without_a_modal_scale_keeps_its_statistics_at_extreme_depths(depth):
    annual = np.full((20, 6), 1200.0)
    annual[3:, 0] = 0
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 20)

    with np.errstate(over="raise", divide="raise", invalid="raise"):
        plain = _test_station(annual, years, list("ABCDEF"), 0, 0.01)
        scaled = _test_station(annual * depth, years, list("ABCDEF"), 0, 0.01)

    assert plain.coefficient is None and scaled.coefficient is None
    assert scaled.q == pytest.approx(plain.q)
    assert scaled.extreme_year == plain.extreme_year
    assert scaled.flagged is plain.flagged is True


def test_a_station_too_short_to_scale_has_no_double_mass_curve():
    annual = noisy_network(stations=6, years=14)
    annual[2:, 0] = np.nan
    years = np.arange(FIRST_YEAR, FIRST_YEAR + 14)

    test = _test_station(annual, years, list("ABCDEF"), 0, 0.01)

    assert test.coefficient is None and test.flagged is None
    assert not np.isfinite(test.expected).any()
    assert "station scale 3" in test.note


@pytest.mark.parametrize("stations_count, years", [(4, 12), (5, 9)])
def test_network_too_small_for_any_test_is_an_error(tmp_path, stations_count, years):
    stations = tmp_path / "stations.csv"
    write_annual(stations, noisy_network(stations=stations_count, years=years))
    with pytest.raises(PreprocessingError, match="No station could be tested"):
        check_stations(stations, tmp_path / "summary.csv", start_year=FIRST_YEAR)
    assert not (tmp_path / "summary.csv").exists()


def test_station_scales_follow_equation_27_and_the_unit_modal_index():
    # For [1, 1, 1, 5], the mean is 2, variance 3, skewness 2/sqrt(3).
    # Evaluating Hiez (1977) eq. 27 gives the following mode.
    mode = 1.3139496334919527
    annual = np.array([1, 1, 1, 5])[:, None] * np.array([1, 2, 3, 4])
    index, coefficient = _regional_vector(annual, np.arange(4), list("ABCD"))
    np.testing.assert_allclose(index, np.array([1, 1, 1, 5]) / mode)
    np.testing.assert_allclose(coefficient, np.array([1, 2, 3, 4]) * mode)


def test_disconnected_rainfall_networks_cannot_share_a_scale():
    totals = np.full((6, 8), np.nan)
    totals[:3, :4] = 100.0
    totals[3:, 4:] = 200.0
    with pytest.raises(PreprocessingError, match="disconnected"):
        _regional_vector(totals, np.arange(6), list("ABCDEFGH"))


def test_a_diverging_reference_fails_only_its_station(tmp_path):
    stations = tmp_path / "stations.csv"
    # Gauge 1 starts after 25 years, gauge 2 stops after 35, and the other
    # four record zeros for 25 years: the reference of gauge 1 cannot settle.
    annual = np.full((60, 6), 1000.0)
    annual[:25, 0] = np.nan
    annual[35:, 1] = np.nan
    annual[:25, 2:] = 0
    write_matrix(
        stations,
        [
            [None if math.isnan(value) else value for value in monthly_values(column / 12)]
            for column in annual.T
        ],
    )

    summary, _ = run(stations, tmp_path)

    assert summary["1"]["note"].startswith("No reference without this station:")
    assert flagged(summary["1"]) is None
    assert flagged(summary["2"]) is False


def test_a_dry_year_leaves_the_unit_mode_of_the_wet_years_unchanged():
    # A skewed vector whose mode is barely positive without the dry year.
    wet = np.outer([50.0] * 20 + [1000.0] * 3, np.linspace(0.8, 1.2, 6))
    with_dry = np.vstack([wet, np.zeros(6)])

    index, coefficient = _regional_vector(wet, np.arange(23), list("ABCDEF"))
    dry_index, dry_coefficient = _regional_vector(with_dry, np.arange(24), list("ABCDEF"))

    np.testing.assert_array_equal(dry_index[:23], index)
    assert dry_index[23] == 0
    np.testing.assert_array_equal(dry_coefficient, coefficient)


def test_both_axes_need_enough_observations_for_the_mode():
    with pytest.raises(PreprocessingError, match="four stations"):
        _regional_vector(np.ones((6, 3)), np.arange(6), list("ABC"))
    with pytest.raises(PreprocessingError, match="three observations"):
        _regional_vector(np.ones((2, 4)), np.arange(2), list("ABCD"))


def test_uniformly_dry_year_and_local_zero_are_observations(tmp_path):
    stations = tmp_path / "stations.csv"
    levels = [10, 11, 0, 9, 12, 10, 11, 9, 10, 12, 11, 10]
    values = [monthly_values(levels) for _ in range(5)]
    values[-1][-12:] = [0] * 12
    write_matrix(stations, values)

    summary, series = run(stations, tmp_path)

    dry = series["5", 1983]
    assert float(dry["annual_total"]) == float(dry["reference_index"]) == 0
    assert dry["ratio"] == dry["cumulative_deviation"] == ""
    assert float(dry["cumulative_observed"]) == float(series["5", 1982]["cumulative_observed"])
    local = series["5", 1992]
    assert float(local["ratio"]) == 0
    assert local["cumulative_deviation"] == "0.0"
    assert int(summary["5"]["years"]) == 11
    assert int(summary["5"]["extreme_year"]) == 1991


def test_staggered_proportional_network_shares_one_scale():
    levels = np.linspace(100.0, 220.0, 30)
    totals = np.outer(levels, np.arange(1, 9))
    totals[18:, :4] = np.nan
    totals[:15, 4:] = np.nan
    indices, scales = _regional_vector(totals, np.arange(1990, 2020), list("ABCDEFGH"))
    available = np.isfinite(totals)
    np.testing.assert_allclose(np.outer(indices, scales)[available], totals[available])


def test_constant_reference_has_no_correlation(tmp_path):
    stations = tmp_path / "stations.csv"
    constant = [monthly_values((100 * scale,) * 12) for scale in (1, 2, 3, 4)]
    write_matrix(stations, [*constant, monthly_values(LEVELS)])
    summary, series = run(stations, tmp_path)
    assert {float(series["5", year]["reference_index"]) for year in range(1981, 1993)} == {1}
    assert summary["5"]["correlation"] == ""


def _negative(annual):
    annual[3, 0] = -12.0


def _shared_coordinates(annual):
    return [(-46, -23.1)] * 2


@pytest.mark.parametrize(
    "change, start_year, message",
    [
        (_negative, FIRST_YEAR, "nonnegative"),
        (_shared_coordinates, FIRST_YEAR, "share coordinate"),
        (None, 9990, "within 1 to 9999"),
    ],
)
def test_invalid_station_data_writes_no_report(tmp_path, change, start_year, message):
    stations = tmp_path / "stations.csv"
    annual = noisy_network(stations=6, years=12)
    coordinates = [(-46, -23 + station / 10) for station in range(1, 7)]
    moved = change(annual) if change else None
    if moved:
        coordinates[: len(moved)] = moved
    with stations.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        for (x, y), column in zip(coordinates, annual.T):
            writer.writerow([x, y, *monthly_values(column / 12)])
    output = tmp_path / "summary.csv"

    with pytest.raises(PreprocessingError, match=message):
        check_stations(stations, output, start_year=start_year)
    assert not output.exists()


def test_rainfall_beyond_the_float_range_writes_no_report(tmp_path):
    stations = tmp_path / "stations.csv"
    gauges = [monthly_values(scale * level for level in LEVELS) for scale in (1, 2, 3, 4)]
    write_matrix(stations, [*gauges, [1e308] * 144])
    output = tmp_path / "summary.csv"

    with pytest.raises(PreprocessingError, match="numerical range"):
        check_stations(stations, output, start_year=FIRST_YEAR)
    assert not output.exists()


def test_cumulative_sums_beyond_the_float_range_replace_no_report(tmp_path):
    stations = tmp_path / "stations.csv"
    # Each annual total fits a float, but twenty of them do not.
    write_matrix(stations, [[9e305] * 240 for _ in range(5)])
    summary, series = tmp_path / "summary.csv", tmp_path / "series.csv"
    summary.write_text("old\n", encoding="utf-8")
    series.write_text("old\n", encoding="utf-8")

    with pytest.raises(PreprocessingError, match="numerical range"):
        check_stations(stations, summary, series=series, start_year=FIRST_YEAR)
    assert summary.read_text(encoding="utf-8") == series.read_text(encoding="utf-8") == "old\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "series.csv",
        "stations.csv",
        "summary.csv",
    ]


@pytest.mark.parametrize(
    "options, message",
    [
        ({"start_month": 0}, "start year and start months"),
        ({"year_start_month": 13}, "start year and start months"),
        ({"min_months": 13}, "min_months"),
        ({"significance": 0.02}, "significance"),
        ({"delimiter": ""}, "delimiter"),
    ],
)
def test_python_call_validates_options_without_a_command_parser(tmp_path, options, message):
    output = tmp_path / "report.csv"
    with pytest.raises(PreprocessingError, match=message):
        check_stations(tmp_path / "stations.csv", output, start_year=2000, **options)
    assert not output.exists()
