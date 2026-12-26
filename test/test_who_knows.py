import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "who_knows.py")
spec = importlib.util.spec_from_file_location("who_knows", SCRIPT)
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)


class Repo:
    """A throwaway git repository."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.realpath(self.tmp.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *args, **env):
        full = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, **env)
        return subprocess.run(["git"] + list(args), cwd=self.dir, env=full, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode()

    def commit(self, who, when, files, email=None, delete=(), move=()):
        for path, text in files.items():
            full = os.path.join(self.dir, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        for path in delete:
            os.remove(os.path.join(self.dir, path))
        for old, new in move:
            os.makedirs(os.path.dirname(os.path.join(self.dir, new)), exist_ok=True)
            os.rename(os.path.join(self.dir, old), os.path.join(self.dir, new))
        self.git("add", "-A")
        mail = email or who.lower().replace(" ", ".") + "@team.test"
        stamp = when + "T12:00:00"
        self.git("commit", "-q", "--allow-empty", "-m", "x", GIT_AUTHOR_NAME=who, GIT_AUTHOR_EMAIL=mail, GIT_AUTHOR_DATE=stamp,
                 GIT_COMMITTER_NAME=who, GIT_COMMITTER_EMAIL=mail, GIT_COMMITTER_DATE=stamp)

    def merge(self, who, when, branch):
        mail, stamp = who.lower().replace(" ", ".") + "@team.test", when + "T12:00:00"
        self.git("merge", "-q", "--no-ff", "--no-edit", branch, GIT_AUTHOR_NAME=who, GIT_AUTHOR_EMAIL=mail, GIT_AUTHOR_DATE=stamp,
                 GIT_COMMITTER_NAME=who, GIT_COMMITTER_EMAIL=mail, GIT_COMMITTER_DATE=stamp)

    def check(self, base="main", head="HEAD", away=180, least=1):
        old = os.getcwd()
        os.chdir(self.dir)
        try:
            return w.check(base, head, away, least)
        finally:
            os.chdir(old)

    def run(self, *args, **env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "INPUT_"))}
        return subprocess.run([sys.executable, "-I", SCRIPT] + list(args), cwd=self.dir, env=dict(clean, **env),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def team():
    r = Repo()
    r.commit("Gone Gary", "2025-01-10", {"old/legacy.py": "a"})
    r.commit("Ann", "2026-05-01", {"pay/charge.py": "a", "pay/refund.py": "a", "README.md": "a"})
    r.commit("Bob", "2026-06-01", {"pay/invoice.py": "a", "web/page.js": "a"})
    r.git("checkout", "-q", "-b", "feature")
    return r


class Kinds(unittest.TestCase):
    def kinds(self, r, **kw):
        rows, seen, people, _ = r.check(**kw)
        return {x["path"]: (x["kind"], people.name(x["who"])) for x in rows}, seen

    def test_a_second_person_in_the_file_is_what_we_want(self):
        r = team()
        r.commit("Bob", "2026-06-02", {"pay/charge.py": "b", "README.md": "b", "pay/new.py": "n"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_the_only_expert_changes_the_file(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        rows, _, people, _ = r.check()
        self.assertEqual((rows[0]["kind"], rows[0]["count"], people.name(rows[0]["next"])), ("alone", 1, "Bob"))

    def test_young_files_are_ignored(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        self.assertEqual(self.kinds(r, least=2), ({}, 1))

    def test_expert_is_gone(self):
        r = team()
        r.commit("Bob", "2026-06-02", {"old/legacy.py": "b"})
        self.assertEqual(self.kinds(r)[0], {"old/legacy.py": ("nobody", "Gone Gary")})
        self.assertEqual(self.kinds(r, away=5000)[0], {})

    def test_two_people_in_one_change_is_fine(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        r.commit("Bob", "2026-06-03", {"pay/charge.py": "c"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_a_file_two_people_have_changed_is_fine(self):
        r = team()
        r.git("checkout", "-q", "main")
        r.commit("Bob", "2026-06-10", {"pay/charge.py": "x"})
        r.git("checkout", "-q", "-b", "two")
        r.commit("Ann", "2026-06-20", {"pay/charge.py": "b"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_a_formatting_sweep_teaches_nobody(self):
        r = Repo()
        names = ["src/f%d.py" % i for i in range(w.BULK + 1)]
        r.commit("Ann", "2026-05-01", {n: "a" for n in names})
        r.commit("Bob", "2026-05-02", {n: "b" for n in names})
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-05-03", {"src/f1.py": "c"})
        self.assertEqual(self.kinds(r), ({"src/f1.py": ("alone", "Ann")}, 1))

    def test_move_keeps_the_expert(self):
        r = team()
        r.commit("Ann", "2026-06-02", {}, move=[("pay/charge.py", "billing/charge.py")])
        self.assertEqual(self.kinds(r)[0], {"billing/charge.py": ("alone", "Ann")})
        r.commit("Ann", "2026-06-03", {"billing/charge.py": "b"})
        self.assertEqual(self.kinds(r, base="HEAD^")[0], {"billing/charge.py": ("alone", "Ann")})

    def test_deleted_file_is_not_listed(self):
        r = team()
        r.commit("Bob", "2026-06-02", {}, delete=["pay/charge.py"])
        self.assertEqual(self.kinds(r), ({}, 0))

    def test_same_person_under_two_names(self):
        r = team()
        r.commit("ann-dev", "2026-06-02", {"pay/charge.py": "b"}, email="ann@team.test")
        self.assertEqual(list(self.kinds(r)[0].values())[0][0], "alone")

    def test_shared_address_does_not_join_people(self):
        r = Repo()
        r.commit("Ann", "2026-05-01", {"a/a.py": "a"}, email="noreply@x.test")
        r.commit("Bob", "2026-05-02", {"a/b.py": "a"}, email="noreply@x.test")
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-05-03", {"a/a.py": "b"}, email="noreply@x.test")
        rows, _, people, model = r.check()
        self.assertEqual((len(model["active"]), people.name(rows[0]["next"])), (2, "Bob"))

    def test_an_agent_is_not_a_person(self):
        r = team()
        r.commit("Claude", "2026-06-02", {"pay/charge.py": "b"})
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "c"})
        self.assertEqual(self.kinds(r)[0], {"pay/charge.py": ("alone", "Ann")})

    def test_commits_merged_in_from_main_do_not_count_as_writers(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        r.git("checkout", "-q", "main")
        r.commit("Bob", "2026-06-03", {"web/page.js": "b"})
        r.git("checkout", "-q", "feature")
        r.merge("Ann", "2026-06-04", "main")
        self.assertEqual(self.kinds(r), ({"pay/charge.py": ("alone", "Ann")}, 1))

    def test_unusual_file_names(self):
        r = Repo()
        names = ["a/caf\u00e9.py", "a/tab\there.py", "a/quo\"te.py", "a/sp ace.py"]
        r.commit("Ann", "2026-05-01", {n: "a" for n in names})
        r.commit("Bob", "2026-05-01", {"b.py": "a"})
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-05-02", {n: "b" for n in names})
        self.assertEqual(set(self.kinds(r)[0]), set(names))


    def test_one_commit_with_a_colleagues_address_joins_nobody(self):
        r = Repo()
        for i in range(25):
            r.commit("Ann", "2026-05-01", {"a/a.py": str(i)})
            r.commit("Bob", "2026-05-01", {"a/b.py": str(i)})
        r.commit("Bob", "2026-05-02", {"a/b.py": "slip"}, email="ann@team.test")
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-05-03", {"a/a.py": "x"})
        rows, _, people, _ = r.check()
        self.assertEqual((people.name(rows[0]["who"]), people.name(rows[0]["next"])), ("Ann", "Bob"))

    def test_an_address_on_a_personal_domain_joins_two_names(self):
        r = team()
        r.git("checkout", "-q", "main")
        r.commit("Lu", "2025-01-01", {"x/x.py": "a"}, email="me@lu.test")
        r.git("checkout", "-q", "-b", "f")
        r.commit("Lucas", "2026-06-02", {"x/x.py": "b"}, email="me@lu.test")
        self.assertEqual(self.kinds(r)[0], {"x/x.py": ("alone", "Lu")})

    def test_two_moves_in_one_pull_request_keep_the_second_person(self):
        r = Repo()
        r.commit("Ann", "2026-05-01", {"s/a.py": "\n".join("line %d" % i for i in range(30))})
        r.commit("Bob", "2026-05-02", {"s/other.py": "x"})
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-06-02", {}, move=[("s/a.py", "s/c.py")])
        r.commit("Bob", "2026-06-03", {"s/c.py": "bob"})
        r.commit("Ann", "2026-06-04", {}, move=[("s/c.py", "t/d.py")])
        self.assertEqual(r.check()[0], [])

    def test_a_name_that_was_used_before_keeps_the_second_person(self):
        r = Repo()
        r.commit("Ann", "2026-05-01", {"s/u.py": "old\nfile\nhere", "s/a.py": "\n".join("line %d" % i for i in range(30))})
        r.commit("Bob", "2026-05-02", {"s/o.py": "x"})
        r.commit("Ann", "2026-05-03", {}, move=[("s/u.py", "s/z.py")])
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-06-01", {"s/a.py": "ann"})
        r.commit("Ann", "2026-06-02", {}, move=[("s/a.py", "s/u.py")])
        r.commit("Bob", "2026-06-03", {"s/u.py": "bob"})
        self.assertEqual(r.check()[0], [])

    def test_a_slow_clock_does_not_lose_an_edit(self):
        r = Repo()
        r.commit("Ann", "2026-05-01", {"s/a.py": "a\nb\nc\nd"})
        r.commit("Ann", "2026-05-10", {}, move=[("s/a.py", "s/m.py")])
        r.git("checkout", "-q", "-b", "side")
        r.commit("Bob", "2026-05-09", {"s/m.py": "bob"})
        r.git("checkout", "-q", "main")
        r.commit("Cy", "2026-05-11", {"x.py": "x"})
        r.merge("Ann", "2026-05-12", "side")
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-05-13", {"s/m.py": "e"})
        self.assertEqual(r.check()[0], [])

    def test_a_commit_in_the_pull_request_cannot_rename_a_colleague(self):
        r = team()
        r.commit("Bob the thief", "2026-06-02", {"notes.txt": "x"}, email="bob@team.test")
        r.commit("Ann", "2026-06-03", {"pay/charge.py": "b"})
        self.assertNotIn("thief", r.run("--base", "main", "--min-changes", "1").stdout.decode())

    def test_somebody_who_comes_back_is_active_again(self):
        r = team()
        r.commit("Gone Gary", "2026-06-02", {"old/legacy.py": "b"})
        self.assertEqual(self.kinds(r)[0], {"old/legacy.py": ("alone", "Gone Gary")})

    def test_a_deleted_and_restored_file_keeps_its_people(self):
        r = team()
        r.git("checkout", "-q", "main")
        r.commit("Bob", "2026-06-02", {}, delete=["pay/charge.py"])
        r.commit("Bob", "2026-06-03", {"pay/charge.py": "a"})
        r.git("checkout", "-q", "-b", "f")
        r.commit("Bob", "2026-06-04", {"pay/charge.py": "b"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_a_move_with_edits_counts_as_a_change(self):
        r = Repo()
        r.commit("Ann", "2026-05-01", {"a/x.py": "\n".join("line %d" % i for i in range(60))})
        r.commit("Bob", "2026-05-02", {"a/x.py": "more\nand more"}, move=[("a/x.py", "b/x.py")])
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-05-03", {"b/x.py": "c"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_a_move_on_one_branch_keeps_work_from_another(self):
        r = Repo()
        r.commit("Ann", "2026-01-01", {"a/x.py": "\n".join("line %d" % i for i in range(60))})
        r.git("checkout", "-q", "-b", "side")
        r.commit("Ann", "2026-01-05", {}, move=[("a/x.py", "b/x.py")])
        r.git("checkout", "-q", "main")
        r.commit("Bob", "2026-01-06", {"a/x.py": "bob"})
        r.merge("Ann", "2026-01-07", "side")
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-01-20", {"b/x.py": "c"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_a_file_moved_on_main_after_the_branch_started(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        r.git("checkout", "-q", "main")
        r.commit("Bob", "2026-06-03", {}, move=[("pay/charge.py", "billing/charge.py")])
        r.git("checkout", "-q", "feature")
        self.assertEqual(self.kinds(r), ({"pay/charge.py": ("alone", "Ann")}, 1))

    def test_a_second_person_counts_only_for_the_files_they_touch(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        r.commit("Bob", "2026-06-03", {"README.md": "b"})
        rows, _, people, _ = r.check()
        self.assertEqual([(x["path"], people.name(x["next"])) for x in rows], [("pay/charge.py", "Bob")])

    def test_a_clock_in_the_future_keeps_nobody_active(self):
        r = team()
        r.git("checkout", "-q", "main")
        r.commit("Zed", "2030-01-01", {"pay/charge.py": "z"})
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        self.assertEqual(self.kinds(r)[0], {"pay/charge.py": ("alone", "Ann")})

    def test_a_commit_dated_1970_does_not_break_the_check(self):
        r = team()
        r.git("commit", "-q", "--allow-empty", "-m", "x", "--date=@0 -0500", GIT_AUTHOR_NAME="Bob", GIT_AUTHOR_EMAIL="bob@team.test",
              GIT_COMMITTER_NAME="Bob", GIT_COMMITTER_EMAIL="bob@team.test")
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        self.assertEqual(self.kinds(r)[0], {"pay/charge.py": ("alone", "Ann")})

    def test_a_pull_request_cannot_rename_people(self):
        r = team()
        with open(os.path.join(r.dir, ".mailmap"), "w") as f:
            f.write("Zed <zed@team.test> <ann@team.test>\n")
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        self.assertEqual(self.kinds(r)[0], {"pay/charge.py": ("alone", "Ann")})
        r.git("checkout", "-q", "-b", "next")
        r.commit("Ann", "2026-06-03", {"pay/charge.py": "c"})
        self.assertEqual(self.kinds(r, base="feature")[0], {"pay/charge.py": ("alone", "Zed")})

    def test_a_file_named_like_the_base_commit(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        open(os.path.join(r.dir, r.git("rev-parse", "main").strip()), "w").close()
        self.assertEqual(self.kinds(r)[0], {"pay/charge.py": ("alone", "Ann")})


    def test_somebody_who_only_merges_is_active(self):
        r = team()
        r.commit("Bob", "2026-06-02", {"web/page.js": "b"})
        r.git("checkout", "-q", "main")
        r.merge("Gone Gary", "2026-06-03", "feature")
        r.git("checkout", "-q", "-b", "f")
        r.commit("Bob", "2026-06-04", {"old/legacy.py": "b"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_work_under_the_old_name_counts_after_a_rename(self):
        r = team()
        r.commit("Bob", "2026-06-02", {"pay/charge.py": "b"})
        r.commit("Ann", "2026-06-03", {}, move=[("pay/charge.py", "pay/bill.py")])
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_a_file_moved_out_of_a_skipped_folder_keeps_its_people(self):
        r = team()
        r.git("checkout", "-q", "main")
        r.commit("Ann", "2026-06-02", {"src/build/x.py": "a"})
        r.commit("Bob", "2026-06-03", {}, move=[("src/build/x.py", "src/builder/x.py")])
        r.git("checkout", "-q", "-b", "f")
        r.commit("Bob", "2026-06-04", {"src/builder/x.py": "b"})
        self.assertEqual(self.kinds(r), ({}, 1))

    def test_neighbours_survive_a_folder_rename(self):
        r = team()
        r.git("checkout", "-q", "main")
        r.commit("Cy", "2026-06-02", {}, move=[("pay/" + n, "billing/" + n) for n in ("charge.py", "refund.py", "invoice.py")])
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-06-04", {"billing/charge.py": "b"})
        rows, _, people, _ = r.check()
        self.assertEqual(people.name(rows[0]["next"]), "Bob")

    def test_the_newest_name_is_shown(self):
        people = w.know([("New", "e1@t.test", "", []), ("Old", "e2@t.test", "", []), ("Old", "e1@t.test", "", [])])
        self.assertEqual((people.name(people.id("Old")), people.name(people.id("New"))), ("New", "New"))


class Text(unittest.TestCase):
    def comment(self, name="Ann", path="a.py", names=True, n=1):
        p = w.People()
        p.add(name, "")
        return w.render([{"path": path, "kind": "alone", "who": p.id(name), "count": 4, "total": 4, "next": p.id(name)}] * n, n, p, 180, names)

    def test_names_cannot_ping_or_inject(self):
        out = self.comment(name="@all | <img src=x> [x](http://evil.test) `", path="a|`<b>`.py")
        row = out.splitlines()[4]
        self.assertEqual(row.count("|"), 4)
        for bad in ("@all", "<img", "](", "http://evil", "<b>", "`"):
            self.assertNotIn(bad, row)

    def test_a_name_stays_plain_text_on_github(self):
        import html
        row = html.unescape(self.comment(name="o/r#1 #1 GH-1 :smile: $x$ \u202e7fd1a60b").splitlines()[4])
        for bad in ("#1", "GH-1", ":smile:", "$x$", "\u202e", "7fd1a60b"):
            self.assertNotIn(bad, row)

    def test_apostrophes_stay_readable(self):
        import html
        self.assertIn("Sean O'Brien", html.unescape(self.comment(name="Sean O'Brien", path="it's.py")))

    def test_a_path_cannot_make_a_link_or_fill_the_comment(self):
        self.assertNotIn("www.", self.comment(path="x www.evil.example/a.py"))
        self.assertLess(len(self.comment(path="_" * 4000, n=40)), 65536)

    def test_past_authors_are_not_hidden(self):
        p = w.People()
        p.add("Ann", "")
        out = w.render([{"path": "a.py", "kind": "alone", "who": p.id("Ann"), "count": 1, "total": 30, "next": None}], 1, p, 180)
        self.assertIn("Of the people still active, only Ann, 1 of 30 changes", out)

    def test_names_can_be_hidden(self):
        self.assertNotIn("Ann", self.comment(names=False))

    def test_what_counts_as_code(self):
        for path, yes in (("app/a.rb", True), ("db/migrate/1_a.rb", False), ("app/migrations/1.py", False), ("a.yml", False), ("Dockerfile", True)):
            self.assertEqual(w.is_code(path), yes, path)

    def test_long_list_is_cut(self):
        out = self.comment(n=40)
        self.assertEqual(out.count("<code>a&#46;py"), w.MAX_ROWS)
        self.assertIn("And 25 more.", out)


class Publishing(unittest.TestCase):
    def go(self, body, comments):
        calls = []

        def call(method, url, token, data=None):
            calls.append((method, url.split("/repos/")[1]))
            return comments if method == "GET" else None
        return w.publish(body, "o/r", 7, "t", call), calls

    def test_life_of_a_comment(self):
        ours = {"id": 5, "body": w.MARKER + " old", "user": {"type": "Bot"}}
        self.assertEqual(self.go(w.MARKER + " new", [])[0], "created")
        self.assertEqual(self.go(w.MARKER + " new", [ours])[0], "updated")
        self.assertEqual(self.go(w.MARKER + " old\n", [ours])[0], "unchanged")
        self.assertEqual(self.go("", [ours])[0], "removed")
        self.assertEqual(self.go("", [])[0], "nothing to say")

    def test_a_duplicate_is_cleaned_up(self):
        two = [{"id": i, "body": w.MARKER + " old", "user": {"type": "Bot"}} for i in (5, 6)]
        self.assertEqual(self.go(w.MARKER + " new", two)[1][1:], [("PATCH", "o/r/issues/comments/5"), ("DELETE", "o/r/issues/comments/6")])
        self.assertEqual(len(self.go("", two)[1]), 3)

    def test_a_persons_comment_is_never_touched(self):
        fake = {"id": 9, "body": w.MARKER + " fake", "user": {"type": "User"}}
        result, calls = self.go("", [fake])
        self.assertEqual((result, len(calls)), ("nothing to say", 1))


class CommandLine(unittest.TestCase):
    def test_options_are_checked(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        done = r.run("--base", "main", INPUT_AWAY_DAYS="90 days")
        self.assertEqual((done.returncode, done.stderr), (1, b""))
        self.assertIn("whole numbers", done.stdout.decode())
        self.assertNotIn("Ann", r.run("--base", "main", INPUT_MIN_CHANGES="1", INPUT_NAMES="no").stdout.decode())

    def test_by_hand(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        out = r.run("--base", "main", "--min-changes", "1").stdout.decode()
        self.assertIn("Bob works nearby", out)
        self.assertIn("The one existing code file", out)
        self.assertIn("| pay/charge.py |", out)
        self.assertNotIn("<", out)

    def test_a_missing_branch_gets_useful_advice(self):
        self.assertIn("try --base origin/", team().run("--base", "mian").stdout.decode())

    def test_branches_without_shared_history(self):
        r = team()
        r.git("checkout", "-q", "--orphan", "other")
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        self.assertIn("share no history", r.run("--base", "main").stdout.decode())

    def test_a_relative_diff_setting_changes_nothing(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        os.makedirs(os.path.join(r.dir, "docs"), exist_ok=True)
        r.git("config", "diff.relative", "true")
        r.dir = os.path.join(r.dir, "docs")
        self.assertIn("pay/charge.py", r.run("--base", "main", "--min-changes", "1").stdout.decode())

    def test_fork_gets_a_summary_and_no_comment(self):
        r = team()
        r.commit("Ann", "2026-06-02", {"pay/charge.py": "b"})
        event, summary = os.path.join(r.dir, ".git", "e.json"), os.path.join(r.dir, ".git", "s.md")
        sha = lambda ref: r.git("rev-parse", ref).strip()
        with open(event, "w") as f:
            json.dump({"pull_request": {"number": 1, "base": {"sha": sha("main")},
                                        "head": {"sha": sha("feature"), "repo": {"full_name": "someone/fork"}}}}, f)
        done = r.run(GITHUB_EVENT_PATH=event, GITHUB_STEP_SUMMARY=summary, GITHUB_REPOSITORY="o/r", GITHUB_ACTIONS="true", INPUT_MIN_CHANGES="1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("comes from a fork", done.stdout.decode())
        with open(summary, encoding="utf-8") as f:
            self.assertIn("Only Ann, 1 change |", f.read())

    def test_one_person_team_is_left_alone(self):
        r = Repo()
        r.commit("Ann", "2026-05-01", {"a.py": "a"})
        r.git("checkout", "-q", "-b", "f")
        r.commit("Ann", "2026-05-02", {"a.py": "b"})
        self.assertIn("Fewer than two people", r.run("--base", "main").stdout.decode())

    def test_shallow_clone_explains_itself(self):
        r = team()
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + r.dir, d], check=True, stderr=subprocess.DEVNULL)
            done = subprocess.run([sys.executable, "-I", SCRIPT, "--base", "HEAD"], cwd=d, stdout=subprocess.PIPE)
        self.assertEqual(done.returncode, 1)
        self.assertIn("fetch-depth: 0", done.stdout.decode())

    def test_a_ref_cannot_become_an_option(self):
        self.assertEqual(team().run("--base=--output=/tmp/x").returncode, 1)


if __name__ == "__main__":
    unittest.main(warnings="ignore")
