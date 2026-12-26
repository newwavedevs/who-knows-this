# Who Knows This

A GitHub Action that comments on a pull request when it changes code that no other active person has worked on, or code whose authors are all gone. It says which files, and who works nearby and could read them.

It stays quiet the rest of the time. We replayed the last 60 changes on the main branch of three open source projects in December 2026. It would have commented on 7 of the 36 that touched existing code in Plausible Analytics, 5 of 48 in Documenso and none of 25 in axios.

## What the comment looks like

The names here are made up.

> **2 of the 9 existing code files in this pull request rest on one person or on nobody.**
>
> | File | Who has changed it | What helps |
> |---|---|---|
> | `billing/tax_rules.py` | Nobody who is still active. Most changes: Sam Reed, last seen March 2026 | Take extra care, and leave notes for the next person. Ana Lopez works nearby |
> | `billing/invoice.py` | Only Kim Berg, 14 changes | Ask a second person to read it. Ana Lopez works nearby |
>
> <sub>Counted from commit history, so reviews and pair programming are not visible here. People with no commits for 180 days count as gone. [How it counts](#how-it-counts) · Made by [New Wave Devs](https://newwavedevs.com)</sub>

There is one comment per pull request. It is updated on every push and removed when there is nothing left to say. Nobody gets a notification from their name in it. The result is advice: files on the list never turn the check red.

## Set it up

Create `.github/workflows/who-knows-this.yml`:

```yaml
name: Who Knows This
on: pull_request
permissions:
  contents: read
  pull-requests: write
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: newwavedevs/who-knows-this@v1
```

`fetch-depth: 0` is needed because the answer is in the full history. GitHub-hosted runners have everything else. A self-hosted runner or a job container needs bash, git 2.30 or newer and Python 3.9 or newer as `python3`.

| Option | Default | What it does |
|---|---|---|
| `away-days` | `180` | People with no commits for this many days count as gone |
| `min-changes` | `3` | Files changed fewer times than this are ignored |
| `names` | `true` | Set to `false` to leave people's names out of the comment |
| `credit` | `true` | Set to `false` to drop the "Made by" link |

To try it on your own machine first, you need git 2.30 or newer and Python 3.9 or newer. Clone this repository, then run the script inside your own project, on the branch you want to check. If your default branch is not `main`, use its name:

```bash
git fetch
python3 /path/to/who-knows-this/who_knows.py --base origin/main
```

## How it counts

1. It reads the commits on the base branch and notes who changed each code file, and how often. Moved files keep their history, and so do files that were deleted and brought back. Moving a file without editing it does not count as a change. Code files are recognised by extension, plus Dockerfile, Makefile, Gemfile and Rakefile. The list is near the top of `who_knows.py`. YAML, JSON, TOML and docs are not looked at. Generated, vendored and build folders, migrations and `.d.ts` files are skipped.
2. Known bots and AI agents that commit under their own name are not counted as people. They are recognised by name, so an unusual one can slip through, and a person whose surname is Bot is left out. A `.mailmap` fixes both.
3. When a commit edits more than 100 code files, those edits are not counted. That is usually a formatting pass, and running one does not mean you know the code.
4. Commits under one name or one email address are joined into one person. Addresses such as `noreply@` are not used for this. A few commits made with a colleague's address by mistake are ignored too, as long as they are fewer than 1 in 20 of each person's commits. If two people are still mixed up, or one shows up twice, add a [.mailmap](https://git-scm.com/docs/gitmailmap) to the base branch.
5. A person is active if they have a commit in the last 180 days, counted back from the newest commit. Merges on the base branch and ordinary commits in the pull request count for this.
6. A file is listed when it was changed at least three times and one of two things is true. Either nobody who changed it is active, or one active person has changed it and only that person touches it in this pull request. If fewer than two people are active in the whole repository, there is no comment.
7. "Works nearby" is the active person with the most changes in the last 180 days in the same folder and its subfolders, or in the closest folder above that has any, not counting the root folder. People already working on the file in this pull request are left out, and files in the root folder get no name.

## What it cannot see

- Reviews, pair programming and design talks. Somebody may know a file well without a single commit in it.
- Squash merges credit one author, so a second person who helped can be missed.
- A person whose name and address in the pull request both differ from the ones on the base branch. The file is then left out. A `.mailmap` fixes it.
- Pull requests where every commit is signed by an AI agent. Only files with nobody active are listed there.
- How hard or how important a file is. A one-line helper and a payment module count the same.
- Pull requests from forks get the result in the job summary, not as a comment, because GitHub gives them a read-only token. Do not switch to `pull_request_target` to get around this: the action does not comment on forks there either, and checking out a fork in that event is unsafe.

Use it as a reason to ask a colleague. Please don't use it to rate people.

## Privacy

Everything runs inside your own GitHub Actions job. The script reads git history and calls one service, the GitHub API of your repository, to write the comment. We receive nothing.

The comment names people and, for those who count as gone, the month of their last commit. Anyone who can open the pull request can read it. Set `names` to `false` if you do not want that.

## Why we made it

In December 2026 we measured 93 open source projects that web teams build on, chosen by hand. In 78 of them the bus factor was 1 or 0, counting people as gone after 12 months without a commit. You can [check a whole repository in the browser](https://newwavedevs.com/bus-factor/) or [read the data](https://github.com/newwavedevs/bus-factor-check). This action does the small daily part: it points at the file while somebody is already working on it.

If you also want hotspots and files that tend to change together, [gitfault](https://github.com/kenji-rasmussen/gitfault) covers more ground.

The code was written with Claude Code. Tests: `python3 test/test_who_knows.py`.

Made by [New Wave Devs](https://newwavedevs.com). MIT license.
