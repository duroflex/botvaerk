"""Tests of botvaerk_rc.rc_publish (no network: the GitHub API is faked)."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from botvaerk_rc import rc_publish as rp

from .fake_gh import ApiError, FakeApi

SHA = "a" * 40
PARTS = rp.parse_parts(json.dumps([
    {"name": "tests", "label": "Unit tests", "required": True, "command": "make test"},
    {"name": "report", "label": "Test report", "asset_glob": "*.md", "if_exists": "tools/report.py", "command": "make report"},
    {"name": "app", "label": "App bundle", "asset_glob": "*.zip", "command": "make app"},
]))
OK = {"tests": "success"}


def base_api(release=None, tag_sha=None, open_pr=None, pr_error=None):
    api = FakeApi()
    api.on("GET", "repos/o/r/compare/main...rc/2026-12-10", {"total_commits": 1, "commits": [
        {"sha": "b" * 40, "commit": {"message": "Batch batch/5-a into rc (#12)\n\nbody"}}]})
    api.on("GET", "repos/o/r/commits/", [{"number": 12, "merged_at": "x", "head": {"ref": "batch/5-a"}}])
    api.on("GET", "repos/o/r/releases", [{"immutable": False, **release, "tag_name": "rc-2026-12-10"}] if release else [])
    api.on("GET", "repos/o/r/git/ref/tags/", {"object": {"sha": tag_sha}} if tag_sha else ApiError(404, "x"))
    api.on("POST", "repos/o/r/releases", {"id": 9, "html_url": "https://github.com/o/r/releases/tag/rc-2026-12-10"})
    api.on("PATCH", "repos/o/r/releases/", {"id": 9, "html_url": "https://github.com/o/r/releases/tag/rc-2026-12-10"})
    api.on("DELETE", "repos/o/r/", {})
    api.on("GET", "repos/o/r/pulls?", open_pr or [])
    api.on("POST", "repos/o/r/pulls", pr_error or {"number": 50})
    api.on("PATCH", "repos/o/r/pulls/", {})
    api.on("POST", "repos/o/r/issues/", {})
    return api


def go(api, results, assets=(), uploader=None, parts=PARTS, **kw):
    with tempfile.TemporaryDirectory() as d:
        calls = []
        up = uploader or (lambda tag, paths, repo="": calls.append((tag, paths)))
        code, msgs = rp.run(api, "rc/2026-12-10", SHA, "https://run", parts, results, list(assets), d, uploader=up, **kw)
        return code, msgs, calls


def touch(d, name, text=""):
    p = os.path.join(d, name)
    with open(p, "w") as f:
        f.write(text)
    return p


class PartsTest(unittest.TestCase):
    def test_parse_parts_defaults_and_errors(self):
        self.assertEqual(PARTS[2], {"name": "app", "label": "App bundle", "required": False, "asset_glob": "*.zip", "if_exists": "", "command": "make app"})
        self.assertEqual(rp.parse_parts("")[:0], [])
        self.assertEqual(rp.parse_parts('[{"name": "a", "command": "x"}]')[0]["label"], "a")
        for bad in ("{", "{}", '[1]', '[{"name": "A b"}]', '[{"name": "../x"}]', '[{"name": "a"}, {"name": "a"}]',
                    '[{"name": "a", "required": "yes"}]', '[{"name": "a", "asset_glob": "../x"}]',
                    '[{"name": "a", "label": 3}]', '[{"name": "a", "command": 3}]', '[{}]',
                    '[{"name": "a"}]', '[{"name": "a", "command": ""}]', '[{"name": "a", "command": "  "}]'):
            with self.assertRaises(ValueError, msg=bad):
                rp.parse_parts(bad)

    def test_parse_results(self):
        self.assertEqual(rp.parse_results(["checks=success"]), {"checks": "success"})
        for bad in ("checks=maybe", "Bad Name=success", "=success", "checks"):
            with self.assertRaises(ValueError, msg=bad):
                rp.parse_results([bad])

    def test_missing_optional_part_is_skipped_never_passed_and_names_why(self):
        rows = {n: (s, d) for n, _, s, d in rp.grade(PARTS, {**OK, "report": "skipped", "app": "skipped"})}
        self.assertEqual(rows["tests"][0], "PASS")
        self.assertEqual(rows["report"][0], "SKIPPED")
        self.assertIn("no tools/report.py in this commit", rows["report"][1])
        body = rp.render_body("2026-12-10", SHA, rp.grade(PARTS, {**OK, "report": "skipped", "app": "skipped"}), [], "", "u", [])
        self.assertIn("SKIPPED: no tools/report.py", body)

    def test_unreported_parts_are_red_not_skipped(self):
        rows = {n: s for n, _, s, _ in rp.grade(PARTS, {})}
        self.assertEqual(rows, {"tests": "FAIL", "report": "FAIL", "app": "FAIL"})

    def test_required_part_cannot_be_skipped_or_fail(self):
        for outcome in ("skipped", "failure", "cancelled"):
            rows = {n: s for n, _, s, _ in rp.grade(PARTS, {**OK, "tests": outcome, "report": "skipped", "app": "skipped"})}
            self.assertEqual(rows["tests"], "FAIL", outcome)

    def test_optional_failure_is_red(self):
        rows = {n: s for n, _, s, _ in rp.grade(PARTS, {**OK, "report": "failure", "app": "skipped"})}
        self.assertEqual((rows["report"], rows["app"]), ("FAIL", "SKIPPED"))

    def test_extra_results_are_required(self):
        rows = {n: s for n, _, s, _ in rp.grade(PARTS, {**OK, "ci": "failure", "report": "skipped", "app": "skipped"}, extra=["ci", "other"])}
        self.assertEqual((rows["ci"], rows["other"]), ("FAIL", "FAIL"))

    def test_success_without_the_promised_file_is_fail(self):
        res, det = rp.effective_results(PARTS, {**OK, "report": "success"}, [])
        rows = {n: (s, d) for n, _, s, d in rp.grade(PARTS, res, det)}
        self.assertEqual(rows["report"][0], "FAIL")
        self.assertIn("left no file matching *.md", rows["report"][1])
        with tempfile.TemporaryDirectory() as d:
            f = touch(d, "r.md")
            res, det = rp.effective_results(PARTS, {**OK, "report": "success"}, [("report", f)])
            self.assertEqual({n: s for n, _, s, _ in rp.grade(PARTS, res, det)}["report"], "PASS")
            # a file of ANOTHER part does not satisfy it
            res, _ = rp.effective_results(PARTS, {"report": "success"}, [("app", f)])
            self.assertEqual(res["report"], "failure")
            link = os.path.join(d, "l.md")
            os.symlink(f, link)
            res, _ = rp.effective_results(PARTS, {"report": "success"}, [("report", link)])
            self.assertEqual(res["report"], "failure")


class LoadPartsDirTest(unittest.TestCase):
    def layout(self, d):
        base = os.path.join(d, "rc-part-report")
        os.makedirs(os.path.join(base, "files"))
        touch(base, "outcome", "success\n")
        touch(os.path.join(base, "files"), "ok.md")
        touch(os.path.join(base, "files"), "evil.sh")
        os.symlink(touch(d, "secret"), os.path.join(base, "files", "link.md"))
        os.makedirs(os.path.join(base, "files", "dir.md"))
        os.makedirs(os.path.join(d, "rc-part-tests"))
        touch(os.path.join(d, "rc-part-tests"), "outcome", "banana")
        return base

    def test_reads_outcomes_and_filters_files(self):
        with tempfile.TemporaryDirectory() as d:
            self.layout(d)
            results, assets, refused = rp.load_parts_dir(PARTS, d)
            self.assertEqual(results, {"report": "success"})   # 'banana' is no outcome; 'app' has no folder
            self.assertEqual([(o, os.path.basename(p)) for o, p in assets], [("report", "ok.md")])
            self.assertEqual(sorted(os.path.basename(p) for p in refused), ["dir.md", "evil.sh", "link.md"])

    def test_refused_files_make_the_run_red_and_are_not_uploaded(self):
        with tempfile.TemporaryDirectory() as d:
            self.layout(d)
            results, assets, refused = rp.load_parts_dir(PARTS, d)
            code, msgs, uploads = go(base_api(), {**OK, **results, "app": "skipped"}, assets, refused=refused)
            self.assertEqual(code, 1)
            self.assertTrue(any("refused" in m for m in msgs))
            self.assertEqual([os.path.basename(p) for p in uploads[0][1]][1:], ["ok.md"])


def jobs_api(**conclusions):
    jobs = [{"name": f"rc / part {n}", "conclusion": c} for n, c in conclusions.items()]
    return base_api().first("GET", "repos/o/r/actions/runs/77/jobs", {"jobs": jobs})


class JobResultsTest(unittest.TestCase):
    def test_reads_conclusions_by_job_name_with_or_without_the_caller_prefix(self):
        api = FakeApi().on("GET", "repos/o/r/actions/runs/77/jobs?filter=latest", {"jobs": [
            {"name": "rc / part tests", "conclusion": "success"}, {"name": "part report", "conclusion": "timed_out"},
            {"name": "rc / part app", "conclusion": None}, {"name": "rc / part xapp", "conclusion": "success"}]})
        self.assertEqual(rp.job_results(api, "77", PARTS), {"tests": "success", "report": "failure"})

    def test_a_duplicate_job_name_is_not_trusted(self):
        api = FakeApi().on("GET", "repos/o/r/actions/runs/77/jobs", {"jobs": [
            {"name": "part tests", "conclusion": "success"}, {"name": "x / part tests", "conclusion": "success"}]})
        self.assertEqual(rp.job_results(api, "77", PARTS), {})

    def test_the_job_conclusion_beats_a_forged_outcome_file(self):
        forged = {"tests": "success", "report": "success", "app": "success"}
        got = rp.reconcile(PARTS, forged, {"tests": "failure", "report": "cancelled", "app": "success"})
        self.assertEqual(got, {"tests": "failure", "report": "cancelled", "app": "success"})
        self.assertEqual(rp.reconcile(PARTS, forged, {})["tests"], "failure")   # no job conclusion = red

    def test_files_can_only_make_it_worse_and_skipped_needs_if_exists(self):
        jobs = {"tests": "success", "report": "success", "app": "success"}
        got = rp.reconcile(PARTS, {"tests": "failure", "report": "skipped", "app": "skipped"}, jobs)
        self.assertEqual(got, {"tests": "failure", "report": "skipped", "app": "failure"})
        self.assertNotIn("tests", rp.reconcile(PARTS, {}, jobs))   # job green but no outcome file: not reported, graded FAIL

    def test_extra_results_are_left_alone(self):
        self.assertEqual(rp.reconcile(PARTS, {"checks": "success"}, {})["checks"], "success")

    def test_run_with_a_red_job_is_red_although_the_file_says_success(self):
        api = jobs_api(tests="failure", report="skipped", app="skipped")
        code, msgs, _ = go(api, {"tests": "success", "report": "skipped", "app": "skipped"}, run_id="77")
        self.assertEqual(code, 1, msgs)
        self.assertIn("RED", api.made("POST", "repos/o/r/pulls")[0][2]["body"])

    def test_run_with_green_jobs_is_green(self):
        api = jobs_api(tests="success", report="success", app="success")
        with tempfile.TemporaryDirectory() as d:
            md, zp = touch(d, "r.md"), touch(d, "a.zip")
            code, msgs, _ = go(api, {"tests": "success", "report": "success", "app": "success"},
                               [("report", md), ("app", zp)], run_id="77")
        self.assertEqual(code, 0, msgs)

    def test_unreadable_jobs_fail_the_run(self):
        api = base_api().first("GET", "repos/o/r/actions/runs/77/jobs", ApiError(403, "no actions: read"))
        with self.assertRaises(ApiError):
            go(api, OK, run_id="77")

    def test_run_id_must_be_digits(self):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rp.main(["--ref", "rc/2026-12-10", "--sha", SHA, "--run-id", "7/../x"], api=base_api()), 1)


class RunTest(unittest.TestCase):
    SKIP = {"report": "skipped", "app": "skipped"}

    def test_creates_release_and_pr_green(self):
        api = base_api()
        code, msgs, uploads = go(api, {**OK, **self.SKIP}, login="duroflex")
        self.assertEqual(code, 0, msgs)
        rel = api.made("POST", "repos/o/r/releases")[0][2]
        self.assertEqual((rel["tag_name"], rel["target_commitish"], rel["prerelease"]), ("rc-2026-12-10", SHA, True))
        self.assertTrue(rel["draft"])   # created as a draft, published last
        self.assertIn("#12 (batch/5-a)", rel["body"])
        pr = api.made("POST", "repos/o/r/pulls")[0][2]
        self.assertEqual((pr["head"], pr["base"]), ("rc/2026-12-10", "main"))
        self.assertTrue(pr["body"].startswith('<!-- claude-projects-attribution: {"github_login":"duroflex"} -->\n'))
        self.assertIn("releases/tag/rc-2026-12-10", pr["body"])
        self.assertEqual(api.made("POST", "repos/o/r/issues/50/labels")[0][2], {"labels": ["rc"]})
        self.assertEqual(uploads[0][0], "rc-2026-12-10")
        last = api.made("PATCH", "repos/o/r/releases/9")[-1][2]
        self.assertIn("pull/50", last["body"])
        self.assertIs(last["draft"], False)

    def test_no_attribution_without_a_login_and_bad_login_refused(self):
        api = base_api()
        go(api, {**OK, **self.SKIP})
        self.assertNotIn("attribution", api.made("POST", "repos/o/r/pulls")[0][2]["body"])
        api = base_api()
        code, _, _ = go(api, {**OK, **self.SKIP}, login='x"}-->')
        self.assertEqual(code, 2)
        self.assertEqual(api.writes(), [])

    def test_custom_pr_label(self):
        api = base_api()
        go(api, {**OK, **self.SKIP}, pr_label="release-candidate")
        self.assertEqual(api.made("POST", "repos/o/r/issues/50/labels")[0][2], {"labels": ["release-candidate"]})

    def test_red_run_still_publishes_and_exits_1(self):
        api = base_api()
        code, _, _ = go(api, {**OK, "tests": "failure", **self.SKIP})
        self.assertEqual(code, 1)
        self.assertIn("RED", api.made("POST", "repos/o/r/releases")[0][2]["body"])
        self.assertIn("do not merge", api.made("POST", "repos/o/r/pulls")[0][2]["body"])

    def test_update_same_tag_patches_release_and_pr(self):
        api = base_api(release={"id": 9}, tag_sha=SHA, open_pr=[{"number": 50}])
        code, _, _ = go(api, {**OK, **self.SKIP})
        self.assertEqual(code, 0)
        self.assertEqual(api.made("POST", "repos/o/r/releases"), [])
        self.assertEqual(api.made("POST", "repos/o/r/pulls"), [])
        self.assertTrue(api.made("PATCH", "repos/o/r/pulls/50"))

    def test_moved_rc_updates_release_in_place_keeping_its_assets(self):
        api = base_api(release={"id": 9, "assets": [{"name": "old.zip"}, {"name": "rc-report-2026-12-10.md"}]}, tag_sha="c" * 40)
        api.first("PATCH", "repos/o/r/git/refs/tags/", {})
        code, msgs, _ = go(api, {**OK, **self.SKIP})
        self.assertEqual(code, 0, msgs)
        self.assertEqual(api.made("DELETE", "repos/o/r/"), [])
        self.assertEqual(api.made("POST", "repos/o/r/releases"), [])
        self.assertEqual(api.made("PATCH", "repos/o/r/git/refs/tags/rc-2026-12-10")[0][2], {"sha": SHA, "force": True})
        body = api.made("PATCH", "repos/o/r/releases/9")[-1][2]["body"]
        self.assertIn("EARLIER run", body)
        self.assertIn("`old.zip`", body)
        self.assertNotIn("`rc-report-2026-12-10.md`", body)

    def test_transient_tag_lookup_error_fails_and_changes_nothing(self):
        for err in (ApiError(502, "bad gateway"), ApiError(0, "timeout"), ApiError(403, "rate limit")):
            api = base_api(release={"id": 9}).first("GET", "repos/o/r/git/ref/tags/", err)
            with self.assertRaises(ApiError):
                go(api, {**OK, **self.SKIP})
            self.assertEqual(api.writes(), [])

    def test_malformed_tag_answer_fails_and_changes_nothing(self):
        api = base_api(release={"id": 9}).first("GET", "repos/o/r/git/ref/tags/", {"unexpected": 1})
        with self.assertRaises(ApiError):
            go(api, {**OK, **self.SKIP})
        self.assertEqual(api.writes(), [])

    def test_transient_release_lookup_error_fails_instead_of_creating(self):
        api = base_api().first("GET", "repos/o/r/releases", ApiError(500, "boom"))
        with self.assertRaises(ApiError):
            go(api, {**OK, **self.SKIP})
        self.assertEqual(api.made("POST", "repos/o/r/releases"), [])

    def test_definite_404_on_tag_recreates_the_tag_only(self):
        api = base_api(release={"id": 9}, tag_sha=None)
        api.first("POST", "repos/o/r/git/refs", {})
        code, _, _ = go(api, {**OK, **self.SKIP})
        self.assertEqual(code, 0)
        self.assertEqual(api.made("POST", "repos/o/r/git/refs")[0][2], {"ref": "refs/tags/rc-2026-12-10", "sha": SHA})
        self.assertEqual(api.made("DELETE", "repos/o/r/"), [])

    def test_assets_attached_and_missing_asset_fails(self):
        with tempfile.TemporaryDirectory() as d:
            zip_ = touch(d, "app.zip")
            code, _, uploads = go(base_api(), {**OK, "report": "skipped", "app": "success"}, [("app", zip_)])
            self.assertEqual(code, 0)
            self.assertIn(zip_, uploads[0][1])
            self.assertEqual(go(base_api(), {**OK, **self.SKIP}, [("", os.path.join(d, "nope.zip"))])[0], 1)

    def test_a_symlink_handed_in_directly_is_never_uploaded(self):
        with tempfile.TemporaryDirectory() as d:
            link = os.path.join(d, "app.zip")
            os.symlink(touch(d, "secret"), link)
            code, msgs, uploads = go(base_api(), {**OK, "report": "skipped", "app": "success"}, [("app", link)])
            self.assertEqual(code, 1)
            self.assertTrue(any("refused" in m for m in msgs))
            self.assertEqual(len(uploads[0][1]), 1)   # the report only

    def test_duplicate_asset_names_and_the_report_name_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "a"))
            os.makedirs(os.path.join(d, "b"))
            a, b = touch(os.path.join(d, "a"), "x.zip"), touch(os.path.join(d, "b"), "x.zip")
            rep = touch(d, "rc-report-2026-12-10.md")
            code, msgs, uploads = go(base_api(), {**OK, "report": "skipped", "app": "success"}, [("app", a), ("app", b), ("", rep)])
            self.assertEqual(code, 1)
            self.assertEqual(sum("used twice" in m for m in msgs), 2)
            self.assertEqual([os.path.basename(p) for p in uploads[0][1]], ["rc-report-2026-12-10.md", "x.zip"])

    def test_pr_body_counts_files(self):
        api = base_api()
        go(api, {**OK, **self.SKIP})
        self.assertIn("Pre-release with the report:", api.made("POST", "repos/o/r/pulls")[0][2]["body"])
        with tempfile.TemporaryDirectory() as d:
            api = base_api()
            go(api, {**OK, "report": "skipped", "app": "success"}, [("app", touch(d, "a.zip"))])
            self.assertIn("the report and 1 file(s):", api.made("POST", "repos/o/r/pulls")[0][2]["body"])

    def test_upload_failure_is_reported(self):
        def boom(tag, paths, repo=""):
            raise ApiError(0, "upload failed: x")
        code, msgs, _ = go(base_api(), {**OK, **self.SKIP}, uploader=boom)
        self.assertEqual(code, 1)
        self.assertTrue(any("upload failed" in m for m in msgs))

    def test_pr_failure_is_reported_not_hidden(self):
        code, msgs, _ = go(base_api(pr_error=ApiError(422, "no commits between")), {**OK, **self.SKIP})
        self.assertEqual(code, 1)
        self.assertTrue(any("could not open" in m for m in msgs))

    def test_bad_ref_refused(self):
        api = base_api()
        code, _ = rp.run(api, "claude/x", SHA, "u", PARTS, OK, [], tempfile.gettempdir())
        self.assertEqual(code, 2)
        self.assertEqual(api.calls, [])
        for bad in ("rc/2026-12-1", "batch/rc/2026-12-10", "rc/2026-12-10\n", "rc/2026-02-30", "rc/2026-13-01", None):
            self.assertIsNone(rp.parse_ref(bad), bad)
        self.assertEqual(rp.parse_ref("rc/2028-02-29"), "2028-02-29")

    def test_commit_lookup_failure_noted_and_empty_messages_survive(self):
        rows, note = rp.collect_commits(FakeApi().on("GET", "repos/o/r/compare/", ApiError(500, "x")), "rc/2026-12-10")
        self.assertEqual(rows, [])
        self.assertIn("could not list", note)
        for msg in ("", None, "\n\nbody"):
            api = FakeApi().on("GET", "repos/o/r/compare/", {"commits": [{"sha": "b" * 40, "commit": {"message": msg}}]})
            api.on("GET", "repos/o/r/commits/", [])
            rows, _ = rp.collect_commits(api, "rc/2026-12-10")
            self.assertTrue(rows[0][1])


class ImmutableApi(FakeApi):
    """Stateful fake of the releases API of a repo with immutable releases: a published release is immutable,
    an upload to it answers 422, a draft takes uploads, and `releases/tags/<tag>` hides drafts."""

    def __init__(self, releases=()):
        super().__init__()
        self.releases = [dict(r) for r in releases]
        self.next_id = 100
        self.uploaded = []   # (tag, names)
        self.tags = set()    # tag refs that exist without a release
        self.prs = []

    def request(self, method, path, body=None):
        path = path.replace("{repo}", self.repo)
        self.calls.append((method, path, body))
        base = "repos/o/r/"
        if method == "GET" and path.startswith(base + "releases/tags/"):
            tag = path.rsplit("/", 1)[1]
            for r in self.releases:
                if r["tag_name"] == tag and not r["draft"]:
                    return r
            raise ApiError(404, "Not Found")
        if method == "GET" and path.startswith(base + "releases"):
            return [dict(r) for r in self.releases]
        if method == "POST" and path == base + "releases":
            self.next_id += 1
            r = {"id": self.next_id, "assets": [], "immutable": False, **body}
            self.releases.append(r)
            return r
        if method == "PATCH" and path.startswith(base + "releases/"):
            r = next(x for x in self.releases if x["id"] == int(path.rsplit("/", 1)[1]))
            if not r["draft"]:
                raise ApiError(422, "Cannot update an immutable release")
            r.update(body)
            if not r["draft"]:
                r["immutable"] = True   # publishing makes it immutable
            return r
        if method == "GET" and path.startswith(base + "git/ref/tags/"):
            if path.rsplit("/", 1)[1] in self.tags:
                return {"object": {"sha": "f" * 40}}
            raise ApiError(404, "Not Found")
        if method == "GET" and path.startswith(base + "compare/"):
            return {"commits": []}
        if method == "GET" and path.startswith(base + "pulls?"):
            return list(self.prs)
        if method == "POST" and path == base + "pulls":
            self.prs.append({"number": 50})
            return {"number": 50}
        if method in ("PATCH", "POST") and (path.startswith(base + "pulls/") or path.startswith(base + "issues/")):
            return {}
        raise ApiError(404, f"no fake route for {method} {path}")

    def uploader(self, tag, paths, repo=""):
        for r in self.releases:
            if r["tag_name"] == tag:
                if not r["draft"]:
                    raise ApiError(0, "upload failed: HTTP 422: Cannot upload assets to an immutable release")
                self.uploaded.append((tag, [os.path.basename(p) for p in paths]))
                return
        raise ApiError(0, "upload failed: no release")


class ImmutableReleaseTest(unittest.TestCase):
    OK = {"tests": "success", "report": "skipped", "app": "skipped"}

    def run_it(self, api, results=None, assets=(), uploader=None):
        return go(api, results or self.OK, assets, uploader=uploader or api.uploader)

    def test_fresh_release_is_a_draft_while_uploading_and_published_last(self):
        api = ImmutableApi()
        code, msgs, _ = self.run_it(api)
        self.assertEqual(code, 0, msgs)
        rel = api.releases[0]
        self.assertFalse(rel["draft"])
        self.assertEqual(api.uploaded, [("rc-2026-12-10", ["rc-report-2026-12-10.md"])])
        publish = [c for c in api.calls if c[0] == "PATCH" and c[1].startswith("repos/o/r/releases/")]
        self.assertIs(publish[-1][2]["draft"], False)
        # the PR was opened before the publish, and nothing came after the publish
        order = [(c[0], c[1]) for c in api.writes()]
        self.assertLess(order.index(("POST", "repos/o/r/pulls")), order.index(publish[-1][:2]))
        self.assertEqual(api.writes()[-1][:2], publish[-1][:2])

    def test_assets_go_up_before_the_publish(self):
        api = ImmutableApi()
        with tempfile.TemporaryDirectory() as d:
            code, msgs, _ = self.run_it(api, {**self.OK, "app": "success"}, [("app", touch(d, "app.zip"))])
        self.assertEqual(code, 0, msgs)
        self.assertEqual(api.uploaded[0][1], ["rc-report-2026-12-10.md", "app.zip"])

    def test_a_failed_upload_leaves_the_draft_unpublished(self):
        api = ImmutableApi()
        def boom(tag, paths, repo=""):
            raise ApiError(0, "upload failed: network")
        code, msgs, _ = self.run_it(api, uploader=boom)
        self.assertEqual(code, 1)
        self.assertTrue(api.releases[0]["draft"])
        self.assertTrue(any("DRAFT" in m for m in msgs))

    def test_a_rerun_finds_the_draft_via_the_list_and_reuses_it(self):
        api = ImmutableApi()
        def boom(tag, paths, repo=""):
            raise ApiError(0, "upload failed: network")
        self.run_it(api, uploader=boom)
        # releases/tags/<tag> does not see the draft, the list does
        with self.assertRaises(ApiError):
            api.get("repos/o/r/releases/tags/rc-2026-12-10")
        code, msgs, _ = self.run_it(api)
        self.assertEqual(code, 0, msgs)
        self.assertEqual(len(api.releases), 1)
        self.assertFalse(api.releases[0]["draft"])

    def test_a_published_immutable_release_gets_the_next_suffix(self):
        api = ImmutableApi([{"id": 1, "tag_name": "rc-2026-12-10", "draft": False, "immutable": True, "assets": []}])
        code, msgs, _ = self.run_it(api)
        self.assertEqual(code, 0, msgs)
        self.assertEqual([r["tag_name"] for r in api.releases], ["rc-2026-12-10", "rc-2026-12-10.2"])
        self.assertFalse(api.releases[1]["draft"])
        self.assertEqual(api.uploaded[0][0], "rc-2026-12-10.2")
        self.assertIn("rc-2026-12-10.2", api.made("POST", "repos/o/r/pulls")[0][2]["body"])
        self.assertEqual([c for c in api.calls if c[0] == "PATCH" and c[1].endswith("/releases/1")], [])

    def test_the_suffix_counts_up_and_reuses_a_draft(self):
        api = ImmutableApi([
            {"id": 1, "tag_name": "rc-2026-12-10", "draft": False, "immutable": True, "assets": []},
            {"id": 2, "tag_name": "rc-2026-12-10.2", "draft": False, "immutable": True, "assets": []},
            {"id": 3, "tag_name": "rc-2026-12-10.3", "draft": True, "immutable": False, "assets": []}])
        code, msgs, _ = self.run_it(api)
        self.assertEqual(code, 0, msgs)
        self.assertEqual(len(api.releases), 3)
        self.assertFalse(api.releases[2]["draft"])

    def test_a_published_release_without_the_immutable_field_is_taken(self):
        api = ImmutableApi([{"id": 1, "tag_name": "rc-2026-12-10", "draft": False, "assets": []}])
        for r in api.releases:
            r.pop("immutable", None)
        code, msgs, _ = self.run_it(api)
        self.assertEqual(code, 0, msgs)
        self.assertEqual(api.uploaded[0][0], "rc-2026-12-10.2")
        self.assertEqual([c for c in api.calls if c[0] == "PATCH" and c[1].endswith("/releases/1")], [])

    def test_a_published_release_that_says_it_is_mutable_is_reused(self):
        api = ImmutableApi([{"id": 1, "tag_name": "rc-2026-12-10", "draft": False, "immutable": False, "assets": []}])
        self.assertEqual(rp.choose_release(api, "2026-12-10")[0], "rc-2026-12-10")

    def test_a_tag_left_by_a_deleted_release_is_skipped(self):
        api = ImmutableApi()
        api.tags = {"rc-2026-12-10", "rc-2026-12-10.2"}
        code, msgs, _ = self.run_it(api)
        self.assertEqual(code, 0, msgs)
        self.assertEqual([r["tag_name"] for r in api.releases], ["rc-2026-12-10.3"])

    def test_a_tag_lookup_error_is_not_guessed(self):
        class Boom(ImmutableApi):
            def request(self, method, path, body=None):
                if method == "GET" and "git/ref/tags/" in path:
                    raise ApiError(500, "boom")
                return super().request(method, path, body)
        with self.assertRaises(ApiError):
            rp.choose_release(Boom(), "2026-12-10")

    def test_a_failed_pr_leaves_the_release_a_draft(self):
        api = ImmutableApi()
        orig = api.request
        def request(method, path, body=None):
            if method == "POST" and path.endswith("/pulls"):
                raise ApiError(422, "no PR")
            return orig(method, path, body)
        api.request = request
        code, msgs, _ = self.run_it(api)
        self.assertEqual(code, 1)
        self.assertTrue(api.releases[0]["draft"])
        self.assertTrue(any("DRAFT" in m and "PR" in m for m in msgs), msgs)
        api.request = orig   # the next run opens the PR and publishes
        self.assertEqual(self.run_it(api)[0], 0)
        self.assertFalse(api.releases[0]["draft"])

    def test_rc_build_has_a_concurrency_group_per_ref(self):
        wf = open(os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "rc-build.yml"), encoding="utf-8").read()
        block = wf[wf.index("\nconcurrency:"):wf.index("\njobs:")]
        self.assertIn("botvaerk-rc-build-${{ github.repository }}-${{ inputs.ref || github.ref_name }}", block)
        for fn in ("substring(", "replace("):
            self.assertNotIn(fn, block)  # not available in GitHub Actions expressions
        self.assertIn("github.ref_name", block)
        self.assertNotIn("github.ref }}", block)
        self.assertIn("cancel-in-progress: false", block)

    def test_uploading_to_a_published_release_is_what_the_fake_refuses(self):
        api = ImmutableApi([{"id": 1, "tag_name": "rc-x", "draft": False, "immutable": True, "assets": []}])
        with self.assertRaises(ApiError) as cm:
            api.uploader("rc-x", ["a"])
        self.assertIn("immutable", str(cm.exception))


class MainTest(unittest.TestCase):
    def main(self, api, *args):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(rp, "upload", lambda *a, **k: None):
            code = rp.main(["--ref", "rc/2026-12-10", "--sha", SHA, "--out-dir", d, *args], api=api)
        return code, err.getvalue()

    def test_end_to_end_with_parts_file_and_dir(self):
        with tempfile.TemporaryDirectory() as d:
            parts = touch(d, "parts.json", json.dumps([{"name": "tests", "required": True, "command": "x"}]))
            os.makedirs(os.path.join(d, "rc-part-tests"))
            touch(os.path.join(d, "rc-part-tests"), "outcome", "success")
            api = base_api()
            code, _ = self.main(api, "--parts", parts, "--parts-dir", d)
            self.assertEqual(code, 0)
            self.assertIn("All required parts green", api.made("POST", "repos/o/r/pulls")[0][2]["body"])
            touch(os.path.join(d, "rc-part-tests"), "outcome", "failure")
            self.assertEqual(self.main(base_api(), "--parts", parts, "--parts-dir", d)[0], 1)
            os.remove(os.path.join(d, "rc-part-tests", "outcome"))   # no outcome reported = red
            self.assertEqual(self.main(base_api(), "--parts", parts, "--parts-dir", d)[0], 1)

    def test_extra_result_failure_is_red(self):
        self.assertEqual(self.main(base_api(), "--result", "checks=success")[0], 0)
        self.assertEqual(self.main(base_api(), "--result", "checks=failure")[0], 1)

    def test_bad_inputs_fail_clearly(self):
        code, err = self.main(base_api(), "--result", "checks=maybe")
        self.assertEqual(code, 1)
        self.assertIn("FAILED", err)
        self.assertEqual(self.main(base_api(), "--parts", "/nonexistent.json")[0], 1)

    def test_transient_error_is_reported_clearly(self):
        api = base_api(release={"id": 9}).first("GET", "repos/o/r/git/ref/tags/", ApiError(502, "bad gateway"))
        code, err = self.main(api)
        self.assertEqual(code, 1)
        self.assertIn("not touching the release", err)

    def test_malformed_answer_is_a_clear_failure_not_a_traceback(self):
        api = base_api().first("GET", "repos/o/r/compare/", {"commits": [{"no_sha": 1}]})
        code, err = self.main(api)
        self.assertEqual(code, 1)
        self.assertIn("unexpected GitHub answer", err)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
