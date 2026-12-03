import os
import tempfile
import unittest
from datetime import date, timedelta

import app as app_module
from strategies.tracking_periods import (
    BiweeklyStrategy,
    MonthlyStrategy,
    QuarterlyStrategy,
    WeeklyStrategy,
    YearlyStrategy,
    get_tracking_strategy,
)


class TrackingPeriodStrategyTests(unittest.TestCase):
    def test_registry_contains_all_periods(self):
        for period in ("weekly", "biweekly", "monthly", "quarterly", "yearly"):
            self.assertIsNotNone(get_tracking_strategy(period))

    def test_weekly_and_biweekly_ranges_are_monday_based(self):
        reference = date(2024, 1, 3)  # Wednesday
        self.assertEqual(WeeklyStrategy().date_range(reference), (date(2024, 1, 1), date(2024, 1, 7)))
        self.assertEqual(BiweeklyStrategy().date_range(reference), (date(2024, 1, 1), date(2024, 1, 14)))

    def test_calendar_boundaries_and_bucket_coverage(self):
        reference = date(2024, 2, 29)
        for strategy in (MonthlyStrategy(), QuarterlyStrategy(), YearlyStrategy()):
            start, end = strategy.date_range(reference)
            buckets = strategy.chart_buckets(start, end)
            self.assertEqual(buckets[0].start, start)
            self.assertEqual(buckets[-1].end, end)
            for previous, current in zip(buckets, buckets[1:]):
                self.assertEqual(previous.end + timedelta(days=1), current.start)


class SpendingSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        app_module.app.config.update(
            DATABASE=os.path.join(self.temp_directory.name, "test.db"),
            SECRET_KEY="test-secret-key",
            TESTING=True,
        )
        with app_module.app.app_context():
            app_module.init_db()
        self.client = app_module.app.test_client()
        self.client.post(
            "/register",
            data={"full_name": "Spending User", "email": "spending@example.com", "username": "spendinguser", "password": "ValidPassword1!"},
        )

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_summary_aggregates_expenses_and_excludes_income(self):
        self.client.post("/api/transactions", json={"title": "Expense", "amount": 25, "type": "expense", "category": "Food", "date": date.today().isoformat()})
        self.client.post("/api/transactions", json={"title": "Income", "amount": 100, "type": "income", "category": "Salary", "date": date.today().isoformat()})
        response = self.client.get("/api/spending/summary?period=weekly")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data["spending"]), 7)
        self.assertEqual(data["total_spending"], 25)
        self.assertEqual(sum(data["spending"]), data["total_spending"])

    def test_invalid_period_is_rejected(self):
        response = self.client.get("/api/spending/summary?period=daily")
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
