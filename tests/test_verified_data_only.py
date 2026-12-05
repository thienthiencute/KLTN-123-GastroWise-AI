"""
M13.3 — Recommendations must only use verified, publicly visible restaurants.

Closed, pending, quarantined (requiresManualReview) and admin-rejected
restaurants are excluded both in the MongoDB query and again in Python.
"""

import unittest
from unittest.mock import MagicMock, patch

from app.core.recommender import recommend_hybrid, recommend_restaurants
from app.db import mongo as mongo_mod
from app.schemas.recommendation import HybridRecommendRequest, RecommendRequest


def _doc(doc_id, name, **extra):
    base = {
        "_id": doc_id,
        "tenQuan": name,
        "diaChi": f"{doc_id} Lê Lợi, Quận 1, TP.HCM",
        "diemTrungBinh": 4.5,
        "ratingScale": "5_point",
        "giaCa": "60.000đ",
        "tags": "Phở, Món Việt",
        "location": {"type": "Point", "coordinates": [106.7011, 10.7755]},
    }
    base.update(extra)
    return base


VISIBLE = [
    _doc("open1", "Phở Thìn", status="open"),
    _doc("legacy1", "Phở Lý Quốc Sư"),  # legacy document without a status
    _doc("approved1", "Phở Hòa", status="open", reviewStatus="approved"),
]
HIDDEN = [
    _doc("closed1", "Phở Đóng Cửa", status="closed"),
    _doc("pending1", "Phở Chờ Duyệt", status="pending", requiresManualReview=True),
    _doc("quarantine1", "Phở Cách Ly", status="open", requiresManualReview=True),
    _doc("rejected1", "Phở Bị Từ Chối", status="closed", reviewStatus="rejected"),
    _doc("rejected_open", "Phở Từ Chối Mở", status="open", reviewStatus="rejected"),
]
HIDDEN_IDS = {d["_id"] for d in HIDDEN}


class TestVisibilityRule(unittest.TestCase):
    def test_query_matches_core_public_filter(self):
        self.assertEqual(
            mongo_mod.PUBLIC_RESTAURANT_QUERY,
            {
                "status": {"$in": ["open", None]},
                "requiresManualReview": {"$ne": True},
                "reviewStatus": {"$ne": "rejected"},
            },
        )

    def test_predicate(self):
        for doc in VISIBLE:
            self.assertTrue(mongo_mod.is_publicly_visible_restaurant(doc), doc["_id"])
        for doc in HIDDEN:
            self.assertFalse(mongo_mod.is_publicly_visible_restaurant(doc), doc["_id"])

    def test_normalizer_skips_unverified_and_counts_them(self):
        df, summary = mongo_mod.normalize_and_validate_documents(VISIBLE + HIDDEN)
        self.assertEqual(set(df["id"]), {d["_id"] for d in VISIBLE})
        self.assertEqual(summary["unverified_skipped"], len(HIDDEN))
        self.assertEqual(summary["loaded_count"], len(VISIBLE))
        self.assertEqual(summary["rejected_count"], 0)


class TestLoaderAndRecommendations(unittest.TestCase):
    def setUp(self):
        mongo_mod.df = None
        mongo_mod.tfidf_vectorizer = None

    def tearDown(self):
        mongo_mod.df = None
        mongo_mod.tfidf_vectorizer = None

    def _load(self, returned_docs):
        mock_col = MagicMock()
        mock_col.find.return_value = returned_docs
        mock_db = MagicMock()
        mock_db.__getitem__.return_value = mock_col
        mock_client = MagicMock()
        mock_client.admin.command.return_value = {"ok": 1}
        mock_client.__getitem__.return_value = mock_db
        with patch.object(mongo_mod, "MONGO_URI", "mongodb://user:pw@mongo-test:27017/gastro_core_test"), \
             patch.object(mongo_mod, "MongoClient", return_value=mock_client):
            self.assertTrue(mongo_mod.load_dataset_from_mongo())
        return mock_col

    def test_loader_queries_with_visibility_filter(self):
        mock_col = self._load(VISIBLE)
        mock_col.find.assert_called_once_with(mongo_mod.PUBLIC_RESTAURANT_QUERY)

    def test_unverified_rows_never_reach_recommendations_even_if_query_returns_them(self):
        # Simulates a database/driver that ignored the filter.
        self._load(VISIBLE + HIDDEN)
        loaded_ids = set(mongo_mod.get_dataset()["id"])
        self.assertTrue(loaded_ids.isdisjoint(HIDDEN_IDS))

        rec = recommend_restaurants(RecommendRequest(query="phở", user_gps=[10.7769, 106.7009]))
        rec_ids = {item["id"] for item in rec["scores"]}
        self.assertTrue(rec_ids, "expected at least one recommendation")
        self.assertTrue(rec_ids.isdisjoint(HIDDEN_IDS))

        hyb = recommend_hybrid(HybridRecommendRequest(user_gps=[10.7769, 106.7009], limit=20))
        self.assertEqual(hyb.total, len(VISIBLE))
        self.assertTrue({item.id for item in hyb.items}.isdisjoint(HIDDEN_IDS))


if __name__ == "__main__":
    unittest.main()
