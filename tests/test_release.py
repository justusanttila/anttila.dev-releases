import io
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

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


def zipped(**members):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name, text in members.items():
            z.writestr(name, text)
    return data.getvalue()


class DownloadTest(unittest.TestCase):
    APP = {
        "repo": "o/slugger",
        "prefix": "slugger",
        "files": [
            ["-android.apk", "android", "arm64-v8a", "apk"],
            ["-linux-x64.deb", "linux", "x86_64", "deb"],
            ["-linux-x64.tar.gz", "linux", "x86_64", "tar.gz"],
        ],
    }

    def download(self, stored):
        """The release files made from [stored] (artifact name to bytes), and
        the artifacts that were fetched."""
        fetched = []

        def gh(_, path, binary):
            fetched.append(path.split("/")[-2])
            return stored[fetched[-1]]

        with tempfile.TemporaryDirectory() as work, mock.patch.object(release, "gh", gh):
            files = release.download(self.APP, [artifact(n) for n in stored], "0.2.0", work)
            read = {}
            for path in files:
                with open(path, "rb") as f:
                    read[os.path.basename(path)] = f.read()
            return read, fetched

    def test_a_file_uploaded_as_it_is(self):
        # An APK is a zip inside, and must not be opened as the wrapping.
        apk = zipped(**{"AndroidManifest.xml": "x"})
        files, fetched = self.download({
            "slugger-0.2.0-57-android.apk": apk,
            "slugger-0.2.0-57-linux-x64.tar.gz": b"tar",
            "slugger-0.2.0-57-play.aab": b"bundle",
        })
        self.assertEqual(
            files, {"slugger-0.2.0-android.apk": apk, "slugger-0.2.0-linux-x64.tar.gz": b"tar"}
        )
        self.assertNotIn("slugger-0.2.0-57-play.aab", fetched)

    def test_a_zip_from_an_older_build(self):
        files, _ = self.download({
            "slugger-0.2.0-57-linux-x64": zipped(**{
                "slugger-0.2.0-57-linux-x64.deb": "deb",
                "slugger-0.2.0-57-linux-x64.tar.gz": "tar",
            }),
            "slugger-0.2.0-57-play": zipped(**{"slugger-0.2.0-57-play.aab": "bundle"}),
        })
        self.assertEqual(
            files, {"slugger-0.2.0-linux-x64.deb": b"deb", "slugger-0.2.0-linux-x64.tar.gz": b"tar"}
        )


if __name__ == "__main__":
    unittest.main()
