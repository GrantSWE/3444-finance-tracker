from abc import ABC, abstractmethod
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class ChartBucket:
    label: str
    start: date
    end: date


class TrackingPeriodStrategy(ABC):
    period_name = ""

    @abstractmethod
    def date_range(self, reference_date: date) -> tuple[date, date]:
        """Return the inclusive reporting range containing reference_date."""

    @abstractmethod
    def chart_buckets(self, start: date, end: date) -> list[ChartBucket]:
        """Return non-overlapping, exhaustive buckets for the reporting range."""


class WeeklyStrategy(TrackingPeriodStrategy):
    period_name = "weekly"

    def date_range(self, reference_date):
        start = reference_date - timedelta(days=reference_date.weekday())
        return start, start + timedelta(days=6)

    def chart_buckets(self, start, end):
        return [ChartBucket((start + timedelta(days=i)).strftime("%a"), start + timedelta(days=i), start + timedelta(days=i)) for i in range(7)]


class BiweeklyStrategy(TrackingPeriodStrategy):
    period_name = "biweekly"

    def date_range(self, reference_date):
        # The current period always begins on the Monday of the current week.
        start = reference_date - timedelta(days=reference_date.weekday())
        return start, start + timedelta(days=13)

    def chart_buckets(self, start, end):
        return [
            ChartBucket("W1", start, start + timedelta(days=6)),
            ChartBucket("W2", start + timedelta(days=7), end),
        ]


class MonthlyStrategy(TrackingPeriodStrategy):
    period_name = "monthly"

    def date_range(self, reference_date):
        start = reference_date.replace(day=1)
        return start, reference_date.replace(day=monthrange(reference_date.year, reference_date.month)[1])

    def chart_buckets(self, start, end):
        buckets = []
        day = 1
        while day <= end.day:
            bucket_start = start.replace(day=day)
            bucket_end = min(start.replace(day=end.day), bucket_start + timedelta(days=6))
            buckets.append(ChartBucket(f"W{len(buckets) + 1}", bucket_start, bucket_end))
            day = bucket_end.day + 1
        return buckets


class QuarterlyStrategy(TrackingPeriodStrategy):
    period_name = "quarterly"

    def date_range(self, reference_date):
        start_month = ((reference_date.month - 1) // 3) * 3 + 1
        start = reference_date.replace(month=start_month, day=1)
        end_month = start_month + 2
        end = reference_date.replace(month=end_month, day=monthrange(reference_date.year, end_month)[1])
        return start, end

    def chart_buckets(self, start, end):
        buckets = []
        for offset in range(3):
            month = start.month + offset
            bucket_start = date(start.year + (month - 1) // 12, (month - 1) % 12 + 1, 1)
            last_day = monthrange(bucket_start.year, bucket_start.month)[1]
            bucket_end = date(bucket_start.year, bucket_start.month, last_day)
            buckets.append(ChartBucket(bucket_start.strftime("%b"), bucket_start, bucket_end))
        return buckets


class YearlyStrategy(TrackingPeriodStrategy):
    period_name = "yearly"

    def date_range(self, reference_date):
        return reference_date.replace(month=1, day=1), reference_date.replace(month=12, day=31)

    def chart_buckets(self, start, end):
        return [
            ChartBucket(date(start.year, month, 1).strftime("%b"), date(start.year, month, 1), date(start.year, month, monthrange(start.year, month)[1]))
            for month in range(1, 13)
        ]


STRATEGIES = {
    strategy.period_name: strategy
    for strategy in (WeeklyStrategy(), BiweeklyStrategy(), MonthlyStrategy(), QuarterlyStrategy(), YearlyStrategy())
}


def get_tracking_strategy(period):
    return STRATEGIES.get(period)
