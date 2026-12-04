#!/usr/bin/env zsh

################################################################################
# Git Workflow Helpers
#
# Opinionated Git workflow tools that organize repos and worktrees in a
# consistent directory structure: ~/src/<host>/<org>/<repo>
#
# Main Features:
#
# - gclone / git clone
#   Auto-organizes cloned repos into ~/src/<host>/<org>/<repo> structure.
#   Works with both SSH and HTTPS URLs. Overrides standard git clone behavior
#   (use --run-raw-clone flag to bypass if needed).
#
# - gwt-new
#   Creates new worktrees in organized structure under
#   ~/src/<host>/<org>/worktrees/<repo>/<worktree-name>, then runs gwt-setup.
#
# - gwt-setup
#   Sets up the current worktree: links the paths the primary checkout lists in
#   .worktree-shared, runs its .worktree-setup hook if it has one, then allows
#   the worktree's .envrc.
#
# - gwt-rm
#   Removes a worktree by name. Supports --force.
#
# - gwt-list
#   Lists all worktrees for the current repository with branch info.
#
# - gwt-cd (alias: cdwt)
#   Navigate to worktrees by name with tab completion.
#
# Run any command with --help to see usage and related commands.
################################################################################

# Shared help footer for all git workflow commands
_gwt-related-commands() {
    echo ""
    echo "Related commands:"
    echo "  gclone    Clone repos into organized ~/src/<host>/<org>/<repo> structure"
    echo "  gwt-new   Create a new worktree"
    echo "  gwt-setup Set up the current worktree (env, deps)"
    echo "  gwt-rm    Remove a worktree"
    echo "  gwt-list  List worktrees for current repo"
    echo "  gwt-cd    Navigate to a worktree by name (alias: cdwt)"
}

# Top-level entry point for discoverability
gwt() {
    echo "Git workflow commands:"
    _gwt-related-commands
}

# Git Clone with organized structure
gclone() {
    if [[ "$1" == "--help" || "$1" == "-h" ]]; then
        echo "Usage: gclone <repo_url> [git-clone-options...]"
        echo ""
        echo "Clones a repo into ~/src/<host>/<org>/<repo> structure."
        echo "Also overrides 'git clone' (use --run-raw-clone to bypass)."
        echo ""
        echo "Examples:"
        echo "  gclone git@github.com:org/repo.git"
        echo "  gclone https://github.com/org/repo.git"
        echo "  git clone git@github.com:org/repo.git          # same as gclone"
        echo "  git clone --run-raw-clone git@github.com:o/r   # bypass"
        _gwt-related-commands
        return 0
    fi

    local url="$1"
    shift  # Remove URL from args, rest are git clone options

    if [[ -z "$url" ]]; then
        echo "Usage: gclone <repo_url> [git-clone-options...]"
        echo "       gclone --help for more info"
        return 1
    fi

    # Check for --bare flag and warn
    for arg in "$@"; do
        if [[ "$arg" == "--bare" || "$arg" == "-bare" ]]; then
            echo "Error: --bare conflicts with this workflow (expects full clones)"
            echo "Use 'git clone --bare --run-raw-clone' directly if you really need a bare repo"
            return 1
        fi
    done

    # Parse the URL to extract host, org, and repo
    local host org repo

    # SSH format: git@github.com:org/repo.git
    if [[ "$url" =~ ^git@([^:]+):([^/]+)/([^/]+)(\.git)?$ ]]; then
        host="${match[1]}"
        org="${match[2]}"
        repo="${match[3]}"
    # HTTPS format: https://github.com/org/repo.git
    elif [[ "$url" =~ ^https?://([^/]+)/([^/]+)/([^/]+)(\.git)?$ ]]; then
        host="${match[1]}"
        org="${match[2]}"
        repo="${match[3]}"
    else
        echo "Error: Unable to parse URL: $url"
        echo "Expected format:"
        echo "  SSH: git@host.com:org/repo.git"
        echo "  HTTPS: https://host.com/org/repo.git"
        echo ""
        echo "Please update the regex in gclone() to support this URL format"
        return 1
    fi

    # Remove .git suffix if present
    repo="${repo%.git}"

    # Simplify host (remove www., convert to simple name)
    host="${host#www.}"
    # NOTE: Using first part of hostname only (github.com -> github)
    # Risk: Different hosts with same prefix collide (e.g., github.com and github.enterprise.corp)
    # Acceptable for personal use with public hosts; avoid for environments with multiple private Git hosts
    host="${host%%.*}"  # Take first part: github.com -> github

    local target_dir="$HOME/src/$host/$org/$repo"

    # Check if already cloned
    if [[ -d "$target_dir" ]]; then
        echo "Already cloned at: $target_dir"
        echo "cd-ing to location"
        cd "$target_dir"
        return 0
    fi

    # Create parent directories
    mkdir -p "$(dirname "$target_dir")"

    # Clone the repo with any additional options
    echo "Cloning to: $target_dir"
    command git clone "$url" "$target_dir" "$@"
    cd "$target_dir"
}
alias gitclone=gclone

# Zsh completion for gclone - delegates to git clone completion
_gclone() {
    # Set up completion context to look like git clone
    local -a git_args
    git_args=(clone "${words[@]:1}")

    # Use git's completion system
    _git-clone
}

compdef _gclone gclone

# Override git command to intercept clone
git() {
    if [[ "$1" == "clone" ]]; then
        shift  # remove 'clone'

        # Check for --run-raw-clone flag or GIT_CLONE_RAW env var
        local run_raw=false
        local -a args

        if [[ -n "$GIT_CLONE_RAW" ]]; then
            run_raw=true
        fi

        for arg in "$@"; do
            if [[ "$arg" == "--run-raw-clone" ]]; then
                run_raw=true
            else
                args+=("$arg")
            fi
        done

        if [[ "$run_raw" == "true" ]]; then
            echo "Running raw git clone..."
            command git clone "${args[@]}"
        else
            gclone "${args[@]}"
        fi
    else
        # Pass through all other git commands
        command git "$@"
    fi
}

# Completion for git wrapper
_git_wrapper() {
    if [[ "${words[2]}" == "clone" ]]; then
        # Use gclone completion for git clone
        words[1]=gclone
        _gclone
    else
        # Use standard git completion for everything else
        _git
    fi
}

compdef _git_wrapper git

# === Git worktree management ===
# ASSUMPTION: These functions opinionatedly clone and create worktrees for git.
# They are organizes them in ~/src/<host>/<org>/<repo> structure.
# Worktres are created under ~/src/<host>/<org>/worktrees/<repo>/<worktree-name>
# They may not work correctly for repos cloned using standard git clone or worktrees in other locations.

# The repo's main checkout, from anywhere in it or its worktrees; git lists it first.
_gwt-primary-root() {
    git worktree list --porcelain 2>/dev/null | awk '/^worktree / { print substr($0, 10); exit }'
}

# Create a new worktree for the current repo.
gwt-new() {
    if [[ "$1" == "--help" || "$1" == "-h" ]]; then
        echo "Usage: gwt-new <worktree-name> [new-branch] [base-branch] [--no-setup]"
        echo ""
        echo "Creates a new worktree under ~/src/<host>/<org>/worktrees/<repo>/,"
        echo "then runs gwt-setup in it (skip with --no-setup)."
        echo ""
        echo "Defaults:"
        echo "  new-branch:  same as worktree-name"
        echo "  base-branch: current branch (HEAD)"
        echo ""
        echo "Examples:"
        echo "  gwt-new my-feature                 # Worktree + branch 'my-feature' from current"
        echo "  gwt-new wt-dir my-branch           # Worktree 'wt-dir', branch 'my-branch'"
        echo "  gwt-new wt-dir my-branch main      # Explicitly base on 'main'"
        echo "  gwt-new my-feature --no-setup      # Bare worktree, no setup"
        _gwt-related-commands
        return 0
    fi

    local run_setup=true
    local -a positional
    for arg in "$@"; do
        if [[ "$arg" == "--no-setup" ]]; then
            run_setup=false
        else
            positional+=("$arg")
        fi
    done

    local worktree_name="${positional[1]}"
    local branch_name="${positional[2]:-$worktree_name}"  # Default to worktree name
    local base_branch="${positional[3]:-HEAD}"             # Default to current branch

    if [[ -z "$worktree_name" ]]; then
        echo "Usage: gwt-new <worktree-name> [new-branch] [base-branch] [--no-setup]"
        echo "       gwt-new --help for more info"
        return 1
    fi

    # The primary checkout, not --show-toplevel: from inside a worktree that's the
    # worktree's own path, which doesn't parse as ~/src/<host>/<org>/<repo>.
    local repo_root
    repo_root=$(_gwt-primary-root)

    if [[ -z "$repo_root" ]]; then
        echo "Error: Not inside a git repository"
        return 1
    fi

    # Extract repo info from path
    # Expected format: ~/src/<host>/<org>/<repo>
    local rel_path="${repo_root#$HOME/src/}"
    local path_parts=("${(@s:/:)rel_path}")

    if [[ ${#path_parts[@]} -lt 3 ]]; then
        echo "Error: Repository not in expected format ~/src/<host>/<org>/<repo>"
        echo "Current path: $repo_root"
        return 1
    fi

    local host="${path_parts[1]}"
    local org="${path_parts[2]}"
    local repo="${path_parts[3]}"

    local worktree_dir="$HOME/src/$host/$org/worktrees/$repo/$worktree_name"

    if [[ -d "$worktree_dir" ]]; then
        echo "Error: Worktree already exists at $worktree_dir"
        return 1
    fi

    # Create worktree directory structure
    mkdir -p "$(dirname "$worktree_dir")"

    # Create the worktree with new branch based on base branch
    echo "Creating worktree: $worktree_dir"
    echo "New branch: $branch_name (based on $base_branch)"
    git worktree add -b "$branch_name" "$worktree_dir" "$base_branch" || return 1

    # Set up before entering: direnv's chpwd hook would otherwise load the .envrc
    # while it's still blocked and its venv doesn't exist. `cd -q` skips chpwd hooks.
    if [[ "$run_setup" == "true" ]]; then
        (cd -q "$worktree_dir" && gwt-setup) || echo "Worktree created, but setup failed. Fix it, then rerun gwt-setup."
    fi
    cd "$worktree_dir"
}

# Set up the current worktree. Per-repo config lives in the primary checkout, ignored
# by the global gitignore so no repo has to commit it: .worktree-shared lists paths
# to share, and an executable .worktree-setup holds any other steps (safe to rerun).
gwt-setup() {
    if [[ "$1" == "--help" || "$1" == "-h" ]]; then
        echo "Usage: gwt-setup"
        echo ""
        echo "Sets up the current worktree:"
        echo "  1. Symlinks each path listed in <primary checkout>/.worktree-shared"
        echo "     (one per line, # comments) to the primary's copy, and ignores the"
        echo "     link through the repo's info/exclude. Existing files are left alone."
        echo "     Linked directories are added to the worktree's"
        echo "     .claude/settings.local.json additionalDirectories."
        echo "  2. Runs <primary checkout>/.worktree-setup if it's executable, with"
        echo "     PRIMARY_ROOT and WORKTREE_ROOT set."
        echo "  3. Runs 'direnv allow' if the worktree has an .envrc."
        echo "Safe to rerun. gwt-new runs it automatically."
        _gwt-related-commands
        return 0
    fi

    local worktree_root primary_root
    worktree_root=$(git rev-parse --show-toplevel 2>/dev/null)

    if [[ -z "$worktree_root" ]]; then
        echo "Error: Not inside a git repository"
        return 1
    fi

    primary_root=$(_gwt-primary-root)

    # Before the hook: its steps may read shared files such as .env.
    _gwt-link-shared "$primary_root" "$worktree_root"

    local hook="$primary_root/.worktree-setup"
    if [[ -x "$hook" ]]; then
        echo "Running $hook"
        PRIMARY_ROOT="$primary_root" WORKTREE_ROOT="$worktree_root" "$hook" || return 1
    elif [[ -e "$hook" ]]; then
        echo "Warning: $hook isn't executable; skipping it (chmod +x to enable)"
    fi

    # direnv approves each .envrc by path, so every new worktree starts blocked.
    if [[ -f "$worktree_root/.envrc" ]] && command -v direnv >/dev/null; then
        direnv allow "$worktree_root"
    fi
}

# Ignoring through info/exclude keeps the ignore personal: it lives in the shared .git
# directory, covers every worktree, and is never committed.
_gwt-link-shared() {
    local primary_root="$1" worktree_root="$2"
    local list="$primary_root/.worktree-shared"
    [[ -f "$list" && "$primary_root" != "$worktree_root" ]] || return 0

    local exclude
    exclude="$(git -C "$worktree_root" rev-parse --path-format=absolute --git-common-dir)/info/exclude"
    mkdir -p "${exclude:h}"

    local p
    local -a linked_dirs
    while IFS= read -r p || [[ -n "$p" ]]; do
        [[ -z "$p" || "$p" == \#* ]] && continue
        if [[ -e "$primary_root/$p" && ! -e "$worktree_root/$p" && ! -L "$worktree_root/$p" ]]; then
            mkdir -p "$worktree_root/${p:h}"
            ln -s "$primary_root/$p" "$worktree_root/$p" && echo "Linked $p"
        fi
        # A leading slash anchors to the repo root; no trailing slash, so it matches a symlink.
        if [[ -L "$worktree_root/$p" ]] && ! grep -qxF "/$p" "$exclude" 2>/dev/null; then
            [[ -s "$exclude" && -n "$(tail -c1 "$exclude")" ]] && echo >> "$exclude"
            echo "/$p" >> "$exclude"
        fi
        [[ -L "$worktree_root/$p" && -d "$worktree_root/$p" ]] && linked_dirs+=("$primary_root/$p")
    done < "$list"

    _gwt-allow-in-claude "$worktree_root" "${linked_dirs[@]}"
}

# Claude Code asks before writing outside the session's directory, and a write through
# a shared link lands in the primary checkout. Listing the link targets as additional
# directories in the worktree's own (globally ignored) settings makes them part of the
# workspace. Adds entries only; everything else in the file is kept.
_gwt-allow-in-claude() {
    local worktree_root="$1"; shift
    (( $# )) || return 0
    if ! command -v jq >/dev/null; then
        echo "Warning: jq not found; Claude Code will ask before writing to shared paths"
        return 0
    fi

    local settings="$worktree_root/.claude/settings.local.json"
    mkdir -p "${settings:h}"
    [[ -s "$settings" ]] || echo '{}' > "$settings"

    local updated
    updated=$(jq --args '
        (.permissions.additionalDirectories // []) as $have
        | .permissions.additionalDirectories = $have + ($ARGS.positional - $have)
    ' "$@" < "$settings") || { echo "Warning: couldn't update $settings; left unchanged"; return 0; }
    print -r -- "$updated" > "$settings"
}

# List worktrees for current repo
gwt-list() {
    if [[ "$1" == "--help" || "$1" == "-h" ]]; then
        echo "Usage: gwt-list"
        echo ""
        echo "Lists all worktrees for the current repository with branch info."
        _gwt-related-commands
        return 0
    fi

    local repo_root
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null)

    if [[ -z "$repo_root" ]]; then
        echo "Error: Not inside a git repository"
        return 1
    fi

    echo "Worktrees:"
    echo ""

    # Get all worktrees from git
    #TODO - I haven't double checked claude's awk here.
    git worktree list --porcelain | awk '
        /^worktree / {
            path = substr($0, 10)
            n = split(path, parts, "/")
            name = parts[n]
        }
        /^branch / {
            branch = substr($0, 8)
            gsub(/^refs\/heads\//, "", branch)
        }
        /^detached/ {
            branch = "(detached)"
        }
        /^$/ {
            if (path) {
                printf "  %-20s %-30s %s\n", name, branch, path
            }
            path = ""; branch = ""; name = ""
        }
    '
}

# Remove a worktree
gwt-rm() {
    if [[ "$1" == "--help" || "$1" == "-h" ]]; then
        echo "Usage: gwt-rm <worktree-name> [--force]"
        echo ""
        echo "Removes a worktree by name or path. Tab completion supported."
        echo "Use --force to remove even with uncommitted changes."
        _gwt-related-commands
        return 0
    fi

    local force=false
    local target=""

    for arg in "$@"; do
        if [[ "$arg" == "--force" || "$arg" == "-f" ]]; then
            force=true
        else
            target="$arg"
        fi
    done

    if [[ -z "$target" ]]; then
        echo "Usage: gwt-rm <worktree-name> [--force]"
        echo "       gwt-rm --help for more info"
        return 1
    fi

    local repo_root
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null)

    if [[ -z "$repo_root" ]]; then
        echo "Error: Not inside a git repository"
        return 1
    fi

    local worktree_path="$target"
    if [[ "$target" != */* ]]; then
        # Resolve basename to path using git worktree list
        local -a matches
        matches=($(git worktree list --porcelain | awk -v target="$target" '
            /^worktree / {
                path = substr($0, 10)
                n = split(path, parts, "/")
                name = parts[n]
                if (name == target) {
                    print path
                }
            }
            /^$/ { path = "" }
        '))

        if [[ ${#matches[@]} -eq 0 ]]; then
            echo "Error: Worktree '$target' not found"
            echo ""
            echo "Available worktrees:"
            gwt-list
            return 1
        elif [[ ${#matches[@]} -gt 1 ]]; then
            echo "Error: Multiple worktrees named '$target' found:"
            printf '  %s\n' "${matches[@]}"
            return 1
        fi

        worktree_path="${matches[1]}"
    else
        # Full path provided — verify it's a registered worktree
        local registered
        registered=$(git worktree list --porcelain | awk -v path="$target" '
            /^worktree / { if (substr($0, 10) == path) print "yes" }
        ')
        if [[ "$registered" != "yes" ]]; then
            echo "Error: '$target' is not a registered worktree"
            echo ""
            echo "Available worktrees:"
            gwt-list
            return 1
        fi
    fi

    # Block removal if cwd is inside the worktree
    if [[ "$PWD" == "$worktree_path" || "$PWD" == "$worktree_path"/* ]]; then
        echo "Error: Can't remove worktree you're currently in: $worktree_path"
        echo "cd out of it first, then retry."
        return 1
    fi

    if [[ "$force" == "true" ]]; then
        git worktree remove --force "$worktree_path"
    else
        git worktree remove "$worktree_path"
    fi
}

# Change to a worktree directory
gwt-cd() {
    if [[ "$1" == "--help" || "$1" == "-h" ]]; then
        echo "Usage: gwt-cd <worktree-name>"
        echo ""
        echo "Navigate to a worktree by name (tab completion supported)."
        echo "Also accepts a full path."
        echo "Alias: cdwt"
        _gwt-related-commands
        return 0
    fi

    local target="$1"

    if [[ -z "$target" ]]; then
        echo "Usage: gwt-cd <worktree-name>"
        echo "       gwt-cd --help for more info"
        return 1
    fi

    local repo_root
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null)

    if [[ -z "$repo_root" ]]; then
        echo "Error: you're not inside a git repo or a worktree"
        return 1
    fi

    # If target contains /, treat as full path
    if [[ "$target" == */* ]]; then
        if [[ -d "$target" ]]; then
            cd "$target"
        else
            echo "Error: Directory not found: $target"
            return 1
        fi
        return 0
    fi

    # Extract worktree paths and match on basename
    local -a matches
    matches=($(git worktree list --porcelain | awk -v target="$target" '
        /^worktree / {
            path = substr($0, 10)
            n = split(path, parts, "/")
            name = parts[n]
            if (name == target) {
                print path
            }
        }
        /^$/ { path = "" }
    '))

    if [[ ${#matches[@]} -eq 0 ]]; then
        echo "Error: Worktree '$target' not found"
        echo ""
        echo "Available worktrees:"
        gwt-list
        return 1
    elif [[ ${#matches[@]} -gt 1 ]]; then
        echo "Error: Multiple worktrees named '$target' found:"
        printf '  %s\n' "${matches[@]}"
        return 1
    else
        cd "${matches[1]}"
    fi
}

alias cdwt=gwt-cd

# Zsh completion for gwt-cd
_gwt-cd() {
    local repo_root
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null)

    if [[ -z "$repo_root" ]]; then
        return 0
    fi

    # Get all worktree basenames from git
    local -a worktrees
    worktrees=($(git worktree list --porcelain | awk '
        /^worktree / {
            path = substr($0, 10)
            n = split(path, parts, "/")
            name = parts[n]
            print name
        }
    '))

    _describe 'worktree' worktrees
}

compdef _gwt-cd gwt-cd
compdef _gwt-cd cdwt

# Zsh completion for gwt-new
_gwt-new() {
    local repo_root
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null)

    if [[ -z "$repo_root" ]]; then
        return 0
    fi

    case $CURRENT in
        2)
            # First arg: worktree name - no completion (user types it)
            _message 'worktree name'
            ;;
        3)
            # Second arg: new branch name - show hint but allow free input
            _message 'new branch name (defaults to worktree name)'
            ;;
        4)
            # Third arg: base branch - complete from existing branches
            local -a branches
            branches=($(git branch --format='%(refname:short)' 2>/dev/null))
            _describe 'base branch (defaults to current)' branches
            ;;
    esac
}

compdef _gwt-new gwt-new
compdef _gwt-cd gwt-rm
