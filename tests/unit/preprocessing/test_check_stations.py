import csv

import numpy as np
import pytest

from rubem.preprocessing._io import PreprocessingError
from rubem.preprocessing.station_consistency import _regional_vector, check_stations

pytestmark = pytest.mark.unit

REPORT_COLUMNS = {
    "station",
    "year",
    "months",
    "annual_total",
    "regional_index",
    "coefficient",
    "correlation",
    "ratio",
    "cumulative_observed",
    "cumulative_expected",
    "flagged",
}
MONTHLY_RAINFALL = (10, 20, 30, 40, 10, 20)


def monthly_values(yearly_levels):
    return [level for level in yearly_levels for _ in range(12)]


def write_matrix(path, station_values):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        for station, values in enumerate(station_values, start=1):
            writer.writerow([-46, -23 + station / 10, *values])


def read_report(stations, report, **options):
    assert check_stations(stations, report, start_year=2000, **options) == report
    with report.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert REPORT_COLUMNS <= set(reader.fieldnames or [])
        rows = list(reader)
    by_station_year = {(row["station"], int(row["year"])): row for row in rows}
    assert len(by_station_year) == len(rows)
    return by_station_year


def flagged(row):
    value = row["flagged"].lower()
    assert value in {"true", "false", "1", "0"}
    return value in {"true", "1"}


def test_proportional_stations_match_the_regional_vector(tmp_path):
    stations = tmp_path / "stations.csv"
    scales = (1, 2, 3, 4)
    write_matrix(
        stations, [monthly_values(scale * level for level in MONTHLY_RAINFALL) for scale in scales]
    )

    rows = read_report(stations, tmp_path / "report.csv")

    assert set(rows) == {(str(station), year) for station in scales for year in range(2000, 2006)}
    for station in scales:
        cumulative = 0
        for year, level in enumerate(MONTHLY_RAINFALL, start=2000):
            row = rows[str(station), year]
            total = 12 * level * station
            cumulative += total
            assert int(row["months"]) == 12
            assert float(row["annual_total"]) == pytest.approx(total)
            assert float(row["coefficient"]) * float(row["regional_index"]) == pytest.approx(total)
            assert float(row["correlation"]) == pytest.approx(1)
            assert float(row["ratio"]) == pytest.approx(1)
            assert float(row["cumulative_observed"]) == pytest.approx(cumulative)
            assert float(row["cumulative_expected"]) == pytest.approx(cumulative)
            assert not flagged(row)


def test_flags_start_at_the_gauge_step_change(tmp_path):
    stations = tmp_path / "stations.csv"
    stable = [monthly_values(scale * level for level in MONTHLY_RAINFALL) for scale in (1, 2, 3, 4)]
    shifted = monthly_values((*MONTHLY_RAINFALL[:4], 17, 34))
    write_matrix(stations, [*stable, shifted])

    rows = read_report(stations, tmp_path / "report.csv")

    assert {key for key, row in rows.items() if flagged(row)} == {("5", 2004), ("5", 2005)}
    assert all(float(rows["5", year]["ratio"]) > 1.2 for year in (2004, 2005))

    wider_band = read_report(stations, tmp_path / "wide.csv", ratio_min=0.5, ratio_max=2)
    assert not any(flagged(row) for row in wider_band.values())


@pytest.mark.parametrize("option,excluding_limit", [("ratio_min", 1.01), ("ratio_max", 0.99)])
def test_ratio_limits_include_the_boundary(tmp_path, option, excluding_limit):
    stations = tmp_path / "stations.csv"
    write_matrix(stations, [monthly_values((8, 16, 24, 24, 16, 8))] * 4)

    rows = read_report(stations, tmp_path / "report.csv", **{option: 1})

    assert len(rows) == 24
    assert all(float(row["ratio"]) == pytest.approx(1) for row in rows.values())
    assert not any(flagged(row) for row in rows.values())

    excluded = read_report(stations, tmp_path / "excluded.csv", **{option: excluding_limit})
    assert excluded.keys() == rows.keys()
    assert all(flagged(row) for row in excluded.values())


def test_missing_year_does_not_advance_either_double_mass_axis(tmp_path):
    stations = tmp_path / "stations.csv"
    with stations.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["step", "id", "x", "y", "value"])
        for step, value in enumerate(monthly_values(MONTHLY_RAINFALL), start=1):
            for scale, station in enumerate(("A", "B", "C", "D"), start=1):
                if station != "D" or not 25 <= step <= 36:
                    writer.writerow([step, station, -46, -23 + scale / 10, scale * value])

    rows = read_report(stations, tmp_path / "report.csv", stations_format="long")

    assert len(rows) == 24
    missing = rows["D", 2002]
    assert int(missing["months"]) == 0
    for column in (
        "annual_total",
        "ratio",
        "cumulative_observed",
        "cumulative_expected",
        "flagged",
    ):
        assert missing[column] == ""
    assert float(rows["A", 2002]["annual_total"]) == pytest.approx(360)
    assert float(rows["A", 2002]["cumulative_expected"]) == pytest.approx(720)
    for year, cumulative in [(2001, 1440), (2003, 3360), (2005, 4800)]:
        row = rows["D", year]
        assert float(row["cumulative_observed"]) == pytest.approx(cumulative)
        assert float(row["cumulative_expected"]) == pytest.approx(cumulative)


def test_hydrological_year_starts_in_october_and_uses_start_year_label(tmp_path):
    stations = tmp_path / "stations.csv"
    write_matrix(stations, [[scale * value for value in range(1, 73)] for scale in (1, 2, 3, 4)])

    rows = read_report(
        stations,
        tmp_path / "report.csv",
        start_month=9,
        year_start_month=10,
        min_months=11,
    )

    assert int(rows["1", 1999]["months"]) == 1
    assert rows["1", 1999]["annual_total"] == ""
    for year, first_step in enumerate((2, 14, 26, 38, 50), start=2000):
        row = rows["1", year]
        assert int(row["months"]) == 12
        assert float(row["annual_total"]) == pytest.approx(sum(range(first_step, first_step + 12)))
    assert int(rows["1", 2005]["months"]) == 11
    assert float(rows["1", 2005]["annual_total"]) == pytest.approx(sum(range(62, 73)))


def test_constant_station_has_blank_correlation(tmp_path):
    stations = tmp_path / "stations.csv"
    variable = [monthly_values(scale * level for level in MONTHLY_RAINFALL) for scale in (1, 2, 3)]
    write_matrix(stations, [*variable, monthly_values((10,) * 6)])

    rows = read_report(stations, tmp_path / "report.csv")

    for year in range(2000, 2006):
        assert rows["4", year]["correlation"] == ""
        assert float(rows["4", year]["ratio"]) > 0
        assert float(rows["1", year]["correlation"]) > 0.9


def test_report_cannot_overwrite_station_input(tmp_path):
    stations = tmp_path / "stations.csv"
    write_matrix(stations, [monthly_values(MONTHLY_RAINFALL)] * 4)
    original = stations.read_bytes()

    with pytest.raises(PreprocessingError, match="different files"):
        check_stations(stations, stations, start_year=2000)
    assert stations.read_bytes() == original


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


def test_both_axes_need_enough_observations_for_the_mode():
    with pytest.raises(PreprocessingError, match="four stations"):
        _regional_vector(np.ones((6, 3)), np.arange(6), list("ABC"))
    with pytest.raises(PreprocessingError, match="three observations"):
        _regional_vector(np.ones((2, 4)), np.arange(2), list("ABCD"))


def test_uniformly_dry_year_and_local_zero_are_observations(tmp_path):
    stations = tmp_path / "stations.csv"
    levels = [10, 11, 0, 9, 12, 10]
    values = [monthly_values(levels) for _ in range(5)]
    values[-1][-12:] = [0] * 12
    write_matrix(stations, values)
    rows = read_report(stations, tmp_path / "report.csv")
    dry = rows["5", 2002]
    assert float(dry["annual_total"]) == float(dry["regional_index"]) == 0
    assert dry["ratio"] == dry["flagged"] == ""
    assert float(dry["cumulative_observed"]) == float(rows["5", 2001]["cumulative_observed"])
    local = rows["5", 2005]
    assert float(local["ratio"]) == 0 and flagged(local)


def test_staggered_proportional_network_shares_one_scale():
    levels = np.linspace(100.0, 220.0, 30)
    totals = np.outer(levels, np.arange(1, 9))
    totals[18:, :4] = np.nan
    totals[:15, 4:] = np.nan
    indices, scales = _regional_vector(totals, np.arange(1990, 2020), list("ABCDEFGH"))
    available = np.isfinite(totals)
    np.testing.assert_allclose(np.outer(indices, scales)[available], totals[available])


def test_constant_regional_index_has_no_correlation(tmp_path):
    stations = tmp_path / "stations.csv"
    levels = [800, 900, 1000, 1100]
    write_matrix(stations, [monthly_values(levels[i:] + levels[:i]) for i in range(4)])
    rows = read_report(stations, tmp_path / "report.csv")
    assert all(row["correlation"] == "" for row in rows.values())


def test_staggered_constant_regional_index_has_no_correlation(tmp_path):
    stations = tmp_path / "stations.csv"
    levels = [800, 900, 1000, 1100, 1000, None]
    values = []
    for station in range(6):
        rotated = [levels[(station - year) % 6] for year in range(6)]
        values.append(monthly_values(None if x is None else (station + 1) * x for x in rotated))
    write_matrix(stations, values)
    rows = read_report(stations, tmp_path / "report.csv")
    assert all(row["correlation"] == "" for row in rows.values())


@pytest.mark.parametrize(
    "options, message",
    [
        ({"start_month": 0}, "start year and start months"),
        ({"year_start_month": 13}, "start year and start months"),
        ({"min_months": 13}, "min_months"),
        ({"ratio_min": 1.5, "ratio_max": 1.2}, "Ratio bounds"),
        ({"ratio_max": float("inf")}, "Ratio bounds"),
        ({"delimiter": ""}, "delimiter"),
    ],
)
def test_python_call_validates_options_without_a_command_parser(tmp_path, options, message):
    output = tmp_path / "report.csv"
    with pytest.raises(PreprocessingError, match=message):
        check_stations(tmp_path / "stations.csv", output, start_year=2000, **options)
    assert not output.exists()
