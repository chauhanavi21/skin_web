"""Check temporal separation and handling of incomplete future windows."""

import unittest

from .features import FEATURES, build_features, database, training_rows


def history(db):
    db.execute("""
        CREATE TEMP TABLE history AS
        SELECT '001' AS store_id, 'sku' AS product_id, DATE '2025-01-01' + i::INTEGER AS dt,
               i + 1 AS sale_amount, 0 AS stockout_hours
        FROM range(98) AS rows(i)
    """)


class ForecastFeaturesTests(unittest.TestCase):
    def test_past_only_features_and_separated_folds(self):
        with database(1) as db:
            history(db)
            build_features(db)
            matrix, target, folds = training_rows(db, 7)

        current = matrix[folds == 2, FEATURES.index("current_sales")]
        recent = matrix[folds == 2, FEATURES.index("in_stock_7_avg")]
        self.assertEqual(current.tolist(), [91.0])
        self.assertEqual(recent.tolist(), [88.0])
        self.assertEqual(target[folds == 2].tolist(), [sum(range(92, 99))])
        self.assertEqual(target[folds == 1].tolist(), [sum(range(85, 92))])
        self.assertEqual(max(target[folds == 0]), sum(range(78, 85)))

    def test_missing_and_stockout_days_exclude_holdout_label(self):
        for change in (
            "DELETE FROM history WHERE sale_amount = 95",
            "UPDATE history SET stockout_hours = 1 WHERE sale_amount = 95",
        ):
            with self.subTest(change=change), database(1) as db:
                history(db)
                db.execute(change)
                build_features(db)
                _, _, folds = training_rows(db, 7)
                self.assertEqual(int((folds == 2).sum()), 0)
                self.assertEqual(int((folds == 1).sum()), 1)


if __name__ == "__main__":
    unittest.main()
