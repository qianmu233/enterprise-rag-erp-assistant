import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "retail"))
from prepare_manual_review import SCHEMA, aggregate, prepare


class ManualReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.folder = Path(cls.directory.name)
        prepare(cls.folder)
        cls.key = json.loads((cls.folder / "private/unblinding-key.json").read_text(encoding="utf-8"))

    def export_fixture(self):
        return {
            "schema": SCHEMA, "pack": self.key["pack"], "method": "manual", "reviewer": "SYNTHETIC-FIXTURE",
            "ratings": {
                rid: {"answer": "partial", "support": "none",
                      "facts": ["correct", *["missing"] * (meta["facts"] - 1)],
                      "reason": "Synthetic fixture, only for testing the score calculator."}
                for rid, meta in self.key["items"].items()
            },
        }

    def test_blind_html_contains_98_answers_without_strategy_metadata(self):
        html = (self.folder / "reviewer/retail-review.html").read_text(encoding="utf-8")
        _, _, json_body = html.partition('id="review-data">')
        public = json.loads(json_body.partition("</script>")[0])
        self.assertEqual(len(public["items"]), 98)
        self.assertEqual({entry["id"] for entry in public["items"]}, self.key["items"].keys())
        for entry in public["items"]:
            self.assertFalse(entry.keys() & {"strategy", "case", "rating", "latency_ms"})
            self.assertTrue(entry["question"] and entry["answer"] and entry["facts"])
            self.assertTrue(set(entry["expected"]).issubset(public["documents"]))

    def test_strict_metrics_preserve_manual_and_deterministic_denominators(self):
        result = aggregate(self.key, self.export_fixture())
        for scores in result["by_strategy"].values():
            self.assertEqual(scores["answer_correctness"]["counts"]["partial"], 49)
            self.assertEqual(scores["key_fact_accuracy"]["counts"]["correct"], 49)
            self.assertGreater(scores["key_fact_accuracy"]["denominator"], 49)
            self.assertEqual(scores["citation_support"]["rate"], 0)
            self.assertEqual(scores["by_kind"]["mixed"]["answer_correctness"]["denominator"], 13)
            combined = scores["combined_strict_correctness"]
            self.assertEqual((combined["human"], combined["deterministic"], combined["correct"]), (49, 67, 67))
            self.assertEqual(combined["rate"], 67 / 116)

    def test_rejects_incomplete_wrong_pack_or_unexplained_deduction(self):
        export = self.export_fixture()
        export["pack"] = "different-pack"
        with self.assertRaisesRegex(ValueError, "different review packs"):
            aggregate(self.key, export)
        export = self.export_fixture()
        rid = next(iter(export["ratings"]))
        export["ratings"][rid]["reason"] = ""
        with self.assertRaisesRegex(ValueError, "explanation"):
            aggregate(self.key, export)
        del export["ratings"][rid]
        with self.assertRaisesRegex(ValueError, "97/98"):
            aggregate(self.key, export)
