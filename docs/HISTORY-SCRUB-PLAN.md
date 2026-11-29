# Plan: remove the art unit number from git history

Written 2026-11-27 (round 2, step 07). Nothing in this plan has been run. No history was rewritten, nothing was
force-pushed, no remote branch was deleted. The owner decides; this file gives what each choice costs.

This file never writes the number itself. It says "the art unit number" and, in commands, `$N`, which the owner
sets in the shell from a file outside the repository. `python -m evalbench.denylist` stays at 0 on the tree.

## 1. What carries it (measured 2026-11-27)

How it was found: `git grep -P` for the number with digit guards on both sides (so it does not match inside
the public application numbers that happen to contain the same four digits, which are file wrappers chosen by rule), `git log --all -G` for every
commit whose diff adds or removes it, a loop over `git rev-list --all` running `git grep` on each commit's tree, and
`git log --all --format=%B` for commit messages. Then the private deny-list scan (section 5) agreed.

- One commit introduced it: `83b46c3` (2026-11-24, "Art search: local full-text prior-art index ..."). Two lines:
  - `src/patentflow/artsearch/scope.py` line 1, the module docstring: "the examiner's classes, art unit" + the number.
  - `benchmarks/artsearch/known_item.py` line 27: the random seed was set to the number.
- No later commit changed those two lines, so every commit after `83b46c3` carries them in its tree:
  92 of the 108 commits in the repository (`83b46c3` itself and the 91 after it on `portfolio-build`).
- No commit message contains it. No tag, no stash.
- Refs that contain `83b46c3`:
  - local: `main` (its tip is `83b46c3`, 4 commits ahead of `origin/main`, never pushed), `evalbench-mvp`,
    `portfolio-build`;
  - on GitHub: `evalbench-mvp` (318de0e) and `portfolio-build` (a70361d, pushed 2026-11-27).
  - `origin/main` (ee2851f) does NOT contain it.
- GitHub side (read with `gh api`, nothing changed): the repository is private, 0 forks, 0 pull requests (so no
  `refs/pull/*` keep old commits alive), 5 Actions runs (main 3, evalbench-mvp 1, portfolio-build 1).

Other forms of the same fact, searched for: "art unit's", "examiner's classes", "art unit" + number, the words
"art unit" anywhere. Found two more lines that say the scope is an art unit's classes without the number:
`src/patentflow/cli.py` line 571 (help text "keep the art unit's CPC classes") and the words "the examiner's
classes" in the same docstring. The other "art unit" hits are the public selection rule in
`benchmarks/prosecution/SELECTION-UNSEEN.md` and `applications_unseen.json` (art units chosen by the formula
center+12 and center+62 in eight technology centers); they do not name the owner's unit.

One weak form remains on purpose: the CPC list itself (`scope.py`, `docs/ART-SEARCH.md`). A reader who knows how the
USPTO assigns classes to units could guess roughly which group of units it covers. It is the code's function, not a
name, and many units share those classes. The owner should decide whether that matters before going public.

## 2. The current tree (fixed in an ordinary commit, step 07)

- `scope.py` docstring now reads "a fixed set of inorganic chemistry and separation classes".
- `cli.py` help now reads "keep the in-scope CPC classes".
- `known_item.py` seed changed to `20261124`. Nothing depended on the old value: the known-item draw was never run
  to completion (`docs/history/AUDIT.md` says so) and no `sentences.json`, `paraphrases.json` or results file was ever
  committed (`git log --all` on those paths is empty). The next draw will pick different documents; that is all.
- `python -m evalbench.denylist` on the tree: `findings: 0` after the fix, `findings: 2` before it (with the number
  in the private list, section 5).

After this commit the number is only in history (92 commit trees, plus the removed lines in the diff of the fix
commit). Rewriting or not, the tree that would be published is clean.

## 3. The options

### Option A: a fresh public repository made from a squashed copy (recommended)

Make a new, separate repository whose first and only commit is today's tree. This repository stays private and
keeps its whole history.

What it breaks or loses:
- Commit hashes cited in the tracked files: 42 distinct hashes are cited; 35 of them are commits at or after
  `83b46c3` and none of the 42 exist in the new repository. Most citations are in docs (`docs/history/BUILD-REPORT.md` 11,
  `docs/prooflayer/EVAL.md` 6, `docs/evalbench/JUDGE.md` 4, and about 25 other files). They become pointers to the
  private history. A one-line note in the public README says so.
- Code that reads old commits: `tests/test_evalbench_adapter_patentflow.py` runs `git show 685a9c5:...` and
  `git show 8607e43:...`; both tests SKIP when the commit is missing (they already do so on a shallow clone), so the
  suite stays green but two comparisons stop running. `benchmarks/evalbench/compare_verifier.py` defaults to
  `OLD_COMMIT = "685a9c5"` and fails there unless it is run with `--old 3`: version 3 is already frozen as
  `benchmarks/evalbench/frozen/verification_v3.py`, so only the default needs to change.
- Run records under `var/evalbench/` store `git_commit`; they are not tracked and are not copied.
- CI history (5 runs) stays with the private repository. The new one starts with none.
- Blame and log: the public repository shows one commit. The story of how the work was done is in the docs, not in
  the log.

What it does not break: this repository, its branches, its CI, every hash cited in it.

Why it is the safest: the old commits are never sent to the new repository, so there is nothing for GitHub to
cache, nothing a fork could hold, and no need to ask GitHub Support for anything.

Commands (run by the owner, or by Claude once the owner says so):

```bash
# 1. a copy of the tracked files only (untracked folders such as benchmarks/finetune/ are not included)
rm -rf /tmp/pf-public && mkdir /tmp/pf-public
git -C ~/Projects/patentflow-agent archive portfolio-build | tar -x -C /tmp/pf-public
cd /tmp/pf-public
git init -b main
git add .
git commit -m "PatentFlow, EvalBench, ProofLayer: first public version (squashed from a private history)"

# 2. verify BEFORE anything leaves the machine (section 5)

# 3. a NEW repository, created private first; changing visibility is a separate, later decision
gh repo create <new-name> --private --source . --push
```

### Option B: `git filter-repo` on this repository, then force-push

Rewrite the two lines in every commit that carries them, keep the rest of the history.

What it breaks:
- Every commit from `83b46c3` on gets a new hash: 92 of 108. The 16 older ones keep theirs (including `origin/main`
  at ee2851f). All 35 cited hashes at or after `83b46c3` stop resolving (same files as in option A); the tests
  above skip, `compare_verifier.py` needs a new `OLD_COMMIT`. One could write a map from old to new hashes
  (`filter-repo` writes `.git/filter-repo/commit-map`) and rewrite the citations in a later commit.
- Force-push to `portfolio-build` and `evalbench-mvp` on GitHub. Anyone else's clone becomes stale and must
  re-clone; a merge from an old clone would bring the old commits back.
- The local, unpushed `main` (tip `83b46c3`) is rewritten too, so the mirror must be made from THIS folder, not
  from GitHub.
- The 5 Actions runs keep pointing at the old hashes. Their logs show hashes, not file contents, but they keep the
  old commits referenced; delete them (`gh run delete`).
- GitHub keeps unreferenced commits reachable by hash for some time after a force-push, and keeps cached views.
  GitHub's own guide for removing sensitive data says to contact GitHub Support to purge them. There are 0 forks
  now; if the repository went public before the purge, a fork or a search cache could keep them for good.
- Rewriting history is not reversible on GitHub once the old commits are purged. Keep a backup mirror offline.

Text replacement, not deletion. Deleting the two files from history (`--path ... --invert-paths`) would make every
old commit fail to import `patentflow.artsearch` and lose the seed's code, while the fact is in two lines only.
Replace the text. The replacement must keep the number inside application numbers untouched, so it is a regex with
digit guards, and it must leave Python that still runs (`SEED = <some number>`):

```bash
pip install git-filter-repo          # a well-known single-file tool; into a throwaway venv, not .venv
N=$(cat ~/.config/patentflow/art_unit_number.txt)   # the owner creates this file; never commit it
cat > ~/.config/patentflow/scrub-replacements.txt <<EOF
regex:the examiner's classes, art unit (?<![0-9])${N}(?![0-9])==>a fixed set of inorganic chemistry and separation classes
regex:SEED = (?<![0-9])${N}(?![0-9])==>SEED = 20261124
regex:keep the art unit's CPC classes==>keep the in-scope CPC classes
regex:(?<![0-9])${N}(?![0-9])==>[removed]
EOF
# The last line is a safety net for any copy not caught by the first three; section 1 found none.

backup=~/patentflow-backup-$(date +%Y%m%d).git
git clone --mirror ~/Projects/patentflow-agent "$backup"          # untouched backup, keep offline
git clone --mirror ~/Projects/patentflow-agent /tmp/pf-rewrite.git
cd /tmp/pf-rewrite.git
git filter-repo --replace-text ~/.config/patentflow/scrub-replacements.txt \
                --replace-message ~/.config/patentflow/scrub-replacements.txt
# verify (section 5) on a clone of /tmp/pf-rewrite.git, THEN, only with the owner's word:
git remote add origin https://github.com/<owner>/patentflow-agent.git
git push --force origin portfolio-build evalbench-mvp
gh run list --limit 100 --json databaseId --jq '.[].databaseId' | xargs -n1 gh run delete
# then ask GitHub Support to remove cached views and unreferenced commits (their sensitive-data guide)
```

Afterwards this working folder must be replaced by a fresh clone (or every branch reset to the rewritten one),
because its old objects would bring the number back with the next push.

### Option C: leave history as it is, keep the repository private

Costs nothing and breaks nothing. The repository can never go public as it is. The README and case study can still
be shown through option A later.

## 4. Recommendation

Option A. It is the only one with no step that can fail in public: the old commits never leave this machine for the
new repository, there is no force-push, nothing to ask GitHub to purge, and this private repository keeps its
history, its CI runs and every cited hash. Its cost is that the public copy has one commit and its cited hashes point
into a history the reader cannot see; for a portfolio that is acceptable, and the docs already tell the story.

Before making the copy: change the default of `compare_verifier.py` from commit `685a9c5` to the frozen version 3
(`--old 3` already works), and add the README note about cited hashes. Decide about the
CPC list (section 1, last paragraph). Run section 5 on the copy. Then create the new repository private; making it
public is one more decision after a look at it on GitHub.

## 5. How to verify nothing is left

The number is now in the private deny-list (`~/.config/patentflow/evalbench_denylist.txt`, outside the repository),
and the deny-list matches a short number only when it stands alone (`src/evalbench/denylist.py` `_term_pattern`,
test `test_a_short_number_matches_only_on_its_own`). So the deny-list itself is the check:

```bash
# on a FRESH clone of what would be published (not on the working folder)
rm -rf /tmp/pf-check && git clone <the new or rewritten repository> /tmp/pf-check
cd /tmp/pf-check
git rev-list --all --count                         # option A: 1
~/Projects/patentflow-agent/.venv/bin/python -m evalbench.denylist --history   # must say findings: 0 twice
N=$(cat ~/.config/patentflow/art_unit_number.txt)
git log --all -p | grep -cP "(?<![0-9])${N}(?![0-9])"                   # 0
git log --all --format=%B | grep -cP "(?<![0-9])${N}(?![0-9])"          # 0 (the deny-list does not read messages)
git log --all -p | grep -ci -E "art unit's|examiner's classes"          # 0
```

Measured on this repository today: `evalbench.denylist --history` says `history scanned; findings: 2`, both in
commit `83b46c3`, the two lines of section 1. A clean result on the published copy is the pass mark.

### Also in history: the author address (found by step 08 of round 2)

Every commit made on this machine records the git `user.email` as its author and committer. That address is a personal
one. Before the step 08 push it was on 86 of the 92 commits reachable from `origin/portfolio-build` and 7 of the 13 on
`origin/main`. The deny-list does not read
author fields, so the checks above do not see it. Option B would keep it unless the rewrite also maps the author
(`git filter-repo --mailmap`). Option A drops it only if the one new commit is made with a different address, for
example GitHub's noreply address set for that commit alone:

```bash
git -c user.email=<id>+<login>@users.noreply.github.com commit -m "..."
git log --all --format='%ae %ce' | sort -u      # must show only the noreply address
```
