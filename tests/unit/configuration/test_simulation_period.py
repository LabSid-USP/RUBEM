from datetime import date, datetime

import pytest
from pydantic import ValidationError

from rubem.configuration.simulation_period import SimulationPeriod, TimeStep


class TestSimulationPeriod:
    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, end",
        [
            (date(2024, 1, 1), date(2024, 1, 1)),
            (date(2024, 1, 1), date(2023, 12, 31)),
        ],
    )
    def test_simulation_period_constructor_bad_args(self, start, end):
        with pytest.raises(Exception):
            SimulationPeriod(start=start, end=end)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, end",
        [
            (date(2024, 1, 1), date(2024, 12, 31)),
            (date(2024, 1, 1), date(2024, 1, 2)),
        ],
    )
    def test_simulation_period_constructor_good_args(self, start, end):
        SimulationPeriod(start=start, end=end)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, end, first_step, last_step, total_steps",
        [
            (date(2024, 1, 1), date(2024, 3, 31), 1, 3, 3),
            (date(2024, 1, 1), date(2024, 12, 31), 1, 12, 12),
            (date(2020, 1, 1), date(2024, 12, 31), 1, 60, 60),
        ],
    )
    def test_simulation_period_step_calculation(
        self, start, end, first_step, last_step, total_steps
    ):
        sp = SimulationPeriod(start=start, end=end)
        assert sp.first_step == first_step
        assert sp.last_step == last_step
        assert sp.total_steps == total_steps

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, end, alignment, expected_first_step, expected_last_step, expected_total_steps",
        [
            (date(2024, 1, 1), date(2024, 3, 31), date(2024, 1, 1), 1, 3, 3),
            (date(2024, 1, 1), date(2024, 12, 31), date(2019, 1, 1), 61, 72, 12),
            (date(2020, 1, 1), date(2024, 12, 31), date(2020, 1, 1), 1, 60, 60),
            (date(2021, 1, 1), date(2024, 3, 31), date(2019, 1, 1), 25, 63, 39),
            (date(2022, 1, 1), date(2024, 12, 31), date(2019, 1, 1), 37, 72, 36),
            (date(2020, 1, 1), date(2024, 12, 31), date(2019, 1, 1), 13, 72, 60),
        ],
    )
    def test_simulation_period_alignment(
        self, start, end, alignment, expected_first_step, expected_last_step, expected_total_steps
    ):
        sp = SimulationPeriod(start=start, end=end, alignment=alignment)
        assert sp.first_step == expected_first_step
        assert sp.last_step == expected_last_step
        assert sp.total_steps == expected_total_steps

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, end, alignment",
        [
            (date(2024, 1, 1), date(2024, 3, 31), date(2024, 1, 2)),
            (date(2024, 1, 1), date(2024, 12, 31), date(2024, 12, 31)),
            (date(2020, 1, 1), date(2024, 12, 31), date(2025, 1, 1)),
        ],
    )
    def test_simulation_period_alignment_bad_args(self, start, end, alignment):
        with pytest.raises(Exception):
            SimulationPeriod(start=start, end=end, alignment=alignment)


class TestDailyTimeStep:
    @pytest.mark.unit
    def test_the_default_step_is_monthly_and_ignores_the_day(self):
        # 2000-01-01 and 2000-01-31 fall in the same monthly step.
        sp = SimulationPeriod(start=date(2000, 1, 31), end=date(2000, 3, 1))
        assert sp.time_step is TimeStep.MONTHLY
        assert not sp.is_daily
        assert (sp.first_step, sp.last_step, sp.total_steps) == (1, 3, 3)
        assert str(sp) == "2000-01-31 to 2000-03-01"

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, end, alignment, first_step, last_step, total_steps",
        [
            # The whole of January: 31 steps.
            (date(2000, 1, 1), date(2000, 1, 31), None, 1, 31, 31),
            # February of a leap year has 29 days.
            (date(2000, 2, 1), date(2000, 2, 29), None, 1, 29, 29),
            # A whole leap year: 366 steps.
            (date(2000, 1, 1), date(2000, 12, 31), None, 1, 366, 366),
            # The day counts: starting on the 31st is not starting on the 1st.
            (date(2000, 1, 31), date(2000, 2, 2), date(2000, 1, 1), 31, 33, 3),
            # Alignment one year earlier (1999 is not a leap year).
            (date(2000, 1, 1), date(2000, 1, 10), date(1999, 1, 1), 366, 375, 10),
        ],
    )
    def test_the_daily_step_counts_calendar_days(
        self, start, end, alignment, first_step, last_step, total_steps
    ):
        sp = SimulationPeriod(start=start, end=end, alignment=alignment, time_step="daily")
        assert sp.is_daily
        assert (sp.first_step, sp.last_step, sp.total_steps) == (
            first_step,
            last_step,
            total_steps,
        )

    @pytest.mark.unit
    def test_the_text_marks_the_daily_step(self):
        sp = SimulationPeriod(start=date(2000, 1, 1), end=date(2000, 1, 2), time_step="daily")
        assert str(sp) == "2000-01-01 to 2000-01-02 (daily)"

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, step, expected",
        [
            (date(2000, 1, 15), 1, date(2000, 1, 15)),
            (date(2000, 1, 15), 2, date(2000, 2, 15)),
            # Monthly adds months to the start and clips at the end of the month, as before.
            (date(2000, 1, 31), 2, date(2000, 2, 29)),
            (date(2000, 1, 1), 13, date(2001, 1, 1)),
        ],
    )
    def test_the_date_of_a_monthly_step(self, start, step, expected):
        sp = SimulationPeriod(start=start, end=date(2001, 12, 1))
        assert sp.date_of_step(step) == expected
        assert sp.step_label_format == "%b/%Y"

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "step, expected",
        [(1, date(2000, 2, 28)), (2, date(2000, 2, 29)), (3, date(2000, 3, 1))],
    )
    def test_the_date_of_a_daily_step(self, step, expected):
        sp = SimulationPeriod(start=date(2000, 2, 28), end=date(2000, 3, 1), time_step="daily")
        assert sp.date_of_step(step) == expected
        assert sp.step_label_format == "%d/%b/%Y"

    @pytest.mark.unit
    def test_the_step_date_counts_from_the_first_simulated_step(self):
        sp = SimulationPeriod(
            start=date(2000, 1, 10),
            end=date(2000, 1, 12),
            alignment=date(2000, 1, 1),
            time_step="daily",
        )
        assert sp.first_step == 10
        assert sp.date_of_step(10) == date(2000, 1, 10)
        assert sp.date_of_step(12) == date(2000, 1, 12)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "day, days",
        [
            (date(2000, 1, 15), 31),
            (date(2000, 2, 1), 29),
            (date(2001, 2, 1), 28),
            (date(2000, 4, 30), 30),
        ],
    )
    def test_monthly_step_seconds_are_the_days_of_the_month(self, day, days):
        sp = SimulationPeriod(start=date(2000, 1, 1), end=date(2001, 12, 1))
        assert sp.seconds_in_step(day) == days * 86400

    @pytest.mark.unit
    @pytest.mark.parametrize("day", [date(2000, 1, 31), date(2000, 2, 29), date(2001, 2, 28)])
    def test_daily_step_seconds_are_one_day(self, day):
        sp = SimulationPeriod(start=date(2000, 1, 1), end=date(2001, 12, 31), time_step="daily")
        assert sp.seconds_in_step(day) == 86400

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "start, end",
        [
            (date(2000, 1, 1), date(2000, 1, 1)),
            (datetime(2000, 1, 1, 0), datetime(2000, 1, 1, 18)),
        ],
        ids=["same_day", "hours_of_the_same_day"],
    )
    def test_a_daily_period_needs_at_least_2_days(self, start, end):
        with pytest.raises(ValidationError, match="daily simulation needs at least 2 days"):
            SimulationPeriod(start=start, end=end, time_step="daily")

    @pytest.mark.unit
    def test_two_days_are_a_valid_daily_period(self):
        sp = SimulationPeriod(start=date(2000, 1, 1), end=date(2000, 1, 2), time_step="daily")

        assert (sp.first_step, sp.last_step) == (1, 2)

    @pytest.mark.unit
    def test_an_unknown_time_step_is_refused(self):
        with pytest.raises(ValidationError, match="time_step"):
            SimulationPeriod(start=date(2000, 1, 1), end=date(2000, 1, 2), time_step="weekly")
