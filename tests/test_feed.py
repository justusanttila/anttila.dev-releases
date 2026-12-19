import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import feed  # noqa: E402

KINDS = [
    ["-windows-x64-setup.exe", "windows", "x64", "installer"],
    ["-android-arm64.apk", "android", "arm64-v8a", "apk"],
    ["-linux-x64.deb", "linux", "x86_64", "deb"],
]


def art(name, platform):
    return {"filename": name, "platform": platform}


def add(f, version, build, *artifacts):
    return feed.add_release(
        f,
        app="App",
        download_page="https://anttila.dev/app/download",
        version=version,
        build=build,
        notes=f"notes {version}",
        artifacts=artifacts,
    )


class ReleaseNotes(unittest.TestCase):
    CHANGELOG = (
        "# Changelog\n\n---\n\n## [1.5.1] — November 2026\n\n### What's New\n"
        "- A\n\n---\n\n## [1.5.0] — October\n- B\n"
    )

    def test_bracketed_section(self):
        self.assertEqual(
            feed.release_notes(self.CHANGELOG, "1.5.1"), "### What's New\n- A"
        )

    def test_plain_heading(self):
        self.assertEqual(feed.release_notes("## 0.1.0\n\n- First\n", "0.1.0"), "- First")

    def test_no_section_and_no_prefix_match(self):
        self.assertEqual(feed.release_notes(self.CHANGELOG, "1.5"), "")
        self.assertEqual(feed.release_notes(self.CHANGELOG, "1.6.0"), "")


class AddRelease(unittest.TestCase):
    def test_a_later_run_adds_platforms_to_the_version(self):
        f = add({}, "1.0.0", 3, art("a.exe", "windows"))
        add(f, "1.0.0", 4, art("a.apk", "android"))
        (release,) = f["releases"]
        self.assertEqual(release["build"], 4)
        self.assertEqual(
            {a["filename"] for a in release["artifacts"]}, {"a.exe", "a.apk"}
        )

    def test_an_older_release_stays_while_it_is_some_platforms_latest(self):
        f = add({}, "1.0.0", 3, art("l.deb", "linux"), art("w.exe", "windows"))
        add(f, "1.1.0", 5, art("w2.exe", "windows"))
        self.assertEqual([r["version"] for r in f["releases"]], ["1.1.0", "1.0.0"])
        add(f, "1.1.0", 6, art("l2.deb", "linux"))
        self.assertEqual([r["version"] for r in f["releases"]], ["1.1.0"])
        self.assertEqual(f["latest_version"], "1.1.0")
        self.assertEqual(list(f)[0], "schema_version")

    def test_is_out(self):
        f = add({}, "1.0.0", 3, art("a.exe", "windows"))
        self.assertTrue(feed.is_out(f, "1.0.0", 3))
        self.assertFalse(feed.is_out(f, "1.0.0", 4))
        self.assertFalse(feed.is_out(f, "1.1.0", 1))
        legacy = {"releases": [{"version": "1.5.0", "artifacts": []}]}
        self.assertTrue(feed.is_out(legacy, "1.5.0", 8))


class Files(unittest.TestCase):
    def test_classify_and_artifact(self):
        self.assertIsNone(feed.classify("slugger-1.0-android-dev.apk", KINDS))
        macos = KINDS + [["-macos.pkg", "macos", "universal", "pkg"]]
        self.assertEqual(feed.classify("App-1.0.0-3-macos.pkg", macos)[0], "macos")
        for store in (
            "App-1.0.0-3-app-store-macos.pkg",
            "App-1.0.0-3-app-store-ios.ipa",
            "App-1.0.0-3-play.aab",
            "App-1.0.0-3-ms-store-x64.msix",
        ):
            self.assertIsNone(feed.classify(store, macos), store)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "App-1.0.0-android-arm64.apk")
            with open(path, "wb") as f:
                f.write(b"abc")
            a = feed.artifact(path, KINDS, "https://x/releases/download/app-v1.0.0/")
        self.assertEqual(a["platform"], "android")
        self.assertEqual(a["arch"], "arm64-v8a")
        self.assertEqual(a["size_bytes"], 3)
        self.assertEqual(
            a["sha256"],
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )
        self.assertEqual(
            a["download_url"],
            "https://x/releases/download/app-v1.0.0/App-1.0.0-android-arm64.apk",
        )

    def test_load_a_missing_feed(self):
        self.assertEqual(feed.load("/nonexistent/update-feed.json")["releases"], [])


if __name__ == "__main__":
    unittest.main()
