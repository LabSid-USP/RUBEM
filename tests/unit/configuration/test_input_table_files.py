import os
from pathlib import Path

import pytest

from rubem.configuration.input_table_files import TABLE_FIELDS, InputTableFiles


class TestInputTables:
    @pytest.mark.unit
    def test_input_table_files_exist(self, fs):
        fs.create_file("/path/to/rainy_days.csv", contents="42")
        fs.create_file("/path/to/a_i.csv", contents="42")
        fs.create_file("/path/to/a_o.csv", contents="42")
        fs.create_file("/path/to/a_s.csv", contents="42")
        fs.create_file("/path/to/a_v.csv", contents="42")
        fs.create_file("/path/to/manning.csv", contents="42")
        fs.create_file("/path/to/bulk_density.csv", contents="42")
        fs.create_file("/path/to/k_sat.csv", contents="42")
        fs.create_file("/path/to/t_fcap.csv", contents="42")
        fs.create_file("/path/to/t_sat.csv", contents="42")
        fs.create_file("/path/to/t_wp.csv", contents="42")
        fs.create_file("/path/to/rootzone_depth.csv", contents="42")
        fs.create_file("/path/to/kc_min.csv", contents="42")
        fs.create_file("/path/to/kc_max.csv", contents="42")
        input_tables = InputTableFiles(
            rainy_days="/path/to/rainy_days.csv",
            a_i="/path/to/a_i.csv",
            a_o="/path/to/a_o.csv",
            a_s="/path/to/a_s.csv",
            a_v="/path/to/a_v.csv",
            manning="/path/to/manning.csv",
            bulk_density="/path/to/bulk_density.csv",
            k_sat="/path/to/k_sat.csv",
            t_fcap="/path/to/t_fcap.csv",
            t_sat="/path/to/t_sat.csv",
            t_wp="/path/to/t_wp.csv",
            rootzone_depth="/path/to/rootzone_depth.csv",
            kc_min="/path/to/kc_min.csv",
            kc_max="/path/to/kc_max.csv",
            validate_input=True,
        )

        assert os.path.isfile(input_tables.rainy_days)
        assert os.path.isfile(input_tables.a_i)
        assert os.path.isfile(input_tables.a_o)
        assert os.path.isfile(input_tables.a_s)
        assert os.path.isfile(input_tables.a_v)
        assert os.path.isfile(input_tables.manning)
        assert os.path.isfile(input_tables.bulk_density)
        assert os.path.isfile(input_tables.k_sat)
        assert os.path.isfile(input_tables.t_fcap)
        assert os.path.isfile(input_tables.t_sat)
        assert os.path.isfile(input_tables.t_wp)
        assert os.path.isfile(input_tables.rootzone_depth)
        assert os.path.isfile(input_tables.kc_min)
        assert os.path.isfile(input_tables.kc_max)

    @pytest.mark.unit
    def test_input_table_files_empty(self, fs):
        fs.create_file("/path/to/rainy_days.csv")
        fs.create_file("/path/to/a_i.csv")
        fs.create_file("/path/to/a_o.csv")
        fs.create_file("/path/to/a_s.csv")
        fs.create_file("/path/to/a_v.csv")
        fs.create_file("/path/to/manning.csv")
        fs.create_file("/path/to/bulk_density.csv")
        fs.create_file("/path/to/k_sat.csv")
        fs.create_file("/path/to/t_fcap.csv")
        fs.create_file("/path/to/t_sat.csv")
        fs.create_file("/path/to/t_wp.csv")
        fs.create_file("/path/to/rootzone_depth.csv")
        fs.create_file("/path/to/kc_min.csv")
        fs.create_file("/path/to/kc_max.csv")
        with pytest.raises(Exception):
            _ = InputTableFiles(
                rainy_days="/path/to/rainy_days.csv",
                a_i="/path/to/a_i.csv",
                a_o="/path/to/a_o.csv",
                a_s="/path/to/a_s.csv",
                a_v="/path/to/a_v.csv",
                manning="/path/to/manning.csv",
                bulk_density="/path/to/bulk_density.csv",
                k_sat="/path/to/k_sat.csv",
                t_fcap="/path/to/t_fcap.csv",
                t_sat="/path/to/t_sat.csv",
                t_wp="/path/to/t_wp.csv",
                rootzone_depth="/path/to/rootzone_depth.csv",
                kc_min="/path/to/kc_min.csv",
                kc_max="/path/to/kc_max.csv",
                validate_input=True,
            )


def required_tables(fs):
    """Create the required tables on the fake filesystem and return their paths."""
    paths = {name: f"/path/to/{name}.csv" for name in TABLE_FIELDS}
    for path in paths.values():
        fs.create_file(path, contents="42")
    return paths


class TestLeafAreaIndexMaxTable:
    """``lai_max`` is optional: an empty setting means not specified."""

    @pytest.mark.unit
    @pytest.mark.parametrize("value", [None, "", b""])
    def test_an_empty_setting_means_not_specified(self, fs, value):
        tables = InputTableFiles(**required_tables(fs), lai_max=value)

        assert tables.lai_max is None
        assert "Max. Leaf Area Index (LAI_max): Not specified." in str(tables)

    @pytest.mark.unit
    @pytest.mark.parametrize("value", [Path("/path/to/lai_max.txt"), "/path/to/./lai_max.txt"])
    def test_the_path_is_normalised_like_the_other_tables(self, fs, value):
        fs.create_file("/path/to/lai_max.txt", contents="1 12.0")

        tables = InputTableFiles(**required_tables(fs), lai_max=value)

        assert tables.lai_max == str(Path("/path/to/lai_max.txt"))
        assert f"Max. Leaf Area Index (LAI_max): {tables.lai_max}" in str(tables)

    @pytest.mark.unit
    def test_a_missing_table_is_refused(self, fs):
        with pytest.raises(FileNotFoundError, match="lai_max"):
            InputTableFiles(**required_tables(fs), lai_max="/path/to/lai_max.txt")

    @pytest.mark.unit
    def test_an_empty_table_is_refused(self, fs):
        fs.create_file("/path/to/lai_max.txt")

        with pytest.raises(ValueError, match="Empty input lookuptable file"):
            InputTableFiles(**required_tables(fs), lai_max="/path/to/lai_max.txt")

    @pytest.mark.unit
    def test_skipping_validation_accepts_a_missing_table(self, fs):
        tables = InputTableFiles(
            **required_tables(fs), lai_max="/path/to/lai_max.txt", validate_input=False
        )

        assert tables.lai_max == str(Path("/path/to/lai_max.txt"))

    @pytest.mark.unit
    def test_an_empty_required_table_is_still_refused(self, fs):
        """The optional table must not loosen the required ones."""
        with pytest.raises(FileNotFoundError):
            InputTableFiles(**{**required_tables(fs), "a_i": ""})


class TestRainyDaysTable:
    """In daily mode the rainy days table may be absent (None)."""

    @pytest.mark.unit
    def test_an_empty_path_is_absent(self, fs):
        """An empty path is absent, as for lai_max, and not the working directory."""
        tables = InputTableFiles(**{**required_tables(fs), "rainy_days": ""})

        assert tables.rainy_days is None

    @pytest.mark.unit
    def test_an_absent_table_is_accepted_and_shown_as_not_specified(self, fs):
        paths = required_tables(fs)
        del paths["rainy_days"]

        tables = InputTableFiles(**paths)

        assert tables.rainy_days is None
        assert "Rainy Days: Not specified." in str(tables)

    @pytest.mark.unit
    def test_a_given_file_must_still_exist(self, fs):
        paths = required_tables(fs)

        with pytest.raises(FileNotFoundError):
            InputTableFiles(**{**paths, "rainy_days": "/path/to/absent.txt"})
