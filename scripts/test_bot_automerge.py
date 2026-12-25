import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bot_automerge


REPO = "fei-ai-hub/example"
BOT = "fei-ai-hub-review-bot[bot]"
CODING_BOT = "fei-ai-hub-coding-bot[bot]"
RELEASE_BOT = "fei-ai-hub-release-bot[bot]"
SHA = "a" * 40
MAIN_SHA = "b" * 40


def make_pr(**overrides):
    pr = {
        "number": 42,
        "title": "docs: update guide",
        "draft": False,
        "user": {"login": BOT},
        "labels": [{"name": "automerge"}],
        "base": {
            "ref": "main",
            "repo": {"full_name": REPO},
            "sha": MAIN_SHA,
        },
        "head": {
            "ref": "bot/docs-update",
            "repo": {"full_name": REPO},
            "sha": SHA,
        },
    }
    for key, value in overrides.items():
        if key == "labels":
            pr["labels"] = value
        elif key == "user_login":
            pr["user"]["login"] = value
        elif key == "base_ref":
            pr["base"]["ref"] = value
        elif key == "base_repo":
            pr["base"]["repo"]["full_name"] = value
        elif key == "head_ref":
            pr["head"]["ref"] = value
        elif key == "head_repo":
            pr["head"]["repo"]["full_name"] = value
        else:
            pr[key] = value
    return pr


def make_release_pr(**overrides):
    defaults = {
        "user_login": RELEASE_BOT,
        "labels": [{"name": "release"}],
        "head_ref": "release/v0.12.0",
        "title": "chore(release): v0.12.0",
    }
    defaults.update(overrides)
    return make_pr(**defaults)


def make_commit(sha=SHA, author=BOT, committer=BOT):
    return {
        "sha": sha,
        "author": {"login": author} if author else None,
        "committer": {"login": committer} if committer else None,
    }


def make_run(**overrides):
    run = {
        "id": 100,
        "path": ".github/workflows/ci.yml",
        "event": "push",
        "head_sha": MAIN_SHA,
        "head_branch": "main",
        "status": "completed",
        "conclusion": "success",
        "created_at": "2026-12-24T00:00:00Z",
    }
    run.update(overrides)
    return run


def make_jobs(*names, status="completed", conclusion="success"):
    return [
        {"name": name, "status": status, "conclusion": conclusion}
        for name in names
    ]


class StaticPrTest(unittest.TestCase):
    def test_bot_pr_is_eligible(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_pr(), BOT, REPO, "main", ["README.md"]
        )
        self.assertEqual(decision, "eligible")
        self.assertEqual(reason, "eligible")

    def test_human_pr_is_ignored(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(user_login="wangdali2233"), BOT, REPO, "main", []
        )
        self.assertEqual(decision, "ignore")

    def test_bot_login_check_is_case_insensitive(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(user_login=BOT.upper()), BOT, REPO, "main", []
        )
        self.assertEqual(decision, "eligible")

    def test_coding_bot_author_allowed_when_configured(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_pr(user_login=CODING_BOT),
            (BOT, CODING_BOT),
            REPO,
            "main",
            ["README.md"],
        )
        self.assertEqual(decision, "eligible")
        self.assertEqual(reason, "eligible")

    def test_coding_bot_author_ignored_without_allowlist(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_pr(user_login=CODING_BOT), BOT, REPO, "main", ["README.md"]
        )
        self.assertEqual(decision, "ignore")
        self.assertIn("not an allowed PR author", reason)

    def test_allowed_pr_authors_case_insensitive(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(user_login=CODING_BOT.upper()),
            [BOT, CODING_BOT.upper()],
            REPO,
            "main",
            [],
        )
        self.assertEqual(decision, "eligible")

    def test_valid_release_pr_from_allowed_release_bot_is_eligible(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_release_pr(),
            BOT,
            REPO,
            "main",
            ["README.md", "Dockerfile", "compose.yaml", "docs/design.md"],
            allowed_release_pr_authors=(RELEASE_BOT,),
        )
        self.assertEqual(decision, "eligible")
        self.assertEqual(reason, "eligible")

    def test_release_pr_ignored_without_release_author_allowlist(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_release_pr(),
            BOT,
            REPO,
            "main",
            ["README.md"],
        )
        self.assertEqual(decision, "ignore")
        self.assertIn("release", reason.lower())

    def test_release_bot_non_release_pr_is_ignored(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(user_login=RELEASE_BOT),
            BOT,
            REPO,
            "main",
            ["README.md"],
            allowed_release_pr_authors=(RELEASE_BOT,),
        )
        self.assertEqual(decision, "ignore")

    def test_release_pr_requires_complete_matching_metadata(self):
        cases = [
            make_release_pr(labels=[]),
            make_release_pr(labels=[{"name": "automerge"}]),
            make_release_pr(head_ref="feature/release"),
            make_release_pr(title="docs: update"),
            make_release_pr(title="chore(release): v0.11.0"),
            make_release_pr(head_ref="release/v0.12.0-rc.1"),
        ]
        for pr in cases:
            with self.subTest(pr=pr):
                decision, _ = bot_automerge.evaluate_static_pr(
                    pr,
                    BOT,
                    REPO,
                    "main",
                    ["README.md"],
                    allowed_release_pr_authors=(RELEASE_BOT,),
                )
                self.assertEqual(decision, "ignore")

    def test_release_pr_with_manual_label_is_ignored(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_release_pr(
                labels=[{"name": "release"}, {"name": "needs-human-approval"}]
            ),
            BOT,
            REPO,
            "main",
            ["README.md"],
            allowed_release_pr_authors=(RELEASE_BOT,),
        )
        self.assertEqual(decision, "ignore")

    def test_release_pr_sensitive_path_requires_manual_approval(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_release_pr(),
            BOT,
            REPO,
            "main",
            ["README.md", ".github/workflows/release.yml"],
            allowed_release_pr_authors=(RELEASE_BOT,),
        )
        self.assertEqual(decision, "manual")
        self.assertIn(".github/workflows/release.yml", reason)

    def test_valid_release_pr_version(self):
        self.assertEqual(
            bot_automerge.valid_release_pr_version(make_release_pr()),
            "v0.12.0",
        )
        self.assertIsNone(
            bot_automerge.valid_release_pr_version(
                make_release_pr(title="chore(release): v0.11.0")
            )
        )
        self.assertIsNone(
            bot_automerge.valid_release_pr_version(
                make_release_pr(labels=[{"name": "automerge"}])
            )
        )

    def test_draft_pr_is_ignored(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(draft=True), BOT, REPO, "main", []
        )
        self.assertEqual(decision, "ignore")

    def test_missing_automerge_label_is_eligible(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_pr(labels=[]), BOT, REPO, "main", []
        )
        self.assertEqual(decision, "eligible")
        self.assertEqual(reason, "eligible")

    def test_existing_automerge_label_does_not_change_eligibility(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(labels=[{"name": "automerge"}]),
            BOT,
            REPO,
            "main",
            [],
        )
        self.assertEqual(decision, "eligible")

    def test_manual_label_is_ignored(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(labels=[{"name": "automerge"}, {"name": "needs-human-approval"}]),
            BOT,
            REPO,
            "main",
            [],
        )
        self.assertEqual(decision, "ignore")

    def test_release_pr_is_ignored(self):
        cases = [
            make_pr(labels=[{"name": "automerge"}, {"name": "release"}]),
            make_pr(head_ref="release/v0.12.0"),
            make_pr(title="chore(release): v0.12.0"),
        ]
        for pr in cases:
            with self.subTest(pr=pr):
                decision, reason = bot_automerge.evaluate_static_pr(
                    pr, BOT, REPO, "main", []
                )
                self.assertEqual(decision, "ignore")
                self.assertIn("release", reason)

    def test_wrong_base_or_fork_is_ignored(self):
        cases = [
            make_pr(base_ref="develop"),
            make_pr(base_repo="other/tickd"),
            make_pr(head_repo="fork/tickd"),
            make_pr(head_repo="other/tickd"),
        ]
        for pr in cases:
            with self.subTest(pr=pr):
                decision, _ = bot_automerge.evaluate_static_pr(
                    pr, BOT, REPO, "main", []
                )
                self.assertEqual(decision, "ignore")

    def test_sensitive_paths_require_manual_approval(self):
        for path in (
            ".github/workflows/ci.yml",
            ".github/actions/test/action.yml",
            "scripts/bot_automerge.py",
            "scripts/verify_release_ci.py",
        ):
            with self.subTest(path=path):
                decision, reason = bot_automerge.evaluate_static_pr(
                    make_pr(), BOT, REPO, "main", ["README.md", path]
                )
                self.assertEqual(decision, "manual")
                self.assertIn(path, reason)

    def test_non_sensitive_paths_remain_eligible(self):
        decision, _ = bot_automerge.evaluate_static_pr(
            make_pr(),
            BOT,
            REPO,
            "main",
            ["README.md", "docs/design.md", "web/app.js"],
        )
        self.assertEqual(decision, "eligible")

    def test_sensitive_files_sorted_unique(self):
        result = bot_automerge.sensitive_files(
            ["README.md", "scripts/bot_automerge.py", "scripts/bot_automerge.py"]
        )
        self.assertEqual(result, ["scripts/bot_automerge.py"])

    def test_extra_sensitive_paths_require_manual_approval(self):
        decision, reason = bot_automerge.evaluate_static_pr(
            make_pr(), BOT, REPO, "main", ["scripts/custom.py"],
            extra_sensitive_paths=frozenset({"scripts/custom.py"}),
        )
        self.assertEqual(decision, "manual")
        self.assertIn("scripts/custom.py", reason)

    def test_select_ci_run_respects_custom_workflow_path(self):
        run = make_run(path=".github/workflows/custom-ci.yml")
        selected = bot_automerge.select_ci_run(
            [run], "push", MAIN_SHA,
            workflow_path=".github/workflows/custom-ci.yml",
        )
        self.assertIsNotNone(selected)
        self.assertIsNone(
            bot_automerge.select_ci_run(
                [run], "push", MAIN_SHA,
                workflow_path=".github/workflows/ci.yml",
            )
        )

    def test_required_jobs_can_be_configured_per_repo(self):
        run = make_run()
        jobs = make_jobs("test", "e2e", "browser-e2e")
        status, _ = bot_automerge.evaluate_ci_run(
            run, jobs, required_jobs=("test", "e2e", "browser-e2e")
        )
        self.assertEqual(status, "success")
        status, reason = bot_automerge.evaluate_ci_run(
            run, make_jobs("test", "e2e"),
            required_jobs=("test", "e2e", "browser-e2e"),
        )
        self.assertEqual(status, "failed")
        self.assertIn("browser-e2e", reason)

    def test_parse_csv(self):
        self.assertEqual(
            bot_automerge.parse_csv("test, ui-e2e,, browser-e2e "),
            ("test", "ui-e2e", "browser-e2e"),
        )
        self.assertEqual(bot_automerge.parse_csv(""), ())

    def test_commit_identity_matches_pr_author(self):
        self.assertEqual(
            bot_automerge.commit_identity_mismatches([make_commit()], BOT),
            [],
        )
        self.assertEqual(
            bot_automerge.commit_identity_mismatches(
                [make_commit(author=BOT.upper(), committer=BOT.lower())], BOT
            ),
            [],
        )

    def test_commit_identity_author_or_committer_mismatch(self):
        author_mismatch = bot_automerge.commit_identity_mismatches(
            [make_commit(author=CODING_BOT, committer=BOT)], BOT
        )
        self.assertEqual(len(author_mismatch), 1)
        self.assertIn("author=fei-ai-hub-coding-bot[bot]", author_mismatch[0])

        committer_mismatch = bot_automerge.commit_identity_mismatches(
            [make_commit(author=BOT, committer=CODING_BOT)], BOT
        )
        self.assertEqual(len(committer_mismatch), 1)
        self.assertIn("committer=fei-ai-hub-coding-bot[bot]", committer_mismatch[0])

    def test_commit_identity_missing_metadata(self):
        mismatches = bot_automerge.commit_identity_mismatches(
            [make_commit(author=None, committer=None)], BOT
        )
        self.assertEqual(len(mismatches), 1)
        self.assertIn("author=unknown", mismatches[0])
        self.assertIn("committer=unknown", mismatches[0])
        self.assertEqual(
            bot_automerge.commit_identity_mismatches([], BOT),
            ["no commits found"],
        )
        self.assertEqual(
            bot_automerge.commit_identity_mismatches([make_commit()], ""),
            [f"{SHA[:12]}: author={BOT}, committer={BOT}"],
        )

    def test_resolve_allowed_authors(self):
        self.assertEqual(
            bot_automerge.resolve_allowed_authors(BOT, ""),
            (BOT,),
        )
        self.assertEqual(
            bot_automerge.resolve_allowed_authors(BOT, f" {CODING_BOT}, {BOT} "),
            (CODING_BOT, BOT),
        )
        self.assertEqual(
            bot_automerge.resolve_allowed_authors(BOT, CODING_BOT),
            (CODING_BOT,),
        )


class CiEvaluationTest(unittest.TestCase):
    def test_select_ci_run_filters_and_picks_latest(self):
        older = make_run(id=1, created_at="2026-12-24T00:00:00Z")
        newer = make_run(id=2, created_at="2026-12-24T00:05:00Z")
        wrong_event = make_run(id=3, event="pull_request")
        wrong_path = make_run(id=4, path=".github/workflows/other.yml")
        wrong_branch = make_run(id=5, head_branch="feature")
        wrong_sha = make_run(id=6, head_sha="c" * 40)
        runs = [older, newer, wrong_event, wrong_path, wrong_branch, wrong_sha]
        selected = bot_automerge.select_ci_run(runs, "push", MAIN_SHA, branch="main")
        self.assertEqual(selected["id"], 2)
        self.assertIsNone(bot_automerge.select_ci_run([], "push", MAIN_SHA))

    def test_evaluate_ci_run_success_requires_required_jobs(self):
        run = make_run()
        required = ("test", "ui-e2e")
        status, _ = bot_automerge.evaluate_ci_run(
            run, make_jobs("test", "ui-e2e", "lint"), required_jobs=required
        )
        self.assertEqual(status, "success")
        status, reason = bot_automerge.evaluate_ci_run(
            run, make_jobs("test"), required_jobs=required
        )
        self.assertEqual(status, "failed")
        self.assertIn("ui-e2e", reason)

    def test_evaluate_ci_run_pending_and_failure(self):
        status, _ = bot_automerge.evaluate_ci_run(
            make_run(status="in_progress", conclusion=None), []
        )
        self.assertEqual(status, "pending")
        required = ("test", "ui-e2e")
        status, _ = bot_automerge.evaluate_ci_run(
            make_run(conclusion="failure"), make_jobs("test", "ui-e2e"),
            required_jobs=required,
        )
        self.assertEqual(status, "failed")
        status, _ = bot_automerge.evaluate_ci_run(
            make_run(conclusion="success"),
            make_jobs("test", "ui-e2e", status="in_progress", conclusion=None),
            required_jobs=required,
        )
        self.assertEqual(status, "failed")

    def test_evaluate_ci_run_rejects_skipped_job(self):
        status, reason = bot_automerge.evaluate_ci_run(
            make_run(),
            make_jobs("test", "ui-e2e", status="completed", conclusion="skipped"),
            required_jobs=("test", "ui-e2e"),
        )
        self.assertEqual(status, "failed")
        self.assertIn("test", reason)

    def test_evaluate_main_ci(self):
        required = ("test", "ui-e2e")
        status, _ = bot_automerge.evaluate_main_ci(
            MAIN_SHA, make_run(), make_jobs("test", "ui-e2e"),
            required_jobs=required,
        )
        self.assertEqual(status, "ok")
        status, _ = bot_automerge.evaluate_main_ci(
            MAIN_SHA, make_run(status="queued", conclusion=None), [],
            required_jobs=required,
        )
        self.assertEqual(status, "pending")
        status, _ = bot_automerge.evaluate_main_ci(
            MAIN_SHA, None, [], required_jobs=required
        )
        self.assertEqual(status, "manual")
        status, _ = bot_automerge.evaluate_main_ci(
            MAIN_SHA, make_run(conclusion="failure"), make_jobs("test", "ui-e2e"),
            required_jobs=required,
        )
        self.assertEqual(status, "manual")
        status, _ = bot_automerge.evaluate_main_ci(
            MAIN_SHA, make_run(conclusion="success"), make_jobs("test"),
            required_jobs=required,
        )
        self.assertEqual(status, "manual")

    def test_is_behind(self):
        self.assertTrue(bot_automerge.is_behind({"behind_by": 1}))
        self.assertFalse(bot_automerge.is_behind({"behind_by": 0}))
        self.assertFalse(bot_automerge.is_behind({}))
        self.assertFalse(bot_automerge.is_behind(None))

    def test_manual_comment_body_contains_marker_and_reason(self):
        body = bot_automerge.manual_comment_body("main CI failed")
        self.assertIn(bot_automerge.MANUAL_COMMENT_MARKER, body)
        self.assertIn("main CI failed", body)

    def test_label_names_handles_missing_and_invalid(self):
        self.assertEqual(bot_automerge.label_names({}), set())
        self.assertEqual(
            bot_automerge.label_names({"labels": [{"name": "a"}, "bad", {}]}),
            {"a"},
        )


if __name__ == "__main__":
    unittest.main()
