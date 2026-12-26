#!/usr/bin/env python3
"""Who Knows This: finds the files in a pull request that rest on one active person or on nobody.

Python standard library only. Reads git history, never runs code from the repository.
"""
import argparse
import collections
import datetime
import html
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

REPO_URL = "https://github.com/newwavedevs/who-knows-this"
MARKER = "<!-- who-knows-this -->"
MAX_ROWS = 15
OFF = ("false", "no", "off", "0")
BULK = 100  # a commit that edits more code files than this is a sweep (formatting, renames), not knowledge

CODE = set((
    "js jsx mjs cjs ts tsx mts cts vue svelte astro py pyi rb rake erb haml slim php go rs java kt kts scala groovy "
    "swift m mm c h cc cpp cxx hpp hh cs fs vb ex exs erl hrl eex heex leex dart lua pl pm r jl clj cljs cljc hs ml mli elm "
    "sql graphql gql proto sh bash zsh ps1 tf hcl css scss sass less html htm twig blade liquid hbs ejs pug jbuilder gradle "
    "cmake sol zig nim").split())
SKIP_DIR = re.compile(
    r"(^|/)(node_modules|bower_components|vendor|third_party|third-party|dist|build|out|coverage|\.next|\.nuxt|"
    r"__snapshots__|__generated__|generated|Pods|\.yarn|migrations|db/migrate)/", re.I)
SKIP_FILE = re.compile(
    r"(\.min\.(js|css)|\.bundle\.js|\.snap|\.pb\.go|_pb2\.py|\.g\.dart|\.freezed\.dart|\.generated\.\w+|\.d\.ts)$", re.I)
BOT = re.compile(
    r"(\[bot\]|\bbot\b|-bot$|^bot-|^(dependabot|renovate|greenkeeper|github-actions|snyk-bot|semantic-release-bot|"
    r"pre-commit-ci|weblate|crowdin|github)\b|^(claude( code)?|cursor agent|(github )?copilot|codex|openai codex|devin ai|"
    r"google-labs-jules|obvious|perfloop agent)$)", re.I)
# Addresses that many people share, so they say nothing about who somebody is.
SHARED_EMAIL = re.compile(r"^$|^(no-?reply|root)@|@(localhost|example\.\w+)$|\.(local|localdomain|\(none\))$", re.I)


# Control characters, and the ones that flip the direction of text.
CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]+")


class SetupError(Exception):
    """Something the person who installs the check has to fix."""


def is_code(path):
    if SKIP_DIR.search(path) or SKIP_FILE.search(path):
        return False
    base = path.rsplit("/", 1)[-1]
    if base in ("Rakefile", "Gemfile", "Dockerfile", "Makefile"):
        return True
    dot = base.rfind(".")
    return dot > 0 and base[dot + 1:].lower() in CODE


def unquote(path):
    """Undo the quoting git applies to unusual file names."""
    if not path.startswith('"'):
        return path
    raw, out, i = path[1:-1], bytearray(), 0
    simple = {"n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11}
    while i < len(raw):
        if raw[i] == "\\" and i + 1 < len(raw):
            if re.match(r"[0-7]{3}", raw[i + 1:i + 4]):
                out.append(int(raw[i + 1:i + 4], 8) & 255)
                i += 4
                continue
            c = raw[i + 1]
            out += bytes([simple[c]]) if c in simple else c.encode("utf-8")
            i += 2
            continue
        out += raw[i].encode("utf-8")
        i += 1
    return out.decode("utf-8", "replace")


def parse_changes(lines, split_edits=False):
    """Turn `git --name-status` lines into (status, path, new path).

    With split_edits a move that also changed the file is reported as a move and an edit.
    """
    out = []
    for line in lines:
        status, _, rest = line.partition("\t")
        if re.fullmatch(r"[AMDT]", status):
            out.append((status, unquote(rest), None))
        elif re.fullmatch(r"[RC]\d*", status):
            old, _, new = rest.partition("\t")
            if new:
                out.append(("R", unquote(old), unquote(new)) if status[0] == "R" else ("A", unquote(new), None))
                if split_edits and status[0] == "R" and status != "R100":
                    out.append(("M", unquote(new), None))
    return out


def parse_log(text):
    """Commits as (name, email, day, changes), newest first, the way git prints them."""
    commits = []
    for block in text.split("\x01")[1:]:
        head, _, body = block.partition("\n")
        parts = head.split("\x02")
        if len(parts) != 3 or not re.fullmatch(r"-?\d+", parts[2].strip()):
            continue
        email = parts[1].strip().lower()
        when = datetime.date(1970, 1, 1) + datetime.timedelta(days=min(max(int(parts[2]) // 86400, 0), 60000))
        commits.append((parts[0].strip() or email.split("@")[0] or "Unknown", email, when.isoformat(),
                        parse_changes(body.split("\n"), True)))
    return commits


class People:
    """Joins commits made under one name or one email address into one person."""

    def __init__(self):
        self.parent, self.label = {}, {}

    def find(self, key):
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def add(self, name, email):
        a = self.find("n:" + name.lower())
        self.label.setdefault(a, (len(self.parent), name))  # commits come newest first, so the smallest number is the newest name
        if not SHARED_EMAIL.search(email):
            b = self.find("e:" + email)
            if a != b:
                self.parent[b] = a
                self.label[a] = min(self.label[a], self.label.get(b, self.label[a]))

    def id(self, name):
        return self.find("n:" + name.lower())

    def name(self, pid):
        return self.label.get(self.find(pid), (0, "Unknown"))[1]


def day(text):
    return datetime.date(int(text[:4]), int(text[5:7]), int(text[8:10]))


def know(commits):
    """Work out who is who. One slip, such as a commit with a colleague's address, must not join two people."""
    people = People()
    human = [(name, email) for name, email, _, _ in commits if not BOT.search(name)]
    pairs, names, emails = (collections.Counter(human), collections.Counter(n.lower() for n, _ in human),
                            collections.Counter(e for _, e in human))
    for name, email in human:
        slip = pairs[name, email] * 20 < min(names[name.lower()], emails[email])
        people.add(name, "" if slip else email)
    return people


def follow(files, moved, path):
    """Where a file lives now, if it was moved while somebody else worked on it under the old name."""
    seen = set()
    while path not in files and path in moved and path not in seen:
        seen.add(path)
        path = moved[path]
    return path


def build(commits, people, away_days, ahead=()):
    """Replay history from the first commit: who changed each file that still exists, and how often.

    `ahead` holds the commits of the pull request. They show that somebody is active, and nothing else.
    """
    today = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    last_seen = {}
    for name, _, when, _ in list(commits) + list(ahead):
        if when <= today and not BOT.search(name):  # a wrong clock can date a commit in the future
            last_seen[people.id(name)] = max(when, last_seen.get(people.id(name), ""))
    newest = max(last_seen.values()) if last_seen else today
    files, dead, moved, near = {}, {}, {}, {}
    for name, _, when, changes in reversed(commits):
        who = None if BOT.search(name) else people.id(name)
        recent = (day(newest) - day(when)).days <= away_days
        sweep = sum(1 for st, path, _ in changes if st == "M" and is_code(path)) > BULK
        for status, path, new in changes:
            if status == "D":
                if path in files:
                    dead[path] = files.pop(path)
                continue
            if status == "R":  # a move keeps the history and adds no authorship
                from_, old = path, files.pop(path, None)
                moved[path] = new
                moved.pop(new, None)
                path = new
                if old is not None:
                    files[path] = old
                if from_ in near:
                    near[path] = near.pop(from_)
                if old is not None or path in files:
                    continue
                status = "A"
            if status == "A":
                moved.pop(path, None)
            path = follow(files, moved, path)
            if path not in files:
                files[path] = dead.pop(path, {})
            if who and not (sweep and status == "M"):
                files[path][who] = files[path].get(who, 0) + 1
                if recent and is_code(path):
                    lately = near.setdefault(path, {})
                    lately[who] = lately.get(who, 0) + 1
    active = {p for p, d in last_seen.items() if (day(newest) - day(d)).days <= away_days}
    return {"files": files, "moved": moved, "active": active, "last_seen": last_seen, "near": near}


def neighbour(model, path, exclude):
    """The active person who changed the most files near this one lately."""
    folder = path.rpartition("/")[0]
    while folder:
        totals = {}
        for name, counts in model["near"].items():
            if name.startswith(folder + "/"):
                for p, n in counts.items():
                    if p in model["active"] and p not in exclude:
                        totals[p] = totals.get(p, 0) + n
        if totals:
            return max(sorted(totals), key=lambda p: totals[p])
        folder = folder.rpartition("/")[0]
    return None


def review(model, changes, writers, min_changes):
    """Look at every changed file that already existed. Returns (rows, number of files looked at).

    `writers` maps a path to the people whose commits in this pull request touch it.
    """
    rows, seen = [], 0
    everybody = set().union(*writers.values()) if writers else set()
    for status, path, new in changes:
        at = follow(model["files"], model["moved"], path)
        history = model["files"].get(at)
        if status in ("A", "D") or not history or not is_code(new or path):
            continue
        seen += 1
        here = {p for p in history if p in model["active"]}
        total = sum(history.values())
        if total < min_changes or len(here) > 1:
            continue
        mine = (writers.get(follow(model["files"], model["moved"], new or at), set()) | writers.get(at, set())) or everybody
        row = {"path": new or path, "total": total, "next": neighbour(model, path, mine)}
        if not here:
            who = max(sorted(history), key=lambda p: history[p])
            row.update(kind="nobody", who=who, count=history[who], when=model["last_seen"].get(who, ""))
        elif here == mine:
            who = next(iter(here))
            row.update(kind="alone", who=who, count=history[who])
        else:
            continue  # a second person is working on this file right now, and that is what we want
        rows.append(row)
    rows.sort(key=lambda r: (r["kind"] != "nobody", -r["count"], r["path"]))
    return rows, seen


def safe_name(text):
    """A name comes from git, so it can hold anything: no markup, no links, no notifications."""
    text = CONTROL.sub(" ", text)[:60]
    # An invisible space keeps GitHub from turning @ann, #1, GH-1, :smile: or a commit hash into something else.
    text = re.sub(r"([@#:]|(?<!\d)(?=\d))", lambda m: m.group(1) + "\u200b", text)
    text = re.sub(r"([\\`*_{}\[\]()#+!|~:/.])", lambda m: "&#%d;" % ord(m.group(1)), html.escape(text, quote=False))
    return text.replace("$", "<span>$</span>")  # two bare dollar signs would start a formula


def safe_path(text):
    text = CONTROL.sub(" ", text)
    text = html.escape(text if len(text) <= 200 else "..." + text[-197:], quote=False)
    return "<code>%s</code>" % re.sub(r"([\\`*_{}\[\]#!|~:@.])", lambda m: "&#%d;" % ord(m.group(1)), text)


def render(rows, seen, people, away_days, names=True, credit=True):
    def who(pid):
        return safe_name(people.name(pid))

    def times(n):
        return "%d change%s" % (n, "" if n == 1 else "s")

    if seen == 1:
        title = "**The one existing code file in this pull request rests on one person or on nobody.**"
    else:
        title = "**%d of the %d existing code files in this pull request %s on one person or on nobody.**" % (
            len(rows), seen, "rests" if len(rows) == 1 else "rest")
    lines = [MARKER, title, "",
             "| File | Who has changed it | What helps |", "|---|---|---|"]
    for r in rows[:MAX_ROWS]:
        near = who(r["next"]) if names and r["next"] else ""
        if r["kind"] == "nobody":
            state = "Nobody who is still active"
            if names:
                state += ". Most changes: %s" % who(r["who"])
                state += ", last seen %s" % day(r["when"]).strftime("%B %Y") if r["when"] else ""
            tip = "Take extra care, and leave notes for the next person"
        else:
            name = who(r["who"]) if names else "the author of this pull request"
            if r["total"] > r["count"]:
                state = "Of the people still active, only %s, %d of %s" % (name, r["count"], times(r["total"]))
            else:
                state = "Only %s, %s" % (name, times(r["count"]))
            tip = "Ask a second person to read it"
        if near:
            tip += ". %s works nearby" % near
        lines.append("| %s | %s | %s |" % (safe_path(r["path"]), state, tip))
    if len(rows) > MAX_ROWS:
        lines += ["", "And %d more." % (len(rows) - MAX_ROWS)]
    lines += ["", "<sub>Counted from commit history, so reviews and pair programming are not visible here. People with no commits for "
              "%d days count as gone. [How it counts](%s#how-it-counts)%s</sub>"
              % (away_days, REPO_URL, " · Made by [New Wave Devs](https://newwavedevs.com)" if credit else "")]
    return "\n".join(lines) + "\n"


def git(*args, **where):
    # In a job container the checkout belongs to another user. Naming the .git folder tells git that we mean it, and
    # unlike "-c safe.directory" it also works before git 2.38. On somebody's own machine git keeps its ownership check.
    here = os.path.abspath(where.get("cwd") or os.getcwd())
    trust = []
    if os.environ.get("GITHUB_ACTIONS"):
        own = os.path.join(here, ".git")
        trust = ["--git-dir=" + own, "--work-tree=" + here] if os.path.isdir(own) else ["-c", "safe.directory=" + here]
    cmd = ["git"] + trust + ["-c", "core.quotePath=true"] + list(args)
    try:
        done = subprocess.run(cmd, cwd=where.get("cwd"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise SetupError("git is not installed or not on PATH.")
    if done.returncode:
        raise SetupError("git %s failed: %s" % (next((a for a in args if a in ("log", "diff", "rev-parse", "merge-base")), ""), done.stderr.decode("utf-8", "replace").strip()[:300] or "the two branches share no history"))
    return done.stdout.decode("utf-8", "replace")


def commit(ref):
    try:
        return git("rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}").strip()
    except SetupError:
        raise SetupError("Cannot find commit %s, although the history is complete. In a workflow, use the pull_request event, "
                         "not pull_request_target. On your own machine, check the branch name or try --base origin/main." % ref[:60])


def check(base, head, away_days=180, min_changes=3):
    if git("rev-parse", "--is-shallow-repository").strip() == "true":
        raise SetupError("The history is cut short. In GitHub Actions, set fetch-depth: 0 in actions/checkout. "
                         "On your own machine, run git fetch --unshallow.")
    base, head = commit(base), commit(head)
    start = git("merge-base", base, head).strip()
    store = git("rev-parse", "--absolute-git-dir").strip()
    with tempfile.TemporaryDirectory() as empty:
        # Read names through the .mailmap of the base branch, so a pull request cannot rename people.
        def log(*revisions):  # merges are kept on the base branch: they carry no files, but show who is active
            return parse_log(git("--git-dir=" + store, "--work-tree=" + empty, "-c", "mailmap.blob=" + base + ":.mailmap", "log",
                                 "-M", "-l5000", "--date-order", "--no-show-signature", "--no-diff-merges", "--name-status", "--format=%x01%aN%x02%aE%x02%at", *revisions, cwd=empty))
        history, mine = log(base, "--"), log("--no-merges", head, "--not", base, "--")
    people = know(history + mine)  # base branch first, so a pull request cannot rename people
    model = build(history, people, away_days, mine)
    writers = {}
    for name, _, _, touched in reversed(mine):
        for _, path, new in touched or [("", "", None)]:
            at = follow(model["files"], model["moved"], path)
            if new:  # a move inside the pull request takes the people along
                before, at = writers.get(at, set()), follow(model["files"], model["moved"], new)
                writers.setdefault(at, set()).update(before)
            if not BOT.search(name):
                writers.setdefault(at, set()).add(people.id(name))
    changes = parse_changes(git("diff", "--no-relative", "--name-status", "-M", "-l5000", start, head, "--").splitlines())
    rows, seen = review(model, changes, writers, min_changes)
    return rows, seen, people, model


def api(method, url, token, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode())
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "who-knows-this")
    with urllib.request.urlopen(req, timeout=30) as res:
        raw = res.read()
    return json.loads(raw) if raw else None


def publish(body, repo, number, token, call=api):
    """Keep one comment per pull request: create it, update it, or remove it when nothing is left to say."""
    root = os.environ.get("GITHUB_API_URL", "https://api.github.com") + "/repos/" + repo
    ours, page = [], 1
    while True:
        batch = call("GET", "%s/issues/%d/comments?per_page=100&page=%d" % (root, number, page), token)
        ours += [c for c in batch if (c.get("body") or "").startswith(MARKER) and (c.get("user") or {}).get("type") == "Bot"]
        if len(batch) < 100:
            break
        page += 1
    result = "nothing to say"
    if body and not ours:
        call("POST", "%s/issues/%d/comments" % (root, number), token, {"body": body})
        result = "created"
    elif body and ours[0]["body"].strip() == body.strip():
        result = "unchanged"
    elif body:
        call("PATCH", "%s/issues/comments/%d" % (root, ours[0]["id"]), token, {"body": body})
        result = "updated"
    elif ours:
        result = "removed"
    for extra in ours[1 if body else 0:]:
        call("DELETE", "%s/issues/comments/%d" % (root, extra["id"]), token)
    return result


def setting(name, default):
    return (os.environ.get("INPUT_" + name) or default).strip().lower()


def main():
    ap = argparse.ArgumentParser(description="Which files in this change rest on one active person or on nobody?")
    ap.add_argument("--base", help="branch or commit the change goes into, for example main")
    ap.add_argument("--head", default="HEAD", help="the change itself (default: HEAD)")
    ap.add_argument("--away-days", default=setting("AWAY_DAYS", "180"))
    ap.add_argument("--min-changes", default=setting("MIN_CHANGES", "3"))
    ap.add_argument("--no-names", action="store_true", default=setting("NAMES", "true") in OFF)
    ap.add_argument("--no-credit", action="store_true", default=setting("CREDIT", "true") in OFF)
    args = ap.parse_args()
    if not all(re.fullmatch(r"0*[1-9]\d{0,4}", value) for value in (args.away_days, args.min_changes)):
        raise SetupError("away-days and min-changes must be whole numbers, 1 or more.")
    args.away_days, args.min_changes = int(args.away_days), int(args.min_changes)
    pull, repo = None, os.environ.get("GITHUB_REPOSITORY", "")
    if not args.base:
        try:
            with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
                pull = json.load(f)["pull_request"]
        except (KeyError, OSError, ValueError):
            raise SetupError("Run this on the pull_request event, or pass --base when you run it by hand.")
        args.base, args.head = pull["base"]["sha"], pull["head"]["sha"]
    rows, seen, people, model = check(args.base, args.head, args.away_days, args.min_changes)
    alone = len(model["active"]) < 2
    body = render(rows, seen, people, args.away_days, not args.no_names, not args.no_credit) if rows and not alone else ""
    if alone:
        note = "Fewer than two people have been active here in the last %d days, so there is nobody to share the code with yet." % args.away_days
    else:
        note = "Nothing to flag in the %d existing code file%s of this change." % (seen, "" if seen == 1 else "s")
    if seen == 0 and not alone:
        note = "This change touches no existing code files."
    if not pull:
        # The comment is written for GitHub, so take its markup out for the terminal.
        print(html.unescape(re.sub(r"<!--.*?-->\n|</?(?:code|sub|span)>", "", body)).replace("\u200b", "") if body else note)
        return
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write((body or note) + "\n")
    print("%d of %d files flagged." % (len(rows), seen))
    head_repo = (pull["head"].get("repo") or {}).get("full_name")
    if head_repo != repo:
        print("::notice::This pull request comes from a fork, so the result is in the job summary only.")
        return
    try:
        print("Comment: " + publish(body, repo, int(pull["number"]), os.environ.get("INPUT_TOKEN", "")))
    except urllib.error.HTTPError as e:
        advice = " Give the job 'pull-requests: write'." if e.code in (401, 403, 404) else ""
        print("::warning::Could not write the comment (HTTP %d).%s The result is in the job summary." % (e.code, advice))
    except (OSError, ValueError, http.client.HTTPException):
        print("::warning::Could not get a proper answer from the GitHub API. The result is in the job summary.")


if __name__ == "__main__":
    try:
        main()
    except SetupError as e:
        print("::error::%s" % e if os.environ.get("GITHUB_ACTIONS") else "Error: %s" % e)
        sys.exit(1)
