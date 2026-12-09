import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import release  # noqa: E402

APP = {"repo": "owner/app", "docs": "docs/guide"}


class FakeGitHub:
    """Answers the contents API for one folder of an app at one commit."""

    def __init__(self, files, ref="abc"):
        self.files, self.ref = files, ref

    def json(self, path):
        if path != f"repos/owner/app/contents/docs/guide?ref={self.ref}":
            raise RuntimeError("404")
        entries = [{"type": "file", "name": n} for n in self.files]
        return entries + [{"type": "dir", "name": "images"}]

    def raw(self, *args, **kwargs):
        path = args[1]
        name = path.split("/")[-1].split("?")[0]
        return self.files[name]


class CopyDocsTest(unittest.TestCase):
    def run_copy(self, fake, site, ref="abc", app=APP):
        old = release.gh_json, release.gh
        release.gh_json, release.gh = fake.json, fake.raw
        try:
            return release.copy_docs(app, "app", ref, site)
        finally:
            release.gh_json, release.gh = old

    def test_the_guide_replaces_the_sites_pages(self):
        with tempfile.TemporaryDirectory() as site:
            target = release.docs_path(site, "app")
            os.makedirs(target)
            with open(os.path.join(target, "gone.md"), "w") as f:
                f.write("a section the app dropped")
            fake = FakeGitHub({"quick-start.md": "---\ntitle: Start\n---\nHi", "notes.txt": "x"})
            self.assertTrue(self.run_copy(fake, site))
            self.assertEqual(sorted(os.listdir(target)), ["quick-start.md"])
            with open(os.path.join(target, "quick-start.md")) as f:
                self.assertIn("title: Start", f.read())

    def test_an_app_without_a_guide_leaves_the_site_alone(self):
        with tempfile.TemporaryDirectory() as site:
            target = release.docs_path(site, "app")
            os.makedirs(target)
            with open(os.path.join(target, "kept.md"), "w") as f:
                f.write("the site's own")
            fake = FakeGitHub({"quick-start.md": "x"}, ref="other")
            self.assertFalse(self.run_copy(fake, site))
            self.assertFalse(self.run_copy(fake, site, app={"repo": "owner/app"}))
            self.assertEqual(os.listdir(target), ["kept.md"])


if __name__ == "__main__":
    unittest.main()
