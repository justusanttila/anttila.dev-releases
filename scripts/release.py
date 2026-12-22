#!/usr/bin/env python3
"""Publishes Build runs of the Anttila.dev apps, as the Release workflow
does: the files go on a GitHub release of this repository, and each app's
update feed on anttila.dev gets the release.

    scripts/release.py --site ../anttila.dev                 # every app
    scripts/release.py --site ../anttila.dev --app slugger   # one app
    scripts/release.py --site ../anttila.dev --app chapterai --build 42
    scripts/release.py --site ../anttila.dev --dry-run       # say, change nothing
    scripts/release.py --site ../anttila.dev --app slugger --docs-only

For each app it takes the latest finished Build run on the app's default
branch (or the run that made --build). Without --app, an app is released
only when it has been released before (its feed exists), that build is
newer than the one its feed has out, and its changelog has a section for
the version. So an app's first release, and a test build of a version
nobody has written notes for yet, are never published by accident. With
--app, the build goes out anyway (with a plain note when the changelog has
none).

Each release also copies the app's user guide (its "docs" folder in
apps.json, at the commit the build was made from) to the site, so the guide
matches the version that is out. --docs-only copies the guides alone, from
the head of each app's default branch, for a fix between releases.

Afterwards the feeds are signed (FEED_SIGNING_KEY, update-feed.json.sig
beside each feed) and committed to the site in one commit, which the caller
pushes. Needs the gh command: APPS_TOKEN reads the apps' Actions and
contents, GITHUB_TOKEN writes this repository's releases (locally, gh's own
sign-in does both).
"""

import argparse
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import feed as feeds  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def log(message):
    print(message, flush=True)


def summary(message):
    """A line in the workflow run's summary, and the log."""
    log(message)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(message + "\n")


def gh(*args, binary=False, publish=False):
    """Runs gh. Reading the apps' builds uses APPS_TOKEN; publishing this
    repository's releases ([publish]) uses the workflow's own GITHUB_TOKEN.
    A fine-grained token is read-only or read-write for all its
    repositories alike, so the two are kept apart. Locally, without them,
    gh's own sign-in is used."""
    token = os.environ.get("GITHUB_TOKEN" if publish else "APPS_TOKEN")
    env = dict(os.environ, GH_TOKEN=token) if token else None
    result = subprocess.run(["gh", *args], capture_output=True, check=False, env=env)
    if result.returncode != 0:
        raise RuntimeError(
            f"gh {' '.join(args)}: {result.stderr.decode(errors='replace').strip()}"
        )
    return result.stdout if binary else result.stdout.decode()


def gh_json(*args):
    return json.loads(gh("api", *args) or "null")


def load_apps():
    with open(os.path.join(ROOT, "apps.json"), encoding="utf-8") as f:
        return json.load(f)["apps"]


def file_pattern(prefix):
    """A Build file or artifact name: prefix-version-build-rest."""
    return re.compile(r"^" + re.escape(prefix) + r"-([^-]+)-([0-9]+)-(.+)$")


def is_beta(name, prefix):
    """Whether Build file or artifact [name] is of a beta build: one made
    with the app's beta features, named prefix-version-build-beta-rest."""
    m = file_pattern(prefix).match(name)
    return bool(m) and m.group(3).startswith("beta-")


def run_artifacts(repo, run):
    return [
        a
        for a in gh_json(f"repos/{repo}/actions/runs/{run['id']}/artifacts?per_page=100")[
            "artifacts"
        ]
        if not a["expired"]
    ]


def find_run(app, build, beta=False):
    """The Build run to release: the one whose files carry [build], or the
    latest finished one on the default branch that is a beta build when
    [beta] is set and not one otherwise. Returns (run, artifacts)."""
    repo = app["repo"]
    pattern = file_pattern(app["prefix"])
    if build:
        listed = gh_json(f"repos/{repo}/actions/artifacts?per_page=100")
        ids = {
            a["workflow_run"]["id"]
            for a in listed["artifacts"]
            if not a["expired"]
            and (m := pattern.match(a["name"]))
            and m.group(2) == str(build)
        }
        if not ids:
            raise RuntimeError(
                f"no files of build {build} among the last hundred "
                "(they expire after 14 days)"
            )
        run = gh_json(f"repos/{repo}/actions/runs/{ids.pop()}")
        artifacts = run_artifacts(repo, run)
    else:
        runs = gh_json(
            f"repos/{repo}/actions/workflows/{app['workflow']}/runs"
            f"?branch={app['branch']}&status=completed&per_page=20"
        )["workflow_runs"]
        if not runs:
            raise RuntimeError(f"no finished Build run on {app['branch']}")
        # A beta build and a build without the beta features are released
        # to different feeds, so the latest run of the other kind is passed
        # over.
        for run in runs:
            artifacts = run_artifacts(repo, run)
            if any(
                pattern.match(a["name"]) and is_beta(a["name"], app["prefix"]) == beta
                for a in artifacts
            ):
                break
        else:
            kind = "beta build" if beta else "Build run"
            raise RuntimeError(f"no finished {kind} among the last {len(runs)} on {app['branch']}")
    if run["head_branch"] != app["branch"]:
        raise RuntimeError(
            f"Build run #{run['run_number']} was built from {run['head_branch']}; "
            f"releases come from {app['branch']}"
        )
    return run, artifacts


def plan(app, run, artifacts, beta=False):
    """The version and build of [run]'s files, and its artifacts that hold
    them: its beta files when [beta] is set, its others otherwise. A run's
    files all share one version and build. Which of the files the app
    releases is decided by name when they are downloaded: an artifact is
    one file, or a zip that can hold several (Linux's packages in older
    builds), and may be none the app releases (Slugger's dev APK)."""
    pattern = file_pattern(app["prefix"])
    version = build = None
    wanted = []
    for a in artifacts:
        m = pattern.match(a["name"])
        if not m or is_beta(a["name"], app["prefix"]) != beta:
            continue
        if version and (m.group(1), m.group(2)) != (version, build):
            raise RuntimeError(f"{a['name']} is not of build {version}-{build}")
        version, build = m.group(1), m.group(2)
        wanted.append(a)
    return version, (int(build) if build else None), wanted


def changelog(app, sha):
    try:
        return gh(
            "api",
            f"repos/{app['repo']}/contents/{app['changelog']}?ref={sha}",
            "-H",
            "Accept: application/vnd.github.raw",
        )
    except RuntimeError:
        return ""


def docs_path(site, slug):
    return os.path.join(site, "src", "content", "docs", slug)


def copy_docs(app, slug, ref, site):
    """Replaces the site's guide for [slug] with the app's "docs" folder at
    [ref]. False when the app keeps no guide there (yet), so the site's own
    stays as it is."""
    folder = app.get("docs")
    if not folder:
        return False
    try:
        listed = gh_json(f"repos/{app['repo']}/contents/{folder}?ref={ref}")
    except RuntimeError:
        return False
    pages = [e for e in listed or [] if e["type"] == "file" and e["name"].endswith(".md")]
    if not pages:
        return False
    target = docs_path(site, slug)
    os.makedirs(target, exist_ok=True)
    for old in os.listdir(target):
        if old.endswith(".md"):
            os.remove(os.path.join(target, old))
    for page in pages:
        text = gh(
            "api",
            f"repos/{app['repo']}/contents/{folder}/{page['name']}?ref={ref}",
            "-H",
            "Accept: application/vnd.github.raw",
        )
        with open(os.path.join(target, page["name"]), "w", encoding="utf-8") as f:
            f.write(text)
    return True


def download(app, artifacts, version, workdir):
    """Downloads [artifacts] and returns the release files, named for the
    version alone: ChapterAI-1.5.1-42-android-arm64.apk becomes
    ChapterAI-1.5.1-android-arm64.apk."""
    pattern = file_pattern(app["prefix"])
    out = os.path.join(workdir, "release")
    os.makedirs(out, exist_ok=True)
    files = []

    def keep(name, src):
        rest = pattern.match(name).group(3)
        target = os.path.join(out, f"{app['prefix']}-{version}-{rest}")
        with open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        files.append(target)

    def released(name):
        return pattern.match(name) and feeds.classify(name, app["files"]) is not None

    for a in artifacts:
        # A file uploaded as it is carries its own name, ending and all; a
        # zip's name has no ending. The name decides, since an APK or an IPA
        # is a zip inside too.
        direct = "." in pattern.match(a["name"]).group(3)
        if direct and not released(a["name"]):
            continue
        data = gh("api", f"repos/{app['repo']}/actions/artifacts/{a['id']}/zip", binary=True)
        if direct:
            keep(a["name"], io.BytesIO(data))
            continue
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for member in z.namelist():
                name = os.path.basename(member)
                if released(name):
                    with z.open(member) as src:
                        keep(name, src)
    return sorted(files)


def publish(slug, app, run, version, build, notes, files, site, repo, beta=False):
    # A beta build is a prerelease of its own, tagged with its build number
    # too, since several beta builds of one version go out.
    tag = f"{slug}-v{version}-beta.{build}" if beta else f"{slug}-v{version}"
    title = f"{app['name']} v{version} beta (build {build})" if beta else f"{app['name']} v{version}"
    notes_file = os.path.join(os.path.dirname(files[0]), "..", "notes.md")
    with open(notes_file, "w", encoding="utf-8") as f:
        f.write(notes or f"{app['name']} {version}")
    try:
        gh("release", "view", tag, "--repo", repo, publish=True)
    except RuntimeError:
        gh("release", "create", tag, "--repo", repo, "--title", title,
           "--notes-file", notes_file, *(["--prerelease"] if beta else []), publish=True)
    gh("release", "upload", tag, *files, "--repo", repo, "--clobber", publish=True)

    path = feed_path(site, slug, beta)
    feed = feeds.load(path)
    base = f"https://github.com/{repo}/releases/download/{tag}"
    feeds.add_release(
        feed,
        app=app["name"],
        download_page=app.get("download_page"),
        version=version,
        build=build,
        notes=notes,
        artifacts=[feeds.artifact(p, app["files"], base) for p in files],
    )
    feeds.save(path, feed)


def feed_path(site, slug, beta=False):
    """The app's update feed on the site; beta builds read a feed of their
    own, so an update never swaps one for a build without its beta
    features."""
    name = "update-feed-beta.json" if beta else "update-feed.json"
    return os.path.join(site, "public", "releases", slug, name)


def sign(path, key_pem):
    """Writes [path].sig: base64 of the Ed25519 signature of the feed's exact
    bytes. The apps ignore a feed whose signature doesn't match, so a failed
    signing stops the release rather than going out."""
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as k:
        k.write(key_pem.strip() + "\n")
    try:
        signature = subprocess.run(
            ["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", k.name, "-in", path],
            capture_output=True,
            check=True,
        ).stdout
    finally:
        os.remove(k.name)
    if len(signature) != 64:
        raise RuntimeError(f"signing {path} failed")
    with open(path + ".sig", "w", encoding="ascii") as f:
        f.write(base64.b64encode(signature).decode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", required=True, help="the anttila.dev checkout")
    parser.add_argument(
        "--app", default="", help="apps (apps.json keys, comma separated); empty for all"
    )
    parser.add_argument("--build", default="", help="with --app: the build number to release")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--beta",
        action="store_true",
        help="release each app's latest beta build to its beta feed instead",
    )
    parser.add_argument(
        "--docs-only",
        action="store_true",
        help="copy the user guides from each app's default branch, release nothing",
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", "justusanttila/anttila.dev-releases"),
        help="where the GitHub releases go",
    )
    args = parser.parse_args()

    apps = load_apps()
    named = [a for a in re.split(r"[\s,]+", args.app.strip().lower()) if a]
    app_arg = ",".join(named)
    build_arg = re.sub(r"[\s#]", "", args.build)
    for name in named:
        if name not in apps:
            sys.exit(f"No app {name!r}. Apps: {', '.join(apps)}")
    if build_arg and len(named) != 1:
        sys.exit("A build number needs exactly one app.")
    if build_arg and not build_arg.isdigit():
        sys.exit(f"{args.build!r} is not a build number.")
    chosen = named or list(apps)

    if args.docs_only:
        return docs_only(apps, chosen, args)

    released, failed, guides = [], [], []
    for slug in chosen:
        app = apps[slug]
        log(f"{app['name']}:")
        try:
            run, artifacts = find_run(app, build_arg, args.beta)
            version, build, wanted = plan(app, run, artifacts, args.beta)
            where = f"Build run #{run['run_number']} ({run['conclusion']})"
            if not version or not wanted:
                summary(f"- {app['name']}: nothing to release in {where}; its files may have expired.")
                continue
            path = feed_path(args.site, slug, args.beta)
            feed = feeds.load(path)
            notes = feeds.release_notes(changelog(app, run["head_sha"]), version)
            if args.beta:
                # Beta builds go out without notes of their own, to the
                # people testing them.
                notes = notes or f"Beta build {build} of {app['name']} {version}."
            if not app_arg and not args.beta and not os.path.exists(path):
                summary(
                    f"- {app['name']}: not released yet. Its first release is "
                    f"made on its own (app: {slug}); {version} build {build} is ready."
                )
                continue
            if not app_arg and feeds.is_out(feed, version, build):
                summary(f"- {app['name']}: {version} build {build} is already out.")
                continue
            latest = feed.get("latest_version")
            if not app_arg and latest and feeds.version_key(version) < feeds.version_key(latest):
                summary(f"- {app['name']}: {version} is older than {latest}, which is out.")
                continue
            if not app_arg and not notes:
                summary(
                    f"- {app['name']}: {version} build {build} has no section in "
                    f"{app['changelog']}, so it is left for now. Write its notes, "
                    "or release it on its own."
                )
                continue
            names = ", ".join(a["name"] for a in wanted)
            if args.dry_run:
                summary(f"- {app['name']}: would release {version} build {build} from {where}: {names}")
                continue
            with tempfile.TemporaryDirectory() as work:
                files = download(app, wanted, version, work)
                if not files:
                    raise RuntimeError(f"{where} had no {app['name']} files left")
                publish(slug, app, run, version, build, notes, files, args.site, args.repo, args.beta)
            if not args.beta and copy_docs(app, slug, run["head_sha"], args.site):
                guides.append(slug)
            summary(
                f"- {app['name']}: released {version} build {build} from {where}: "
                + ", ".join(os.path.basename(f) for f in files)
            )
            released.append(slug)
        except Exception as e:  # noqa: BLE001 - one app's failure shouldn't stop the rest
            summary(f"- {app['name']}: failed: {e}")
            failed.append(slug)

    if released:
        key = os.environ.get("FEED_SIGNING_KEY", "")
        for slug in released:
            path = feed_path(args.site, slug, args.beta)
            if key:
                sign(path, key)
            else:
                summary(f"- No FEED_SIGNING_KEY: {apps[slug]['name']}'s feed goes out unsigned, so the app offers the update as a download link.")
                if os.path.exists(path + ".sig"):
                    os.remove(path + ".sig")
        subprocess.run(["git", "-C", args.site, "add", "-A", "public/releases"], check=True)
        for slug in guides:
            subprocess.run(
                ["git", "-C", args.site, "add", "-A", os.path.relpath(docs_path(args.site, slug), args.site)],
                check=True,
            )
        names = ", ".join(apps[s]["name"] for s in released)
        subprocess.run(
            ["git", "-C", args.site, "commit", "-q", "-m", f"release: update feeds for {names}"],
            check=True,
        )
    if failed:
        sys.exit(1)


def docs_only(apps, chosen, args):
    """Copies each chosen app's guide from the head of its default branch
    and commits the change to the site, releasing nothing."""
    copied = []
    for slug in chosen:
        app = apps[slug]
        if not app.get("docs"):
            continue
        try:
            head = gh_json(f"repos/{app['repo']}/commits/{app['branch']}")["sha"]
            if args.dry_run:
                summary(f"- {app['name']}: would copy its guide from {head[:8]}")
                continue
            if copy_docs(app, slug, head, args.site):
                copied.append(slug)
                summary(f"- {app['name']}: guide copied from {head[:8]}")
            else:
                summary(f"- {app['name']}: no guide in {app['docs']} yet")
        except Exception as e:  # noqa: BLE001
            summary(f"- {app['name']}: failed: {e}")
    if not copied:
        return
    for slug in copied:
        subprocess.run(
            ["git", "-C", args.site, "add", "-A", os.path.relpath(docs_path(args.site, slug), args.site)],
            check=True,
        )
    status = subprocess.run(
        ["git", "-C", args.site, "diff", "--cached", "--quiet"], check=False
    )
    if status.returncode == 0:
        summary("- The guides on the site were already up to date.")
        return
    names = ", ".join(apps[s]["name"] for s in copied)
    subprocess.run(
        ["git", "-C", args.site, "commit", "-q", "-m", f"docs: user guides of {names}"],
        check=True,
    )


if __name__ == "__main__":
    main()
