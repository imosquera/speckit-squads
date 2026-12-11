---
description: "Execute tasks.md inside the feature's dedicated worktree"
argument-hint: "Optional implementation guidance or task filter"
compatibility: "Requires spec-kit project structure with .specify/ directory"
strategy: "wrap"
metadata:
  author: "beadbits"
  source: ".specify/presets/worktree-isolation/commands/speckit.implement.md"
user-invocable: true
disable-model-invocation: false
---

## Wrapper Layer

This preset wraps `/speckit-implement` (and any inner wrapper the core-flow seam
expands to). It adds exactly one thing: it `cd`s into the feature's dedicated
worktree before any filesystem write performed by the flow below. It does not
change how tasks are executed.

It is deliberately the **outermost** layer on `/speckit-implement`, so the `cd`
happens before any other layer reads or writes a file. See the ordering contract
in the root `README.md`.

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

### 0. cd into the feature's worktree (MANDATORY — Feature-Work Isolation)

Per the project constitution's Feature-Work Isolation principle
(`.specify/memory/constitution.md`),
/speckit-implement MUST execute with the agent's cwd set to the feature's worktree.
This step runs BEFORE any filesystem write performed by the rest of this
outline.

1. Resolve the current branch with `git rev-parse --abbrev-ref HEAD`. If the
   cwd is not inside a git worktree, ERROR with:
   "Cannot resolve feature: not inside a git worktree.
   Run /speckit-git-feature to create the feature branch and worktree."
   Do NOT proceed.

   Do NOT read `worktree_path` from `.specify/feature.json`. That field no
   longer exists, and no path is ever resolved from that file: it is per-worktree
   state whose `source_issue` is the only key our tooling reads (`feature_directory`
   is written there for core Spec Kit's own resolver). Back when the file was
   tracked, the recorded path named the *previous* feature's worktree in any fresh
   worktree (issue #33).

2. Let `WT` be the worktree whose branch matches the current branch, found via
   `git worktree list --porcelain`. When the cwd is already inside that
   worktree, `WT` is `git rev-parse --show-toplevel`.

3. If no worktree matches the current branch:
   Emit a single-sentence warning:
   "This feature has no dedicated worktree (it is checked out in the main
   working tree). Proceeding in the current cwd; Feature-Work Isolation is
   not enforced for this invocation."
   Then proceed in the current cwd. Skip steps 4–6.

4. If `WT` is non-null but the directory does NOT exist on disk:
   The recorded path is machine-local (e.g. created in another clone or by
   another author) and is meaningless here. Emit a single-sentence warning:
   "Recorded worktree_path '<WT>' does not exist on disk (likely a path from
   another clone). Proceeding in the current cwd; Feature-Work Isolation is
   not enforced for this invocation."
   Then proceed in the current cwd. Skip steps 5–6.

5. If `WT` is non-null, exists on disk, and matches the current cwd
   (resolved to absolute path), proceed silently — no cd needed.

6. Otherwise (`WT` is non-null, exists, and differs from cwd):
   Prefix every subsequent shell invocation that has to *run* in the
   worktree (build, test, lint, git, project scripts) with
   `cd "<WT>" && ...` so the cd is visible in the session log. All
   filesystem writes performed by the rest of this outline land inside
   the worktree. The prefix is for running commands only — reading and
   editing files follows the rule below, whose absolute paths under
   `<WT>` are the audit record for those.

### File reads and edits (MANDATORY — every step below, every subagent)

**Edit with Edit/Write and read with Read, never a `python3 -` heredoc or
`sed -n`. Use absolute paths, not a `cd <worktree> &&` prefix.**

- An edit scripted as `python3 - <<'PY' … s.replace(old, new) … PY` re-sends
  the whole old and new text, and a `str.replace` that matches nothing fails
  silently: the file is unchanged and the step "succeeds". Edit refuses when
  its target text is absent.
- `sed -n`, `cat`, `head`/`tail` and `grep -n` behind a `cd` are a Read
  (or the harness's search tool) on an absolute path under `<WT>`.
- Copy the bold rule verbatim into every subagent prompt this command
  dispatches, together with the absolute `<WT>` path — a subagent inherits
  neither this text nor a cwd it can rely on (issue #110).

### End cd-block (Feature-Work Isolation enforcement complete)

### Core Flow

Everything below runs with the cwd established above. Every command the core
flow runs in the worktree inherits the `cd "<WT>" && ...` prefix from step 6 when
one was required; file reads and edits use Read/Edit/Write on absolute paths.

{CORE_TEMPLATE}

## Feature-Work Isolation compliance note

This preset exists to cover the resume case for `/speckit-implement`: a session that
starts outside the feature's worktree. The substantive operational behaviour it adds
beyond the stock `speckit-implement` skill is:

1. Resolving the feature's worktree from `git worktree list` by the current branch.
2. `cd`-ing into that path before any filesystem write performed by the implement outline.
   Commands run behind the `cd`; file reads and edits go through Read/Edit/Write on
   absolute paths under the worktree, never a `python3 -` heredoc or `sed -n` (issue #110).
3. Falling back to the current cwd (with a warning) when no worktree matches — e.g. the
   branch is checked out in the main working tree.

Deriving the path from git rather than reading a recorded `worktree_path` is deliberate:
that field was a machine-local absolute path committed to `.specify/feature.json`, so a
fresh clone aborted on a path it could never have, and a fresh worktree inherited the
previous feature's path outright (issue #33).

This preset never creates a worktree. A missing worktree directory degrades to the
current cwd rather than erroring, so implementation stays portable across clones.
