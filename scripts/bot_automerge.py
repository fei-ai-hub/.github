#!/usr/bin/env python3
"""Evaluate and auto-merge eligible bot-authored pull requests.

Used by fei-ai-hub/.github/.github/workflows/bot-automerge.yml. A pull request is auto-merged
only when all of the following are true:
- authored by an allowed PR author, or for a valid release PR authored by an allowed release bot (default: the merge bot itself, not a fork);
- open, non-draft, targets the default branch;
- does not touch sensitive paths;
- is not marked "needs-human-approval";
- its latest pull_request run of ci.yml succeeded and required jobs passed;
- the current default-branch HEAD has a completed successful push ci.yml run
  with required jobs (pending -> wait; failed/missing -> manual approval);
- it is not behind the default branch (behind -> attempt rebase via gh and
  wait for the next CI run; failure/conflict -> manual approval).
After all gates pass and SHAs are re-checked, the workflow adds the
"automerge" label using GITHUB_TOKEN and merges with merge_method="rebase"
and the expected head SHA. The label is an audit marker, not a precondition:
the merge path always re-verifies every gate.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_WORKFLOW_PATH = ".github/workflows/ci.yml"
DEFAULT_REQUIRED_JOBS = ("test",)
AUTOMERGE_LABEL = "automerge"
MANUAL_LABEL = "needs-human-approval"
RELEASE_LABEL = "release"
RELEASE_BRANCH_PREFIX = "release/"
RELEASE_TITLE_PREFIX = "chore(release):"
RELEASE_BRANCH_RE = re.compile(r"^release/(v\d+\.\d+\.\d+)$")
RELEASE_TITLE_RE = re.compile(r"^chore\(release\): (v\d+\.\d+\.\d+)$")
SENSITIVE_PREFIXES = (".github/workflows/", ".github/actions/")
SENSITIVE_PATHS = frozenset(
    {
        "scripts/bot_automerge.py",
        "scripts/test_bot_automerge.py",
        "scripts/check_release_pr.py",
        "scripts/check_release_version.py",
        "scripts/generate_release_notes.py",
        "scripts/verify_release_ci.py",
        "scripts/bump_version.py",
    }
)
MANUAL_COMMENT_MARKER = "<!-- bot-automerge:needs-human-approval -->"


class APIError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class GitHubAPI:
    def __init__(self, api_url, token):
        self.api_url = api_url.rstrip("/")
        self.token = token

    def request(self, method, path, payload=None, token=None):
        url = path if path.startswith("http") else f"{self.api_url}{path}"
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token or self.token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "fei-ai-hub-bot-automerge",
        }
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read().decode("utf-8")
                return json.loads(body) if body.strip() else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise APIError(
                f"GitHub API {method} {path} returned HTTP {exc.code}: {detail}",
                status=exc.code,
            ) from exc
        except urllib.error.URLError as exc:
            raise APIError(f"GitHub API {method} {path} request failed: {exc.reason}") from exc

    def get_paginated(self, path):
        results = []
        separator = "&" if "?" in path else "?"
        page = 1
        while True:
            data = self.request("GET", f"{path}{separator}per_page=100&page={page}")
            if not isinstance(data, list):
                return results + ([data] if data else [])
            results.extend(data)
            if len(data) < 100:
                return results
            page += 1


def label_names(pr):
    labels = pr.get("labels") or []
    return {
        label.get("name")
        for label in labels
        if isinstance(label, dict) and isinstance(label.get("name"), str)
    }


def is_release_pr(pr):
    head = pr.get("head") or {}
    branch = head.get("ref") if isinstance(head, dict) else ""
    title = pr.get("title") if isinstance(pr.get("title"), str) else ""
    return (
        RELEASE_LABEL in label_names(pr)
        or (isinstance(branch, str) and branch.startswith(RELEASE_BRANCH_PREFIX))
        or title.startswith(RELEASE_TITLE_PREFIX)
    )


def valid_release_pr_version(pr):
    """Return the release version for a complete, matching release PR, else None."""
    if RELEASE_LABEL not in label_names(pr):
        return None
    head = pr.get("head") or {}
    branch = head.get("ref") if isinstance(head, dict) else ""
    title = pr.get("title") if isinstance(pr.get("title"), str) else ""
    if not isinstance(branch, str) or not isinstance(title, str):
        return None
    branch_match = RELEASE_BRANCH_RE.fullmatch(branch)
    title_match = RELEASE_TITLE_RE.fullmatch(title)
    if not branch_match or not title_match:
        return None
    if branch_match.group(1) != title_match.group(1):
        return None
    return branch_match.group(1)


def is_sensitive_file(filename, extra_sensitive_paths=frozenset()):
    if not isinstance(filename, str) or not filename:
        return False
    return (
        filename.startswith(SENSITIVE_PREFIXES)
        or filename in SENSITIVE_PATHS
        or filename in extra_sensitive_paths
    )


def sensitive_files(paths, extra_sensitive_paths=frozenset()):
    return sorted({path for path in paths if is_sensitive_file(path, extra_sensitive_paths)})


def commit_identity_mismatches(commits, expected_login):
    expected = expected_login.lower() if isinstance(expected_login, str) and expected_login else ""
    if not commits:
        return ["no commits found"]
    mismatches = []
    for commit in commits:
        if not isinstance(commit, dict):
            mismatches.append("invalid commit entry")
            continue
        sha = commit.get("sha")
        short_sha = sha[:12] if isinstance(sha, str) and sha else "unknown"
        author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
        committer = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
        author_login = author.get("login") if isinstance(author.get("login"), str) else ""
        committer_login = committer.get("login") if isinstance(committer.get("login"), str) else ""
        if (
            not expected
            or author_login.lower() != expected
            or committer_login.lower() != expected
        ):
            mismatches.append(
                f"{short_sha}: author={author_login or 'unknown'}, "
                f"committer={committer_login or 'unknown'}"
            )
    return mismatches


def evaluate_commit_identities(api, repo, pr):
    number = pr.get("number")
    expected_login = (pr.get("user") or {}).get("login")
    mismatches = commit_identity_mismatches(
        fetch_pr_commits(api, repo, number), expected_login
    )
    if not mismatches:
        return None
    return "PR commit author/committer must match PR author: " + "; ".join(mismatches[:3])


def normalize_allowed_pr_authors(value):
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(
        item for item in value
        if isinstance(item, str) and item
    )


def evaluate_static_pr(pr, allowed_pr_authors, repo, default_branch, changed_files,
                       extra_sensitive_paths=frozenset(),
                       allowed_release_pr_authors=frozenset()):
    """Return (decision, reason).

    decision is one of:
    - "ignore": not an allowed PR author/release author, or intentionally excluded;
    - "manual": must go through human approval (sensitive path);
    - "eligible": may proceed to CI checks.
    """
    user = pr.get("user") or {}
    login = user.get("login") if isinstance(user, dict) else ""
    allowed = {item.lower() for item in normalize_allowed_pr_authors(allowed_pr_authors)}
    release_allowed = {
        item.lower() for item in normalize_allowed_pr_authors(allowed_release_pr_authors)
    }
    login_lower = login.lower() if isinstance(login, str) and login else ""
    if is_release_pr(pr):
        if (
            not login_lower
            or login_lower not in release_allowed
            or valid_release_pr_version(pr) is None
        ):
            return "ignore", "release PRs are excluded from auto-merge unless authored by an allowed release bot with valid release metadata"
    elif not login_lower or login_lower not in allowed:
        return "ignore", f"author {login!r} is not an allowed PR author"
    if pr.get("draft") is True:
        return "ignore", "PR is draft"
    base = pr.get("base") or {}
    head = pr.get("head") or {}
    base_repo = (base.get("repo") or {}).get("full_name") if isinstance(base, dict) else None
    head_repo = (head.get("repo") or {}).get("full_name") if isinstance(head, dict) else None
    if not isinstance(base, dict) or base.get("ref") != default_branch or base_repo != repo:
        return "ignore", "PR does not target the default branch of this repository"
    if not isinstance(head, dict) or head_repo != repo:
        return "ignore", "PR head is not in this repository"
    labels = label_names(pr)
    if MANUAL_LABEL in labels:
        return "ignore", f"PR is marked {MANUAL_LABEL!r}"
    sensitive = sensitive_files(changed_files, extra_sensitive_paths)
    if sensitive:
        shown = ", ".join(sensitive[:5])
        if len(sensitive) > 5:
            shown += ", ..."
        return "manual", f"PR touches sensitive paths: {shown}"
    return "eligible", "eligible"


def select_ci_run(runs, event, head_sha, branch=None,
                  workflow_path=DEFAULT_WORKFLOW_PATH):
    matches = []
    for run in runs or []:
        if not isinstance(run, dict):
            continue
        if run.get("path") != workflow_path:
            continue
        if run.get("event") != event:
            continue
        if run.get("head_sha") != head_sha:
            continue
        if branch is not None and run.get("head_branch") != branch:
            continue
        matches.append(run)
    if not matches:
        return None
    return max(matches, key=lambda item: (item.get("created_at") or "", item.get("id") or 0))


def evaluate_ci_run(run, jobs, required_jobs=DEFAULT_REQUIRED_JOBS):
    """Return (status, reason) where status is missing/pending/failed/success."""
    if run is None:
        return "missing", "no matching ci.yml run"
    run_id = run.get("id")
    status = run.get("status")
    conclusion = run.get("conclusion")
    if status != "completed":
        return "pending", f"run {run_id} status={status} conclusion={conclusion}"
    if conclusion != "success":
        return "failed", f"run {run_id} conclusion={conclusion}"
    passed = {
        job.get("name")
        for job in (jobs or [])
        if isinstance(job, dict)
        and job.get("status") == "completed"
        and job.get("conclusion") == "success"
    }
    missing = [name for name in required_jobs if name not in passed]
    if missing:
        return "failed", f"run {run_id} missing successful required jobs: {', '.join(missing)}"
    return "success", f"run {run_id} success"


def evaluate_main_ci(main_sha, run, jobs, required_jobs=DEFAULT_REQUIRED_JOBS):
    """Return (status, reason) where status is ok/pending/manual."""
    status, reason = evaluate_ci_run(run, jobs, required_jobs)
    if status == "success":
        return "ok", reason
    if status == "pending":
        return "pending", reason
    if status == "missing":
        return "manual", f"no ci.yml push run found for main HEAD {main_sha}"
    return "manual", f"main HEAD {main_sha} CI not green: {reason}"


def is_behind(compare_payload):
    if not isinstance(compare_payload, dict):
        return False
    try:
        behind = int(compare_payload.get("behind_by") or 0)
    except (TypeError, ValueError):
        return False
    return behind > 0


def fetch_default_branch(api, repo):
    payload = api.request("GET", f"/repos/{repo}")
    branch = payload.get("default_branch") if isinstance(payload, dict) else None
    return branch if isinstance(branch, str) and branch else "main"


def fetch_branch_head(api, repo, branch):
    encoded = urllib.parse.quote(branch, safe="")
    payload = api.request("GET", f"/repos/{repo}/branches/{encoded}")
    commit = payload.get("commit") if isinstance(payload, dict) else None
    sha = commit.get("sha") if isinstance(commit, dict) else None
    if not isinstance(sha, str) or not sha:
        raise APIError(f"could not determine head SHA for branch {branch!r}")
    return sha


def fetch_open_prs(api, repo):
    return api.get_paginated(f"/repos/{repo}/pulls?state=open")


def fetch_pr(api, repo, number):
    return api.request("GET", f"/repos/{repo}/pulls/{number}")


def fetch_pr_files(api, repo, number):
    files = api.get_paginated(f"/repos/{repo}/pulls/{number}/files")
    return [
        item.get("filename")
        for item in files
        if isinstance(item, dict) and isinstance(item.get("filename"), str)
    ]


def fetch_pr_commits(api, repo, number):
    commits = api.get_paginated(f"/repos/{repo}/pulls/{number}/commits")
    return [item for item in commits if isinstance(item, dict)]


def fetch_workflow_runs(api, repo, event, head_sha, branch=None):
    params = {"event": event, "head_sha": head_sha, "per_page": "100"}
    if branch:
        params["branch"] = branch
    query = urllib.parse.urlencode(params)
    payload = api.request("GET", f"/repos/{repo}/actions/runs?{query}")
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    return runs if isinstance(runs, list) else []


def fetch_run_jobs(api, repo, run_id):
    payload = api.request("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100")
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    return jobs if isinstance(jobs, list) else []


def update_pr_branch_rebase(repo, number, head_sha, token):
    env = os.environ.copy()
    env["GH_TOKEN"] = token
    try:
        process = subprocess.run(
            ["gh", "pr", "update-branch", str(number), "--repo", repo, "--rebase"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"failed to run gh pr update-branch: {exc}") from exc
    if process.returncode != 0:
        detail = (process.stderr or process.stdout or "").strip()[:500]
        raise RuntimeError(f"gh pr update-branch failed: {detail}")
    print(f"PR #{number}: requested rebase onto latest base (expected head {head_sha[:12]})")


def ensure_label(
    api,
    repo,
    name,
    color="d93f0b",
    description="Bot auto-merge paused; human approval required",
):
    encoded = urllib.parse.quote(name, safe="")
    try:
        api.request("GET", f"/repos/{repo}/labels/{encoded}")
        return
    except APIError as exc:
        if exc.status != 404:
            raise
    try:
        api.request(
            "POST",
            f"/repos/{repo}/labels",
            {
                "name": name,
                "color": color,
                "description": description,
            },
        )
    except APIError as exc:
        if exc.status != 422:
            raise


def add_label(api, repo, number, name):
    api.request(
        "POST",
        f"/repos/{repo}/issues/{number}/labels",
        {"labels": [name]},
    )


def remove_label(api, repo, number, name):
    encoded = urllib.parse.quote(name, safe="")
    try:
        api.request(
            "DELETE",
            f"/repos/{repo}/issues/{number}/labels/{encoded}",
        )
    except APIError as exc:
        if exc.status != 404:
            raise


def has_manual_comment(api, repo, number):
    comments = api.get_paginated(f"/repos/{repo}/issues/{number}/comments")
    for comment in comments:
        if isinstance(comment, dict) and MANUAL_COMMENT_MARKER in (comment.get("body") or ""):
            return True
    return False


def manual_comment_body(reason):
    return (
        f"{MANUAL_COMMENT_MARKER}\n"
        f"该 bot PR 暂不满足自动合并条件，已转人工 Approve 流程：{reason}\n\n"
        "自动合并要求：仅允许的受控 Bot 作者创建且不修改敏感路径的受控 PR，"
        "PR 自身 CI workflow 全部通过，并且默认分支最新提交的 CI 同时通过；"
        "全部门禁通过后由 workflow 自动添加 `automerge` 标签并以 Rebase and merge 合并。"
        "请人工审查并 Approve 后合并。"
    )


def mark_manual(api, comment_api, repo, pr, reason):
    number = pr.get("number")
    print(f"PR #{number}: manual approval required: {reason}")
    if comment_api is None:
        return
    try:
        labels = label_names(pr)
        if AUTOMERGE_LABEL in labels:
            remove_label(comment_api, repo, number, AUTOMERGE_LABEL)
        ensure_label(comment_api, repo, MANUAL_LABEL)
        if MANUAL_LABEL not in labels:
            add_label(comment_api, repo, number, MANUAL_LABEL)
        if not has_manual_comment(comment_api, repo, number):
            comment_api.request(
                "POST",
                f"/repos/{repo}/issues/{number}/comments",
                {"body": manual_comment_body(reason)},
            )
    except Exception as exc:  # noqa: BLE001 - best-effort notification should not hide merge decisions
        print(f"PR #{number}: warning: failed to mark manual approval: {exc}", file=sys.stderr)


def merge_pull_request(api, repo, number, head_sha):
    return api.request(
        "PUT",
        f"/repos/{repo}/pulls/{number}/merge",
        {"sha": head_sha, "merge_method": "rebase"},
    )


def evaluate_pull_request(api, comment_api, repo, default_branch, pr, allowed_pr_authors,
                          required_jobs=DEFAULT_REQUIRED_JOBS,
                          workflow_path=DEFAULT_WORKFLOW_PATH,
                          extra_sensitive_paths=frozenset(),
                          allowed_release_pr_authors=frozenset()):
    number = pr.get("number")
    fresh = fetch_pr(api, repo, number)
    decision, reason = evaluate_static_pr(
        fresh, allowed_pr_authors, repo, default_branch, [],
        extra_sensitive_paths=extra_sensitive_paths,
        allowed_release_pr_authors=allowed_release_pr_authors,
    )
    if decision == "ignore":
        print(f"PR #{number}: skipped ({reason})")
        return "skipped", reason

    paths = fetch_pr_files(api, repo, number)
    decision, reason = evaluate_static_pr(
        fresh, allowed_pr_authors, repo, default_branch, paths,
        extra_sensitive_paths=extra_sensitive_paths,
        allowed_release_pr_authors=allowed_release_pr_authors,
    )
    if decision == "ignore":
        print(f"PR #{number}: skipped ({reason})")
        return "skipped", reason
    if decision == "manual":
        mark_manual(api, comment_api, repo, fresh, reason)
        return "manual", reason

    identity_reason = evaluate_commit_identities(api, repo, fresh)
    if identity_reason:
        mark_manual(api, comment_api, repo, fresh, identity_reason)
        return "manual", identity_reason

    head_sha = (fresh.get("head") or {}).get("sha")
    if not isinstance(head_sha, str) or not head_sha:
        raise RuntimeError(f"PR #{number} is missing head SHA")

    pr_runs = fetch_workflow_runs(api, repo, "pull_request", head_sha)
    pr_run = select_ci_run(pr_runs, "pull_request", head_sha, workflow_path=workflow_path)
    pr_jobs = fetch_run_jobs(api, repo, pr_run["id"]) if pr_run else []
    pr_status, pr_reason = evaluate_ci_run(pr_run, pr_jobs, required_jobs=required_jobs)
    if pr_status != "success":
        print(f"PR #{number}: waiting; PR CI is {pr_status} ({pr_reason})")
        return "waiting", f"PR CI {pr_status}: {pr_reason}"

    main_sha = fetch_branch_head(api, repo, default_branch)
    main_runs = fetch_workflow_runs(api, repo, "push", main_sha, branch=default_branch)
    main_run = select_ci_run(
        main_runs, "push", main_sha, branch=default_branch, workflow_path=workflow_path
    )
    main_jobs = fetch_run_jobs(api, repo, main_run["id"]) if main_run else []
    main_status, main_reason = evaluate_main_ci(
        main_sha, main_run, main_jobs, required_jobs=required_jobs
    )
    if main_status == "pending":
        print(f"PR #{number}: waiting for main CI ({main_reason})")
        return "waiting", f"main CI pending: {main_reason}"
    if main_status == "manual":
        reason = f"main 最新提交 CI 未同时通过（{main_reason}）"
        mark_manual(api, comment_api, repo, fresh, reason)
        return "manual", reason

    compare = api.request("GET", f"/repos/{repo}/compare/{main_sha}...{head_sha}")
    if is_behind(compare):
        try:
            update_pr_branch_rebase(repo, number, head_sha, api.token)
            return "rebased", "branch behind base; rebased and waiting for new CI"
        except Exception as exc:  # noqa: BLE001
            reason = f"PR 分支落后于 main 且自动 rebase 失败：{exc}"
            mark_manual(api, comment_api, repo, fresh, reason)
            return "manual", reason

    again = fetch_pr(api, repo, number)
    main_again = fetch_branch_head(api, repo, default_branch)
    head_again = (again.get("head") or {}).get("sha")
    if main_again != main_sha or head_again != head_sha:
        print(
            f"PR #{number}: state changed before merge "
            f"(main {main_sha[:12]}->{main_again[:12]}, head {head_sha[:12]}->{str(head_again)[:12]}); "
            "skipping this run"
        )
        return "waiting", "base or head SHA changed before merge"

    decision, reason = evaluate_static_pr(
        again, allowed_pr_authors, repo, default_branch, paths,
        extra_sensitive_paths=extra_sensitive_paths,
        allowed_release_pr_authors=allowed_release_pr_authors,
    )
    if decision == "ignore":
        print(f"PR #{number}: skipped ({reason})")
        return "skipped", reason
    if decision == "manual":
        mark_manual(api, comment_api, repo, again, reason)
        return "manual", reason

    identity_reason = evaluate_commit_identities(api, repo, again)
    if identity_reason:
        mark_manual(api, comment_api, repo, again, identity_reason)
        return "manual", identity_reason

    if comment_api is None:
        raise RuntimeError(
            f"COMMENT_TOKEN is required to add {AUTOMERGE_LABEL!r} label for PR #{number}"
        )
    had_automerge_label = AUTOMERGE_LABEL in label_names(again)
    ensure_label(
        comment_api,
        repo,
        AUTOMERGE_LABEL,
        color="0e8a16",
        description="Bot auto-merge gate passed",
    )
    if not had_automerge_label:
        add_label(comment_api, repo, number, AUTOMERGE_LABEL)
        print(f"PR #{number}: added {AUTOMERGE_LABEL!r} label after gates passed")

    try:
        result = merge_pull_request(api, repo, number, head_sha)
        if not isinstance(result, dict) or result.get("merged") is not True:
            raise RuntimeError(
                f"merge API did not report merged=true for PR #{number}: {result}"
            )
    except Exception:
        if not had_automerge_label:
            try:
                remove_label(comment_api, repo, number, AUTOMERGE_LABEL)
            except Exception as cleanup_exc:  # noqa: BLE001 - best-effort label cleanup
                print(
                    f"PR #{number}: warning: failed to remove {AUTOMERGE_LABEL!r} after merge failure: {cleanup_exc}",
                    file=sys.stderr,
                )
        raise
    message = (
        f"PR #{number}: labeled and merged via rebase "
        f"(head {head_sha[:12]}, main {main_sha[:12]})"
    )
    print(message)
    return "merged", message


def write_step_summary(lines):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path or not lines:
        return
    try:
        with Path(summary_path).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass


def parse_args():
    parser = argparse.ArgumentParser(description="Auto-merge eligible bot pull requests")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument(
        "--bot-login",
        default=os.environ.get("BOT_LOGIN", ""),
        help="merge bot login; also default allowed PR author when --allowed-pr-authors is empty",
    )
    parser.add_argument(
        "--allowed-pr-authors",
        default=os.environ.get("ALLOWED_PR_AUTHORS", ""),
        help="comma-separated PR author logins allowed for auto-merge; empty defaults to --bot-login",
    )
    parser.add_argument(
        "--allowed-release-pr-authors",
        default=os.environ.get("ALLOWED_RELEASE_PR_AUTHORS", ""),
        help="comma-separated release bot logins allowed to auto-merge valid release PRs",
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
    )
    parser.add_argument("--token", default=os.environ.get("GH_TOKEN", ""))
    parser.add_argument(
        "--comment-token",
        default=os.environ.get("COMMENT_TOKEN", ""),
        help="optional token with issues:write used for manual-approval comments/labels",
    )
    parser.add_argument(
        "--workflow-path",
        default=os.environ.get("CI_WORKFLOW_PATH", DEFAULT_WORKFLOW_PATH),
        help="CI workflow path used to select runs (default: .github/workflows/ci.yml)",
    )
    parser.add_argument(
        "--required-jobs",
        default=os.environ.get("REQUIRED_JOBS", "test"),
        help="comma-separated required CI job names",
    )
    parser.add_argument(
        "--extra-sensitive-paths",
        default=os.environ.get("EXTRA_SENSITIVE_PATHS", ""),
        help="comma-separated additional sensitive repository paths",
    )
    parser.add_argument(
        "--pr-number",
        action="append",
        type=int,
        default=[],
        help="evaluate only this PR number (repeatable; default: all open PRs)",
    )
    return parser.parse_args()


def parse_csv(value):
    return tuple(item.strip() for item in (value or "").split(",") if item.strip())


def resolve_allowed_authors(bot_login, allowed_pr_authors=""):
    authors = parse_csv(allowed_pr_authors)
    if authors:
        return authors
    return (bot_login,) if bot_login else ()


def main():
    args = parse_args()
    if "/" not in args.repo:
        print("bot-automerge failed: --repo must be owner/name", file=sys.stderr)
        return 2
    if not args.bot_login:
        print("bot-automerge failed: --bot-login is required", file=sys.stderr)
        return 2
    allowed_pr_authors = resolve_allowed_authors(args.bot_login, args.allowed_pr_authors)
    if not allowed_pr_authors:
        print("bot-automerge failed: --allowed-pr-authors or --bot-login is required", file=sys.stderr)
        return 2
    allowed_release_pr_authors = parse_csv(args.allowed_release_pr_authors)
    if not args.token:
        print("bot-automerge failed: GH_TOKEN/--token is required", file=sys.stderr)
        return 2
    required_jobs = parse_csv(args.required_jobs)
    if not required_jobs:
        print("bot-automerge failed: --required-jobs must contain at least one job", file=sys.stderr)
        return 2
    workflow_path = args.workflow_path.strip()
    if not workflow_path:
        print("bot-automerge failed: --workflow-path must not be empty", file=sys.stderr)
        return 2
    extra_sensitive_paths = frozenset(parse_csv(args.extra_sensitive_paths))

    api = GitHubAPI(args.api_url, args.token)
    comment_api = None
    if args.comment_token:
        comment_api = GitHubAPI(args.api_url, args.comment_token)

    try:
        default_branch = fetch_default_branch(api, args.repo)
        if args.pr_number:
            pulls = [fetch_pr(api, args.repo, number) for number in args.pr_number]
        else:
            pulls = fetch_open_prs(api, args.repo)
    except APIError as exc:
        print(f"bot-automerge failed: {exc}", file=sys.stderr)
        return 1

    summary = [f"## bot-automerge ({args.repo})", ""]
    failures = []
    for pr in pulls:
        number = pr.get("number") if isinstance(pr, dict) else None
        if not isinstance(number, int):
            continue
        try:
            outcome, reason = evaluate_pull_request(
                api, comment_api, args.repo, default_branch, pr, allowed_pr_authors,
                required_jobs=required_jobs,
                workflow_path=workflow_path,
                extra_sensitive_paths=extra_sensitive_paths,
                allowed_release_pr_authors=allowed_release_pr_authors,
            )
        except Exception as exc:  # noqa: BLE001 - report and continue with other PRs
            failures.append((number, str(exc)))
            summary.append(f"- PR #{number}: **error** — {exc}")
            print(f"PR #{number}: error: {exc}", file=sys.stderr)
            continue
        summary.append(f"- PR #{number}: {outcome} — {reason}")

    write_step_summary(summary)
    if failures:
        print(f"bot-automerge completed with {len(failures)} error(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
