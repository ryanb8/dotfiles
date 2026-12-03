#!/usr/bin/python3
"""PreToolUse guard for Bash: force a permission prompt for dangerous commands.

Matches the command text itself, so it sees through env/uv wrappers, && chains, and heredocs
that prefix-based permission rules miss. That catches honest mistakes, not deliberate
obfuscation. Credential scoping is the real backstop.

Pinned to the system python3 (3.9) so it runs the same regardless of which venv is active.
An error exits 0 without a decision, so a broken guard can't block every Bash call. The exception is
a command mentioning rm, which still asks: the guard is the only deterministic gate on rm.
"""

import json
import os
import re
import subprocess
import sys

MODAL_DEV_ENV = "dev-ryan"

# Global options can sit between `git` and its subcommand (`git -C repo reset --hard`), so every git
# rule matches through them. Values may be quoted (`-c "user.name=A B"`).
_GIT_VALUE = r"""(?:"[^"]*"|'[^']*'|\S+)"""
GIT = (
    r"\bgit(?:\s+(?:"
    rf"-[Cc]\s+{_GIT_VALUE}"
    rf"|--(?:git-dir|work-tree|namespace|config-env)(?:=|\s+){_GIT_VALUE}"
    r"|--[\w-]+(?:=\S+)?"
    r"|-[pP]"
    r"))*\s+"
)

# Checked against each command in a chain separately, so a flag in one command can't
# implicate its neighbour (e.g. `git push && grep -f x`).
SEGMENT_RULES = [
    (r"\bterraform\s+(apply|destroy|import|state)\b", "changes infrastructure with terraform"),
    # The aws rules sit above the generic rm rule so `aws s3 rm` reports the more useful reason.
    (r"\baws\s+s3\s+(rm|rb|mv)\b", "deletes or moves S3 objects"),
    (r"\baws\s+s3\s+sync\b.*\s--delete\b", "deletes S3 objects with sync --delete"),
    (r"\baws\s+\S+\s+(delete|terminate|remove|deregister)-", "deletes or terminates AWS resources"),
    (r"\bgh\s+\S+\s+delete\b", "deletes a GitHub resource"),
    (r"\bgh\s+secret\b", "touches GitHub secrets"),
    (r"\bfind\b.*\s-delete\b", "deletes files with find -delete"),
    (r"\bshutil\.rmtree\(|\bos\.(remove|unlink|rmdir)\(|\.unlink\(", "deletes files from inline Python"),
    (r"\bmodal\s+secret\b", "touches Modal secrets"),
    (r"\bmodal\s+volume\s+delete\b", "deletes an entire Modal volume"),
    (r"(?i)\bdrop\s+(table|database)\b", "drops a database or table"),
    (r"\bfd\b.*\s(-x|-X|--exec|--exec-batch)(?=\s|=|$)", "runs a command on every file fd finds"),
    (r"\brg\b.*\s--pre(?=\s|=|$)", "runs a preprocessor command through rg --pre"),
    (GIT + r"push\b.*\s(--force-with-lease|--force|-f|--delete|-d)(?=\s|=|$)", "force-pushes or deletes a remote branch"),
    # `+branch` force-pushes and `:branch` deletes, with no flag in sight.
    (GIT + r"push\b.*\s[+:]\S", "force-pushes or deletes a remote branch via refspec"),
    (GIT + r"reset\b.*\s--hard\b", "discards uncommitted work with reset --hard"),
    (GIT + r"clean\b", "deletes untracked files with git clean"),
    (GIT + r"branch\b.*\s-D\b", "force-deletes a branch"),
    (GIT + r"stash\s+(drop|clear)\b", "deletes stashed work"),
    (GIT + r"checkout\b.*\s(-f|--force)(?=\s|$)", "discards uncommitted changes with checkout --force"),
    (GIT + r"switch\b.*\s(-f|--force|--discard-changes)(?=\s|$)", "discards uncommitted changes with switch"),
    (GIT + r"worktree\s+remove\b.*\s(-f|--force)(?=\s|$)", "deletes a worktree's uncommitted work with worktree remove --force"),
    # `git rm` refuses to drop local modifications unless forced; short flags combine (`-rf`).
    (GIT + r"rm\b.*\s(-[a-z]*f[a-z]*|--force)(?=\s|$)", "discards uncommitted changes with git rm --force"),
    # The reflog is what makes rewritten branches recoverable, so destroying it is never routine.
    (GIT + r"reflog\s+(expire|delete)\b", "destroys reflog entries"),
    (GIT + r"gc\b.*\s--prune\b", "prunes unreachable commits with gc --prune"),
    (GIT + r"update-ref\b.*\s-d(?=\s|$)", "deletes a ref and its reflog with update-ref -d"),
]

# The only deterministic gate on rm: no settings rule backs it up. Catches it inside wrappers, chains,
# heredocs, `xargs rm`, and with a path prefix (`/bin/rm`). Bare `git rm` is recoverable and
# `modal volume rm` is governed by the Modal environment rule, so both are excluded. Checked after
# SEGMENT_RULES so `aws s3 rm` reports the more useful reason.
RM = re.compile(r"(?<![\w./-])(?<!git )(?<!volume )(?:[\w.~/-]*/)?rm(?=\s|$)")
RM_FLAG = re.compile(r"^(-[rRfdv]+|--(recursive|force|dir|verbose))$")
# Claude Code's per-session scratch space lives at <root>/<project>/<session>/; /tmp is a symlink to
# /private/tmp, so realpath folds both spellings together.
SCRATCH_ROOT = os.path.realpath(f"/private/tmp/claude-{os.getuid()}")
LITERAL_DIR = re.compile(r"^/[\w./+@:-]*$")
LITERAL_NAME = re.compile(r"^[\w.+@:*?-]+$")

MODAL_CLI = re.compile(
    r"\bmodal\s+(run|deploy|serve|shell|launch|volume|app|container|nfs|dict|queue)\b"
)
MODAL_ENV_VALUE = re.compile(r"(?:(?<!\S)(?:-e|--env)(?:\s+|=)|\bMODAL_ENVIRONMENT=)([^\s'\";&|]+)")
# Modal SDK calls in inline Python name their environment as a keyword argument.
MODAL_SDK_ENV_VALUE = re.compile(r"\benvironment_name\s*=\s*[\"']([^\"']+)[\"']")
GIT_RESTORE = re.compile(GIT + r"restore\b")

GIT_CHECKOUT_DISCARDS = re.compile(GIT + r"checkout\b.*\s(--|\.)(?=\s|$)")
# `git checkout <ref> -- <paths>` is the one checkout form that may pass: it discards something only
# when one of its paths has uncommitted, untracked, or ignored content, which `git status` can tell.
# Deliberately anchored on a bare `git checkout`: global options like `-C` change where it runs.
GIT_CHECKOUT_REF_PATHS = re.compile(r"^\s*git\s+checkout\s+([\w./@][\w./@^~-]*)\s+--\s+(\S.*?)\s*$")
# A path is only checkable if the shell passes it to git untouched: no expansion, quoting, or
# redirection. Allowlisted because every denylist so far has missed some shell syntax.
CHECKABLE_PATH = re.compile(r"^(?!-)[\w./+@:-]+$")
# `git status` runs in the hook's cwd, which is where the command starts. Anything that moves where a
# later segment runs, or which repo git targets, makes that the wrong place to check.
CHANGES_CONTEXT = re.compile(r"[()`]|(?<![\w./-])(cd|pushd|popd|export)(?=\s|$)|\bGIT_\w+=")

SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n]")

# `gh api` is allowed by a settings rule, so this is what gates its writes. It reads by default and
# writes with a non-GET method, or with body fields and no method (gh then sends POST). GraphQL always
# POSTs, so there only a mutation writes.
GH_API = re.compile(r"\bgh\s+api\b")
GH_API_METHOD = re.compile(r"(?:\s-[A-Za-z]*X\s*|\s--method(?:\s+|=))(\S*)")
GH_API_BODY = re.compile(r"\s(?:-[A-Za-z]*[fF]\S*|--field|--raw-field|--input)(?=\s|=|$)")
GH_API_GRAPHQL = re.compile(r"(?<!\S)graphql(?!\S)")
# A query read from a file or stdin can't be inspected, so it counts as a possible mutation.
GRAPHQL_MAY_MUTATE = re.compile(r"\bmutation\b|=@|--input\b")
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")


def modal_reason(segment):
    """Modal commands must name dev-ryan explicitly; the default env isn't visible from here."""
    sdk_others = sorted(set(MODAL_SDK_ENV_VALUE.findall(segment)) - {MODAL_DEV_ENV})
    if sdk_others:
        return f"targets Modal environment {', '.join(sdk_others)} from Python, not {MODAL_DEV_ENV}"
    if not MODAL_CLI.search(segment):
        return None
    envs = set(MODAL_ENV_VALUE.findall(segment))
    if not envs:
        return f"runs a Modal command without naming its environment (add -e {MODAL_DEV_ENV})"
    others = sorted(envs - {MODAL_DEV_ENV})
    if others:
        return f"targets Modal environment {', '.join(others)}, not {MODAL_DEV_ENV}"
    return None


def git_restore_reason(segment):
    """`git restore --staged` only unstages; anything touching the worktree discards edits."""
    if not GIT_RESTORE.search(segment):
        return None
    staged_only = re.search(r"\s(--staged|-S)\b", segment) and not re.search(r"\s(--worktree|-W)\b", segment)
    return None if staged_only else "discards uncommitted changes with git restore"


def git_checkout_reason(segment, cwd):
    """Asks unless the checkout provably discards nothing; any doubt asks."""
    if not GIT_CHECKOUT_DISCARDS.search(segment):
        return None
    if cwd and checkout_discards_nothing(segment, cwd):
        return None
    return "discards uncommitted changes with checkout"


def checkout_discards_nothing(segment, cwd):
    match = GIT_CHECKOUT_REF_PATHS.match(segment)
    if not match:
        return False
    paths = match.group(2).split()
    if not all(CHECKABLE_PATH.match(path) for path in paths):
        return False
    try:
        status = subprocess.run(
            # --ignored: checkout overwrites ignored files too. --no-optional-locks: don't contend for
            # index.lock with the agent's own git commands.
            ["git", "--no-optional-locks", "status", "--porcelain", "--ignored", "--untracked-files=all", "--", *paths],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return False
    return status.returncode == 0 and status.stdout == ""


def rm_reason(segment):
    if not RM.search(segment) or removes_only_scratch(segment):
        return None
    return "deletes files with rm"


def removes_only_scratch(segment):
    """A bare `rm` whose every target is a literal path inside a session's scratch space."""
    tokens = segment.split()
    if not tokens or tokens[0] != "rm":
        return False
    targets, flags_done = [], False
    for token in tokens[1:]:
        if not flags_done and token == "--":
            flags_done = True
        elif not flags_done and token.startswith("-"):
            if not RM_FLAG.match(token):
                return False
        else:
            targets.append(token)
    return bool(targets) and all(is_scratch_target(target) for target in targets)


def is_scratch_target(token):
    path = token[1:-1] if len(token) > 1 and token[0] == token[-1] and token[0] in "'\"" else token
    parent, name = os.path.split(path)
    # Globs only in the last component, where every match shares the checked parent. No trailing
    # slash: `rm -r link/` follows a symlink that `rm -r link` would only unlink.
    if not (LITERAL_DIR.match(parent) and LITERAL_NAME.match(name)) or ".." in path.split("/"):
        return False
    # realpath on the parent catches a symlinked directory anywhere along the path.
    rel = os.path.relpath(os.path.realpath(parent), SCRATCH_ROOT)
    # At least <project>/<session> deep, so one delete can't sweep every session's scratch space.
    return not rel.startswith("..") and len(rel.split(os.sep)) >= 2


def gh_api_reason(command):
    for segment in unquoted_segments(command):
        if not GH_API.search(segment):
            continue
        methods = {method.upper() for method in GH_API_METHOD.findall(segment)}
        if methods - {"GET"}:
            return "makes a write request with gh api"
        if GH_API_GRAPHQL.search(segment):
            # The query sits in a quoted field, blanked in the segment, so check the raw command.
            if GRAPHQL_MAY_MUTATE.search(command):
                return "may run a GraphQL mutation with gh api"
        elif not methods and GH_API_BODY.search(segment):
            return "makes a write request with gh api (body fields without -X GET send POST)"
    return None


def unquoted_segments(command):
    """Segments with quoted text blanked, so a `|` inside `--jq '...'` doesn't split one command in
    two. Each quoted string is also scanned as a command, to see inside `bash -c '...'`."""
    for text in [command] + [quoted[1:-1] for quoted in QUOTED.findall(command)]:
        yield from SEGMENT_SPLIT.split(QUOTED.sub("''", text))


def reason_for(command, cwd=None):
    segments = SEGMENT_SPLIT.split(command)
    if CHANGES_CONTEXT.search(command):
        cwd = None
    for segment in segments:
        for pattern, reason in SEGMENT_RULES:
            if re.search(pattern, segment):
                return reason
        reason = (
            rm_reason(segment)
            or modal_reason(segment)
            or git_restore_reason(segment)
            or git_checkout_reason(segment, cwd)
        )
        if reason:
            return reason
    return gh_api_reason(command)


def main():
    command = ""
    try:
        payload = json.load(sys.stdin)
        command = payload.get("tool_input", {}).get("command", "")
        reason = reason_for(command, payload.get("cwd"))
    except Exception:
        # No settings rule backs up the rm check, so a crash still asks on anything mentioning rm.
        reason = "deletes files with rm (the guard errored while checking it)" if RM.search(str(command)) else None
    if reason:
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": f"Guard hook: this command {reason}. Confirm it is intended.",
                }
            },
            sys.stdout,
        )


if __name__ == "__main__":
    main()
