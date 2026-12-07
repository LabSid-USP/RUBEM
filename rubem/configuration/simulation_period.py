import logging
from calendar import monthrange
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Self

from dateutil.relativedelta import relativedelta
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field, model_validator

DATE_FORMAT = "%d/%m/%Y"
SECONDS_PER_DAY = 24 * 3600

logger = logging.getLogger(__name__)


class TimeStep(StrEnum):
    """Length of the simulation time step.

    ``monthly`` is the historical RUBEM step and the default: one step per calendar
    month, and the day of the period dates is ignored. ``daily`` is one step per
    calendar day, and the day of the dates counts.
    """

    MONTHLY = "monthly"
    DAILY = "daily"


class SimulationPeriod(BaseModel):
    """Period of time covered by a simulation, in monthly or daily steps.

    :param start: The start date of the simulation period (also accepted as ``start_date``).
    :type start: Union[date, datetime]

    :param end: The end date of the simulation period (also accepted as ``end_date``): the
        last simulated month in monthly mode, the last simulated day in daily mode.
    :type end: Union[date, datetime]

    :param alignment: The date the step numbering is aligned to. If not provided, the start date is used.
    :type alignment: Optional[Union[date, datetime]]

    :param time_step: The length of the step, monthly (default) or daily.
    :type time_step: TimeStep

    :raises ValueError: If the start date is not before the end date, or the alignment date is after the start date.
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", validate_by_name=True, validate_by_alias=True
    )

    start_date: date | datetime = Field(validation_alias=AliasChoices("start", "start_date"))
    end_date: date | datetime = Field(validation_alias=AliasChoices("end", "end_date"))
    alignment: date | datetime | None = None
    time_step: TimeStep = TimeStep.MONTHLY

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        # A daily simulation covers at least 2 days: start and end are compared
        # by calendar day, so two hours of the same day do not pass for a
        # one-step period.
        if self.is_daily and self.start_date.toordinal() >= self.end_date.toordinal():
            logger.error(
                "A daily simulation needs at least 2 days: start date (%s) must be before "
                "end date (%s).",
                self.start_date.strftime(DATE_FORMAT),
                self.end_date.strftime(DATE_FORMAT),
            )
            raise ValueError(
                "A daily simulation needs at least 2 days: start date "
                f"({self.start_date.strftime(DATE_FORMAT)}) must be before end date "
                f"({self.end_date.strftime(DATE_FORMAT)})."
            )
        if self.start_date >= self.end_date:
            logger.error(
                "Start date (%s) must be before end date (%s).",
                self.start_date.strftime(DATE_FORMAT),
                self.end_date.strftime(DATE_FORMAT),
            )
            raise ValueError(
                f"Start date ({self.start_date.strftime(DATE_FORMAT)}) must be before "
                f"end date ({self.end_date.strftime(DATE_FORMAT)})."
            )
        if self.alignment is None:
            logger.info("No alignment date provided. Using start date as alignment.")
        elif self.alignment > self.start_date:
            logger.error(
                "Alignment date (%s) is after start date (%s).",
                self.alignment.strftime(DATE_FORMAT),
                self.start_date.strftime(DATE_FORMAT),
            )
            raise ValueError(
                f"Alignment date ({self.alignment.strftime(DATE_FORMAT)}) must be before "
                f"start date ({self.start_date.strftime(DATE_FORMAT)})."
            )
        return self

    @property
    def _alignment_date(self) -> date | datetime:
        return self.alignment if self.alignment is not None else self.start_date

    @property
    def is_daily(self) -> bool:
        """Whether the time step is daily."""
        return self.time_step is TimeStep.DAILY

    def _step_of(self, day: date | datetime) -> int:
        """Number of the step that contains ``day``; step 1 contains the alignment date.

        Monthly mode counts calendar months and ignores the day. Daily mode counts
        calendar days; ``toordinal`` works for both ``date`` and ``datetime`` and
        drops the time of day.
        """
        alignment = self._alignment_date
        if self.is_daily:
            return day.toordinal() - alignment.toordinal() + 1
        return (day.year - alignment.year) * 12 + (day.month - alignment.month) + 1

    @computed_field  # type: ignore[prop-decorator]
    @property
    def first_step(self) -> int:
        """Number of the first simulated step, counted from the alignment date."""
        return self._step_of(self.start_date)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def last_step(self) -> int:
        """Number of the last simulated step, counted from the alignment date."""
        return self._step_of(self.end_date)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_steps(self) -> int:
        """Number of simulated steps."""
        return self.last_step - self.first_step + 1

    def date_of_step(self, step: int) -> date | datetime:
        """The date of ``step`` within the simulation.

        Counted from the start date: the first simulated step is the start date
        itself, and each following step adds one month (monthly, keeping the day
        of the start date, as before) or one day (daily). The dynamic model uses
        this date for the month of the rainy days table and for the length of the
        step in seconds.
        """
        offset = step - self.first_step
        if self.is_daily:
            return self.start_date + timedelta(days=offset)
        return self.start_date + relativedelta(months=offset)

    def seconds_in_step(self, day: date | datetime) -> int:
        """Length in seconds of the step that contains ``day`` (denominator of S35).

        Monthly: the days of the calendar month of ``day`` (28 to 31, leap years
        included) times 86 400 s, as before. Daily: 86 400 s.
        """
        if self.is_daily:
            return SECONDS_PER_DAY
        return monthrange(day.year, day.month)[1] * SECONDS_PER_DAY

    @property
    def step_label_format(self) -> str:
        """``strftime`` format of the step date in the progress messages."""
        return "%d/%b/%Y" if self.is_daily else "%b/%Y"

    def __str__(self) -> str:
        # The monthly text stays as it was; only the daily mode gets a suffix.
        suffix = " (daily)" if self.is_daily else ""
        return f"{self.start_date} to {self.end_date}{suffix}"
