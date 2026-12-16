# Anttila.dev releases

The release files of the Anttila.dev apps: **ChapterAI**, **Firelit**,
**Slugger**, **HonyakuAI** and **Anttila Relay**. Each app's page on
[anttila.dev](https://anttila.dev) has its download page and install
instructions; the files are on this repository's
[Releases](../../releases), tagged `<app>-v<version>` (ChapterAI's releases
before 1.5.1 are tagged `v<version>`).

Problems and wishes for any of the apps go in [Issues](../../issues).

## How a release is made

Each app's **Build** workflow runs in its own repository, started by hand.
The **Release** workflow here (Actions → Release → Run workflow) then
publishes builds:

- **All apps with a new build** ticked, or no app ticked: every app that
  has been released before and has a newer build on its default branch,
  with a section for that version in its changelog.
- **Apps ticked** (a switch per app): each one's latest build, or with one
  app ticked, the build number given. An app's first release is made this
  way.
- **Beta builds**: each ticked app's latest build made with its beta
  features (the Beta features box of ChapterAI's, Firelit's, Slugger's and
  HonyakuAI's Build; the files are named
  `...-<build>-beta-...`), as a prerelease tagged
  `<app>-v<version>-beta.<build>` and added to the app's
  `update-feed-beta.json`, which only beta builds read. Without this box
  beta builds are passed over, so they never reach the public feed.
- **Dry run**: only says what would go out.

For each app it uploads the build's files here, adds the release to the
app's update feed on anttila.dev (`public/releases/<app>/update-feed.json`),
signs the feed (`update-feed.json.sig`) and pushes the site, which
redeploys. The apps' update checks only install from a signed feed.

`apps.json` says where each app's builds come from and what its files are.
`scripts/release.py` does the work; `python3 scripts/release.py --site
../anttila.dev --dry-run` runs it locally with a signed-in `gh`.
`python3 -m unittest discover -s tests` tests the feed logic.

Secrets (a fine-grained token is read-only or read-write for all its
repositories alike, so reading and writing take two):

- `APPS_TOKEN`: read-only, Actions and Contents on chapterai, slugger,
  honyakuai and anttila_relay.
- `SITE_TOKEN`: Contents read and write on anttila.dev.
- `FEED_SIGNING_KEY`: the feed signing key (PEM).

This repository's own releases are made with the workflow's token.

## License

See [LICENSE](LICENSE).
