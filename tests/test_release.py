import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import release  # noqa: E402

SLUGGER = {"prefix": "slugger", "files": []}


def artifact(name):
    return {"name": name, "id": name}


class BetaBuildsTest(unittest.TestCase):
    def test_is_beta(self):
        self.assertTrue(release.is_beta("slugger-0.2.0-57-beta-android", "slugger"))
        self.assertFalse(release.is_beta("slugger-0.2.0-57-android", "slugger"))
        self.assertFalse(release.is_beta("slugger-0.2.0-57-android-dev", "slugger"))

    def test_plan_takes_only_files_of_its_kind(self):
        run = {}
        files = [artifact("slugger-0.2.0-57-beta-android"), artifact("slugger-0.2.0-57-beta-linux-x64")]
        self.assertEqual(release.plan(SLUGGER, run, files), (None, None, []))
        version, build, wanted = release.plan(SLUGGER, run, files, beta=True)
        self.assertEqual((version, build, len(wanted)), ("0.2.0", 57, 2))

    def test_beta_feed_is_its_own(self):
        self.assertTrue(release.feed_path("site", "slugger", True).endswith("update-feed-beta.json"))
        self.assertTrue(release.feed_path("site", "slugger").endswith("update-feed.json"))


if __name__ == "__main__":
    unittest.main()
