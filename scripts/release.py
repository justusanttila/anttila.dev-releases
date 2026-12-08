#!/usr/bin/env python3
"""Publishes Build runs of the Anttila.dev apps, as the Release workflow
does: the files go on a GitHub release of this repository, and each app's
update feed on anttila.dev gets the release.

    scripts/release.py --site ../anttila.dev                 # every app
    scripts/release.py --site ../anttila.dev --app slugger   # one app
    scripts/release.py --site ../anttila.dev --app chapterai --build 42
    scripts/release.py --site ../anttila.dev --dry-run       # say, change nothing

For each app it takes the latest finished Build run on the app's default
branch (or the run that made --build). Without --app, an app is released
only when it has been released before (its feed exists), that build is
newer than the one its feed has out, and its changelog has a section for
the version. So an app's first release, and a test build of a version
nobody has written notes for yet, are never published by accident. With
--app, the build goes out anyway (with a plain note when the changelog has
none).

Afterwards the feeds are signed (FEED_SIGNING_KEY, update-feed.json.sig
beside each feed) and committed to the site in one commit, which the caller
pushes. Needs the gh command: APPS_TOKEN reads the apps' Actions and
contents, GITHUB_TOKEN writes this repository's releases (locally, gh's own
sign-in does both).
"""

import argparse
import base64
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


def find_run(app, build):
    """The Build run to release: the one whose files carry [build], or the
    latest finished one on the default branch. Returns (run, artifacts)."""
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
    else:
        runs = gh_json(
            f"repos/{repo}/actions/workflows/{app['workflow']}/runs"
            f"?branch={app['branch']}&status=completed&per_page=1"
        )["workflow_runs"]
        if not runs:
            raise RuntimeError(f"no finished Build run on {app['branch']}")
        run = runs[0]
    if run["head_branch"] != app["branch"]:
        raise RuntimeError(
            f"Build run #{run['run_number']} was built from {run['head_branch']}; "
            f"releases come from {app['branch']}"
        )
    artifacts = [
        a
        for a in gh_json(f"repos/{repo}/actions/runs/{run['id']}/artifacts?per_page=100")[
            "artifacts"
        ]
        if not a["expired"]
    ]
    return run, artifacts


def plan(app, run, artifacts):
    """The version and build of [run]'s files, and its artifacts that hold
    them. A run's files all share one version and build. Which of the files
    the app releases is decided by name once they are downloaded: an
    artifact can hold several (Linux's packages), or none the app releases
    (Slugger's dev APK)."""
    pattern = file_pattern(app["prefix"])
    version = build = None
    wanted = []
    for a in artifacts:
        m = pattern.match(a["name"])
        if not m:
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


def download(app, artifacts, version, workdir):
    """Downloads [artifacts] and returns the release files, named for the
    version alone: ChapterAI-1.5.1-42-android-arm64.apk becomes
    ChapterAI-1.5.1-android-arm64.apk."""
    pattern = file_pattern(app["prefix"])
    out = os.path.join(workdir, "release")
    os.makedirs(out, exist_ok=True)
    files = []
    for a in artifacts:
        data = gh("api", f"repos/{app['repo']}/actions/artifacts/{a['id']}/zip", binary=True)
        zpath = os.path.join(workdir, f"{a['id']}.zip")
        with open(zpath, "wb") as f:
            f.write(data)
        with zipfile.ZipFile(zpath) as z:
            for member in z.namelist():
                name = os.path.basename(member)
                m = pattern.match(name)
                if not name or not m or feeds.classify(name, app["files"]) is None:
                    continue
                target = os.path.join(out, f"{app['prefix']}-{version}-{m.group(3)}")
                with z.open(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                files.append(target)
        os.remove(zpath)
    return sorted(files)


def publish(slug, app, run, version, build, notes, files, site, repo):
    tag = f"{slug}-v{version}"
    title = f"{app['name']} v{version}"
    notes_file = os.path.join(os.path.dirname(files[0]), "..", "notes.md")
    with open(notes_file, "w", encoding="utf-8") as f:
        f.write(notes or f"{app['name']} {version}")
    try:
        gh("release", "view", tag, "--repo", repo, publish=True)
    except RuntimeError:
        gh("release", "create", tag, "--repo", repo, "--title", title,
           "--notes-file", notes_file, publish=True)
    gh("release", "upload", tag, *files, "--repo", repo, "--clobber", publish=True)

    path = feed_path(site, slug)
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


def feed_path(site, slug):
    return os.path.join(site, "public", "releases", slug, "update-feed.json")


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
    parser.add_argument("--app", default="", help="one app (apps.json key); empty for all")
    parser.add_argument("--build", default="", help="with --app: the build number to release")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", "justusanttila/anttila.dev-releases"),
        help="where the GitHub releases go",
    )
    args = parser.parse_args()

    apps = load_apps()
    app_arg = args.app.strip().lower()
    build_arg = re.sub(r"[\s#]", "", args.build)
    if app_arg and app_arg not in apps:
        sys.exit(f"No app {args.app!r}. Apps: {', '.join(apps)}")
    if build_arg and not app_arg:
        sys.exit("A build number needs an app.")
    if build_arg and not build_arg.isdigit():
        sys.exit(f"{args.build!r} is not a build number.")
    chosen = [app_arg] if app_arg else list(apps)

    released, failed = [], []
    for slug in chosen:
        app = apps[slug]
        log(f"{app['name']}:")
        try:
            run, artifacts = find_run(app, build_arg)
            version, build, wanted = plan(app, run, artifacts)
            where = f"Build run #{run['run_number']} ({run['conclusion']})"
            if not version or not wanted:
                summary(f"- {app['name']}: nothing to release in {where}; its files may have expired.")
                continue
            path = feed_path(args.site, slug)
            feed = feeds.load(path)
            notes = feeds.release_notes(changelog(app, run["head_sha"]), version)
            if not app_arg and not os.path.exists(path):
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
                publish(slug, app, run, version, build, notes, files, args.site, args.repo)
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
            path = feed_path(args.site, slug)
            if key:
                sign(path, key)
            else:
                summary(f"- No FEED_SIGNING_KEY: {apps[slug]['name']}'s feed goes out unsigned, so the app offers the update as a download link.")
                if os.path.exists(path + ".sig"):
                    os.remove(path + ".sig")
        subprocess.run(["git", "-C", args.site, "add", "-A", "public/releases"], check=True)
        names = ", ".join(apps[s]["name"] for s in released)
        subprocess.run(
            ["git", "-C", args.site, "commit", "-q", "-m", f"release: update feeds for {names}"],
            check=True,
        )
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
