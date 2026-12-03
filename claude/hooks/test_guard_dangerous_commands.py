#!/usr/bin/python3
"""Table test for guard_dangerous_commands.py. Run: /usr/bin/python3 test_guard_dangerous_commands.py"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOK = Path(__file__).with_name("guard_dangerous_commands.py")

# These tests only ever ask the hook for a decision; no command below is ever executed.
UID = os.getuid()
SCRATCH_ROOT = f"/private/tmp/claude-{UID}"
SCRATCH = f"{SCRATCH_ROOT}/proj/session/scratchpad"

SHOULD_ASK = [
    "terraform apply -auto-approve",
    "cd infra && uv run terraform destroy",
    "modal secret create foo BAR=1",
    "modal volume delete -e dev-ryan old_volume",
    'echo hi; psql -c "DROP TABLE users"',
    "fd -e png . out -x rm",
    "fd --exec-batch rm {} .",
    "rg --pre cat foo",
    "git push --force origin feat",
    "git push -f",
    "git push --force-with-lease origin feat",
    "git push -d origin feat",
    "git reset --hard HEAD~1",
    "git clean -fd",
    "git branch -D feat",
    "git checkout -- scripts/x.py",
    "git checkout .",
    # No cwd in the payload, so the guard can't check what the checkout would discard.
    "git checkout main -- scripts/x.py",
    "git restore scripts/x.py",
    "git restore --staged --worktree scripts/x.py",
    "git stash drop",
    "python3 - <<'EOF'\nimport os; os.system('git reset --hard')\nEOF",
    "modal run train.py",
    "modal run -e main train.py",
    "uv run modal deploy --env=main app.py",
    "MODAL_ENVIRONMENT=main modal run x.py",
    "modal volume put -e staging vol a b",
    "modal volume ls -e dev-ryan vol && modal run x.py",
    "env -u X bash -c 'modal run -e prod x.py'",
    # file deletion that dodges the `rm` prefix rule
    "cd out && rm -rf build",
    "bash -c 'rm -rf out'",
    "ls *.tmp | xargs rm",
    "find . -name '*.png' -delete",
    "find . -name '*.png' -exec rm {} +",
    "python3 - <<'EOF'\nimport shutil; shutil.rmtree('out')\nEOF",
    "python3 -c \"import os; os.remove('x.csv')\"",
    "python3 - <<'EOF'\nfrom pathlib import Path\nPath('x.csv').unlink()\nEOF",
    # aws / gh
    "aws s3 rm s3://bucket/key",
    "uv run aws s3 rb s3://bucket",
    "aws s3 sync . s3://bucket --delete",
    "aws ec2 terminate-instances --instance-ids i-123",
    "aws dynamodb delete-table --table-name t",
    "gh repo delete org/repo",
    "gh release delete v1.0",
    "gh secret set API_KEY",
    # gh api writes: explicit non-GET methods, body fields (implicit POST), GraphQL mutations
    "gh api -X POST repos/o/r/issues -f title=x",
    "gh api -XDELETE repos/o/r/hooks/1",
    "gh api --method=PATCH repos/o/r/pulls/1 -f state=closed",
    "gh api --method DELETE repos/o/r/git/refs/heads/feat",
    "gh api repos/o/r/issues/1/comments -f body=hi",
    "gh api repos/o/r/pulls/1/reviews -F event=APPROVE",
    "gh api repos/o/r/pulls/1/comments --raw-field body=hi",
    "gh api repos/o/r/statuses/abc --input payload.json",
    "gh api repos/o/r/pulls/1/comments --jq '.[] | .id' -X POST -f body=x",
    "cd repo && gh api repos/o/r/issues/1/comments -f body=hi",
    "bash -c 'gh api -X POST repos/o/r/issues'",
    'bash -c "gh api repos/o/r --jq \'.a | .b\' -X POST"',
    "gh api graphql -f query='mutation { resolveReviewThread(input: {threadId: \"x\"}) { thread { id } } }'",
    "gh api graphql -F query=@q.graphql",
    "gh api graphql --input body.json",
    # Modal SDK from inline Python
    "python3 - <<'EOF'\nimport modal\nv = modal.Volume.from_name('vol', environment_name='main')\nEOF",
    # git refspec force-push / delete
    "git push origin +feat",
    "git push origin :feat",
    # git commands that discard work or the reflog
    "git checkout -f main",
    "git checkout --force main",
    "git switch -f main",
    "git switch --discard-changes main",
    "git reflog expire --expire=now --all",
    "git reflog delete HEAD@{1}",
    "git gc --prune=now",
    "git worktree remove --force ../wt",
    "git worktree remove -f ../wt",
    "git rm -f scripts/x.py",
    "git rm -rf scripts",
    "git rm --force scripts/x.py",
    "git update-ref -d refs/heads/feat",
    # git global options in front of the subcommand
    "git -C pkg checkout -- inner.py",
    "git -C pkg checkout feature -- inner.py",
    "git -C pkg reset --hard",
    "git -c core.autocrlf=false clean -fd",
    'git -c "user.name=A B" reset --hard',
    "git --git-dir=.git --work-tree=. checkout -f main",
    "git --git-dir .git reset --hard",
    "git --no-pager push --force",
    "git -C pkg restore inner.py",
    "git -C pkg update-ref -d refs/heads/feat",
    "/usr/bin/git reset --hard",
    # rm with a path prefix
    "/bin/rm -rf out",
    "/usr/bin/rm x.csv",
    "ls | xargs /bin/rm",
    # rm that isn't provably confined to a session's scratch space
    f"rm -rf {SCRATCH_ROOT}",
    f"rm -rf {SCRATCH_ROOT}/proj",
    f"rm -rf {SCRATCH_ROOT}/proj/session",
    f"rm -rf {SCRATCH_ROOT}0/proj/session/scratchpad/x",
    f"rm -rf {SCRATCH}/../../../../../../Users/someone/x",
    f"rm -rf {SCRATCH}/x/",
    f"rm -rf {SCRATCH}/*/x",
    f"rm -rf {SCRATCH}/$(whoami)",
    f"rm -rf {SCRATCH}/x 2>/dev/null",
    f"rm -rf {SCRATCH}/x /Users/someone/x",
    f"rm -rf {SCRATCH}/x & rm -rf /etc",
    f"sudo rm -rf {SCRATCH}/x",
    f"rm -i {SCRATCH}/x",
    "rm -rf $D/x",
    f"D={SCRATCH} && rm -rf $D/x",
    "D=$HOME && rm -rf $D",
    "rm -rf ~/x",
    "rm -rf /tmp/other/x",
    "rm -rf relative/x",
]

SHOULD_PASS = [
    "ls -la",
    "terraform plan",
    "modal run -e dev-ryan train.py",
    "modal run --env=dev-ryan train.py",
    "MODAL_ENVIRONMENT=dev-ryan modal volume put vol a b",
    "modal volume rm -e dev-ryan vol /stale",
    "modal volume get -e dev-ryan vol /x .",
    "grep modal README.md",
    "grep -e main file.txt",
    "git commit -m 'fix'",
    "git push origin feat",
    "git push -u origin feat",
    "git restore --staged scripts/x.py",
    "git checkout -b feat",
    "git checkout main",
    "git reset HEAD scripts/x.py",
    "git push origin feat && grep -f patterns.txt log",
    "fd -e py",
    "rg -n 'force' src",
    "git rm scripts/old.py",
    "docker run --rm alpine true",
    "uv run ruff format .",
    "echo arm64",
    "aws s3 ls s3://bucket",
    "gh pr view 12",
    "gh release list",
    "gh pr view 247 --json title,body,state,baseRefName,headRefName,files,reviews,comments,url | head -c 20000",
    "gh api repos/o/r/pulls/247/comments --paginate --jq '.[] | {id, user: .user.login, path, line, body}'",
    "gh api repos/o/r/pulls/1 -X GET",
    "gh api --method=get repos/o/r",
    "gh api -X GET search/issues -f q='repo:o/r is:open'",
    "gh api repos/o/r/contents/README.md -H 'Accept: application/vnd.github.raw'",
    "gh api repos/o/r/pulls/1/comments | grep -F TODO",
    "gh api repos/o/r/pulls | awk -F, '{print $1}'",
    "gh api graphql -f query='query { repository(owner: \"o\", name: \"r\") { pullRequest(number: 1) { reviewThreads(first: 50) { nodes { isResolved } } } } }'",
    "git push origin HEAD:feat",
    "python3 - <<'EOF'\nimport modal\nv = modal.Volume.from_name('vol', environment_name='dev-ryan')\nEOF",
    "git switch main",
    "git gc",
    "git gc --no-prune",
    "git reflog show",
    "git worktree remove ../wt",
    "git worktree list",
    "git rm --cached scripts/x.py",
    "git update-ref refs/heads/feat HEAD",
    "git -C pkg status",
    "git -C pkg log --oneline",
    "git --no-pager log -5",
    "git -C pkg checkout main",
    "git -C pkg restore --staged inner.py",
    "cat .git/config",
    # rm confined to a session's scratch space
    f"rm -rf {SCRATCH}/out",
    f"rm -rf {SCRATCH}",
    f"rm {SCRATCH}/out/*.png",
    f"rm -r -f -- {SCRATCH}/out",
    f'rm -rf "{SCRATCH}/out"',
    f"rm -rf /tmp/claude-{UID}/proj/session/scratchpad/out",
    f"echo a && rm -rf {SCRATCH}/out && echo b",
]

# `git checkout <ref> -- <paths>` in a repo, checked against its state: (setup, command, should ask).
# Each case starts from a repo whose `main` commits clean.py, other.py, pkg/inner.py, and a .gitignore
# ignoring secret.env and build/; its `feature` branch also commits new.py and force-adds secret.env.
CHECKOUT_IN_REPO = [
    ("", "git checkout feature -- clean.py", False),
    ("", "git checkout feature -- clean.py other.py pkg/", False),
    ("", "git checkout feature -- new.py", False),
    ("", "git checkout feature -- clean.py && git status", False),
    ("echo edited > clean.py", "git checkout feature -- clean.py", True),
    ("echo edited > clean.py", "git checkout feature -- other.py clean.py", True),
    ("echo edited > clean.py && git add clean.py", "git checkout feature -- clean.py", True),
    ("echo edited > pkg/inner.py", "git checkout feature -- pkg/", True),
    ("echo untracked > new.py", "git checkout feature -- new.py", True),
    ("mkdir -p fresh && echo untracked > fresh/a.py", "git checkout feature -- fresh/", True),
    ("", "git checkout feature -- .", False),
    ("", 'git commit --allow-empty -qm "split" && git checkout feature -- clean.py', False),
    # Ignored files are overwritten too; ignored build artifacts under a directory ask as a result.
    ("echo local > secret.env", "git checkout feature -- secret.env", True),
    ("mkdir -p build && echo artifact > build/a.o", "git checkout feature -- build/", True),
    # Redirects aren't paths git sees, so the shell can write anywhere with them.
    ("mkdir -p build && echo local > build/out", "git checkout feature -- clean.py >build/out", True),
    ("", "git checkout feature -- clean.py >~/x", True),
    ("", "git checkout feature -- clean.py 2>&1", True),
    # Anything that moves where the checkout runs, or which repo git targets.
    ("echo edited > pkg/inner.py", "(cd pkg && git checkout feature -- inner.py)", True),
    ("echo edited > pkg/inner.py", "(cd pkg; git checkout feature -- inner.py)", True),
    ("", "export GIT_WORK_TREE=pkg; git checkout feature -- inner.py", True),
    ("", "GIT_DIR=other git checkout feature -- clean.py", True),
    # Forms whose effect can't be checked from the command text.
    ("", "git checkout -- clean.py", True),
    ("", "git checkout feature -- *.py", True),
    ("", "git checkout feature -- $FILES", True),
    ("", "git checkout $REF -- clean.py", True),
    ("", "git checkout feature -- 'clean.py'", True),
    ("", "cd pkg && git checkout feature -- inner.py", True),
]


def asks(command, cwd=None):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    out = subprocess.run([str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, check=True).stdout
    return bool(out.strip())


def make_repo(root):
    def sh(script):
        subprocess.run(["sh", "-c", script], cwd=root, check=True, capture_output=True)

    sh(
        "git init -q -b main && git config user.email t@t && git config user.name t"
        " && mkdir pkg && echo a > clean.py && echo b > other.py && echo c > pkg/inner.py"
        " && printf 'secret.env\\nbuild/\\n' > .gitignore"
        " && git add . && git commit -qm base"
        " && git checkout -qb feature && echo n > new.py && echo a2 > clean.py"
        " && echo committed > secret.env && git add -f secret.env && git add . && git commit -qm feature"
        " && git checkout -q main"
    )
    return sh


def scratch_symlink_failures():
    """A symlink inside scratch space must not carry a delete outside it."""
    failures = []
    os.makedirs(SCRATCH_ROOT, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as project, tempfile.TemporaryDirectory() as outside:
        scratch = Path(project, "session", "scratchpad")
        scratch.mkdir(parents=True)
        Path(scratch, "escape").symlink_to(outside)
        cases = [
            (f"rm -rf {scratch}/escape/sub", True),
            # `rm -r` on the link itself only unlinks it.
            (f"rm -rf {scratch}/escape", False),
        ]
        for command, should_ask in cases:
            if asks(command) != should_ask:
                failures.append(("expected ask" if should_ask else "expected pass", f"[symlink] {command}"))
    return failures, 2


def checkout_failures():
    failures = []
    for setup, command, should_ask in CHECKOUT_IN_REPO:
        with tempfile.TemporaryDirectory() as root:
            sh = make_repo(root)
            if setup:
                sh(setup)
            if asks(command, root) != should_ask:
                failures.append(("expected ask" if should_ask else "expected pass", f"[{setup}] {command}"))
    with tempfile.TemporaryDirectory() as not_a_repo:
        if not asks("git checkout feature -- clean.py", not_a_repo):
            failures.append(("expected ask", "[outside a repo] git checkout feature -- clean.py"))
    return failures


failures = [("expected ask", c) for c in SHOULD_ASK if not asks(c)]
failures += [("expected pass", c) for c in SHOULD_PASS if asks(c)]
# Runs the real main() with the checker replaced by one that raises, simulating a bug in the guard.
CRASH_RUNNER = (
    "import sys; sys.path.insert(0, sys.argv[1]); import guard_dangerous_commands as guard\n"
    "def broken(*args): raise RuntimeError('simulated guard bug')\n"
    "guard.reason_for = broken; guard.main()"
)


def crash_failures():
    """When the guard errors, rm must still ask and anything else must pass."""
    cases = [("rm -rf outputs/run_12", True), ("echo a && rm -rf out", True), ("ls -la", False)]
    failures = []
    for command, should_ask in cases:
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        out = subprocess.run(
            [sys.executable, "-c", CRASH_RUNNER, str(HOOK.parent)],
            input=payload,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        if bool(out.strip()) != should_ask:
            failures.append(("expected ask" if should_ask else "expected pass", f"[guard error] {command}"))
    return failures, len(cases)


failures += checkout_failures()
symlink_failures, symlink_total = scratch_symlink_failures()
crash_case_failures, crash_total = crash_failures()
failures += symlink_failures + crash_case_failures
total = len(SHOULD_ASK) + len(SHOULD_PASS) + len(CHECKOUT_IN_REPO) + 1 + symlink_total + crash_total
for kind, command in failures:
    print(f"FAIL ({kind}): {command!r}")
print(f"{total - len(failures)}/{total} passed")
sys.exit(1 if failures else 0)
