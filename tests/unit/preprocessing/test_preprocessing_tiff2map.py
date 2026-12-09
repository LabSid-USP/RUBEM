import logging
import os

import pytest
from osgeo import gdal


class TestTiff2PCRasterMapPreprocessing:
    @pytest.mark.unit
    def test_index_is_logged_and_the_pcraster_translation_is_unchanged(
        self, tmp_path, monkeypatch, capsys, caplog
    ):
        from rubem.preprocessing.tif2map import tif2map

        sources = [str(tmp_path / "a.tif"), str(tmp_path / "b.tif")]
        calls = []

        def translate(dest, source, format, outputType):
            calls.append((dest, source, format, outputType))
            return dest

        monkeypatch.setattr("rubem.preprocessing.tif2map.glob.glob", lambda pattern: sources)
        monkeypatch.setattr("rubem.preprocessing.tif2map.gdal.Translate", translate)
        start = os.getcwd()
        try:
            with caplog.at_level(logging.INFO, logger="rubem.preprocessing.tif2map"):
                result = tif2map(str(tmp_path))
        finally:
            os.chdir(start)

        assert capsys.readouterr().out == ""
        assert [record.message for record in caplog.records] == ["0", "1"]
        assert result == sources[-1][:-4] + ".map"
        assert calls == [
            (source[:-4] + ".map", source, "PCraster", gdal.GDT_Int32) for source in sources
        ]
