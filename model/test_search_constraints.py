"""Check catalog constraints independently of the trained model scores."""

from types import SimpleNamespace
import unittest

import numpy as np

from service import CatalogProduct, RankRequest, Ranker


def rank(query, products, similarity=0.9):
    ranker = Ranker.__new__(Ranker)
    ranker.threshold = 0
    ranker.encoder = SimpleNamespace(encode=lambda texts, prefix: np.ones((len(texts), 1)))
    ranker.catalog_vectors = lambda texts: np.full((len(texts), 1), similarity)
    ranker.model = SimpleNamespace(predict=lambda matrix, num_threads: np.arange(len(matrix), 0, -1))
    return ranker.rank(RankRequest(query=query, products=products))


class SearchConstraintsTests(unittest.TestCase):
    def test_product_in_purpose_clause_does_not_restrict_product_type(self):
        items = [CatalogProduct(id=1, name="Gentle Cloud Cleanser", type="cleanser"),
                 CatalogProduct(id=2, name="Daily Glow Sunscreen SPF 30", type="sunscreen")]
        result = rank("something to wash off sunscreen and makeup", items)
        self.assertEqual(result[0], 1)

    def test_numeric_spf_requires_matching_product_label(self):
        items = [CatalogProduct(id=1, name="Daily Glow Sunscreen SPF 30", type="sunscreen"),
                 CatalogProduct(id=2, name="Mineral Sunscreen SPF 50", type="sunscreen")]
        self.assertEqual(rank("water resistant SPF 100 sunscreen", items), [])
        self.assertEqual(rank("sunscreen with SPF50", items), [2])
        self.assertEqual(rank("at least SPF 30 sunscreen", items), [1, 2])
        self.assertEqual(rank("SPF50", items, similarity=0.0), [2])

    def test_dry_shampoo_requires_that_product_form(self):
        regular = CatalogProduct(id=1, name="Argan Repair Shampoo", type="shampoo")
        dry = CatalogProduct(id=2, name="Volumizing Dry Shampoo", type="shampoo")
        self.assertEqual(rank("dry shampoo for fine hair", [regular]), [])
        self.assertEqual(rank("dry shampoo for fine hair", [regular, dry]), [2])


if __name__ == "__main__":
    unittest.main()
