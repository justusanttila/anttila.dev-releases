"""An app's update feed (update-feed.json on anttila.dev), which the app's
update check and its download page read.

Schema 2: the newest release first, each with the files it built. A release
replaces the files of an entry of the same version that it builds again and
keeps that entry's other files, and an older release is kept only while it
is the latest for some platform, so a platform left out of a release still
finds its last build.
"""

import hashlib
import json
import os
import re
from datetime import datetime, timezone


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def release_notes(changelog, version):
    """The section of a changelog under "## [version]" (or "## version"),
    without its rules. Empty when the changelog has no such section."""
    heading = re.compile(r"^##\s*\[?v?" + re.escape(version) + r"\]?(\s|$)")
    lines, capturing = [], False
    for line in changelog.splitlines():
        if heading.match(line.strip()):
            capturing = True
            continue
        if capturing:
            if line.startswith("## "):
                break
            if line.startswith("---"):
                continue
            lines.append(line)
    return "\n".join(lines).strip()


# The builds made for a store, which the store hands out and updates. They
# are never released here: the Mac App Store's package ends in -macos.pkg
# like the installer, and can't be installed by hand.
STORE_BUILDS = ("-app-store-", "-play.", "-ms-store")


def classify(name, kinds):
    """The (platform, arch, type) of a release file, by the end of its name,
    or None when it is no kind the app releases."""
    if any(mark in name for mark in STORE_BUILDS):
        return None
    for suffix, platform, arch, kind in kinds:
        if name.endswith(suffix):
            return platform, arch, kind
    return None


def artifact(path, kinds, download_base):
    name = os.path.basename(path)
    platform, arch, kind = classify(name, kinds)
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return {
        "filename": name,
        "platform": platform,
        "arch": arch,
        "type": kind,
        "size_bytes": os.path.getsize(path),
        "sha256": digest.hexdigest(),
        "download_url": f"{download_base.rstrip('/')}/{name}",
    }


def version_key(version):
    parts = re.findall(r"\d+", version or "")[:3]
    return tuple(int(p) for p in parts) + (0,) * (3 - len(parts))


def load(path):
    """The feed at [path], or an empty one for an app's first release."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            feed = json.load(f)
    except FileNotFoundError:
        return {"schema_version": 2, "releases": []}
    releases = feed.get("releases") or []
    feed["releases"] = [releases] if isinstance(releases, dict) else releases
    return feed


def save(path, feed):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(feed, f, indent=2, ensure_ascii=False)
        f.write("\n")


def is_out(feed, version, build):
    """Whether [feed] already has [version] at [build] or a later build. An
    entry from before build numbers were recorded counts as out, so the
    build it came from isn't published again."""
    for release in feed.get("releases") or []:
        if release.get("version") == version:
            out = release.get("build")
            return out is None or int(out) >= build
    return False


def add_release(feed, *, app, download_page, version, build, notes, artifacts):
    """Adds [version] (build [build]) with [artifacts] to [feed]."""
    now = now_utc()
    releases = feed.get("releases") or []
    old = next((r for r in releases if r.get("version") == version), None)
    entry = {
        "version": version,
        "build": build,
        # Kept from an earlier run of the same version, so publishing more
        # platforms later doesn't move its date.
        "published_at_utc": old["published_at_utc"] if old else now,
        "release_notes": notes,
        "artifacts": list(artifacts),
    }
    # A run that builds only some platforms, such as a later Windows ARM64
    # build, adds to the version's entry rather than dropping the others.
    if old:
        new = {a["filename"] for a in entry["artifacts"]}
        entry["artifacts"] += [
            a for a in old.get("artifacts") or [] if a.get("filename") not in new
        ]
    releases = [entry] + [r for r in releases if r.get("version") != version]
    releases.sort(key=lambda r: version_key(r.get("version")), reverse=True)

    seen, kept = set(), []
    for release in releases:
        platforms = {a.get("platform") for a in release.get("artifacts") or []}
        if platforms - seen or release is entry:
            kept.append(release)
        seen |= platforms

    header = {
        "schema_version": 2,
        "app": app,
        "generated_at_utc": now,
        "latest_version": kept[0]["version"],
        "download_page_url": download_page,
    }
    rest = {k: v for k, v in feed.items() if k not in header and k != "releases"}
    feed.clear()
    feed.update(header, **rest, releases=kept)
    return feed
