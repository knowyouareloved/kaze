# AGENTS.md: how an automated session picks up the next day

This repo is a 60-day build (day 01 = 2026-12-06, day 60 = 2027-02-03). A scheduled session may run once a day to do that day's step if Hiro hasn't already done it with a human-in-the-loop session. Follow this exactly.

## 0. How work flows (pull requests)
Since day 03 every day ships as a **pull request**, never as a direct push to `main`:

- branch: `day-NN-<short-slug>` (e.g. `day-03-fetch-edinet`)
- the day's GitHub issue is titled `day NN: <task title>`; the PR body says `Closes #<issue>` if the issue exists
- **Hiro reviews and merges.** Merging is his daily review habit, so an agent never merges a day PR itself.
- if the previous day's branch is **not merged yet**, branch from that previous day branch (stacked days are fine; when Hiro merges the newest PR, the older ones come along). Otherwise branch from `main`.

## 1. Decide whether to do anything
1. `git fetch origin` and list remote branches `origin/day-*`. The latest day is the highest `NN` across `main`'s `LOG.md` **and** any `day-NN-*` branch.
2. Read `LOG.md` on that latest branch (or `main`). Find the highest `**day NN · YYYY-MM-DD**` entry.
3. If an entry already exists with **today's date** (Europe/Madrid), **stop. Do nothing.** One day = one step.
4. Otherwise the task is day `NN+1` in `ROADMAP.md`. If `NN` is 60, stop: the project is done.

## 2. Do the day's task completely
- Read the day's row in `ROADMAP.md`, including its "done when", plus anything earlier days left in `notes/` or `LOG.md`.
- Facts about Hiro come only from the portfolio repo's fact sheet. Never invent data, numbers, quotes or results. Every number in a note must come from a committed file in `data/` or a cited source.
- The shell usually can't reach the data sources (the grid operators' sites, Open-Meteo, JEPX, fit-portal). Ingestion runs **in GitHub Actions** (`.github/workflows/fetch-*.yml`). Keep raw files exactly as downloaded under `data/<source>/raw/`, and put the source URL and its required credit in `data/<source>/sources.json`. If today's analysis needs data that hasn't been fetched yet, build it against a small **synthetic** fixture in `tests/fixtures/` (labelled `SYNTHETIC` in the file) and say so in LOG.md. Never commit synthetic data under `data/`.
- Tests: `pytest` must pass. Add tests for every new function.
- Models: always split by time (never shuffle across dates), always score against the roadmap's baselines, and report the result honestly even when the model loses.
- Keep the scope to that one day. If a task is bigger than a day, ship a working slice and note what's left; don't silently do two days.

## 3. Log it
Append to `LOG.md`, in Hiro's voice: lowercase, first person, honest, only about what was actually done today:

```
**day NN · YYYY-MM-DD** · <task title>

- **what i did:** ...
- **what i learned:** ...
```

If the roadmap changed (slipped, re-ordered, blocked fetch), say so here and update `ROADMAP.md` in the same commit.

## 4. Commit, push the branch, hand over the PR
```
git checkout -b day-NN-<slug> <base>      # base = previous unmerged day branch, else main
git add -A
git commit -m "day NN: <task title>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git -c push.negotiate=true push -u origin day-NN-<slug>
```
Small, logical commits are fine (e.g. code, then tests, then log). Never push to `main`, never force-push, never merge.

This repo is public, so no `claude.ai` links in commit messages, PRs, issues, comments or files (Hiro's call, 23 Dec 2026). Keep the `Co-Authored-By` line; leave out `Claude-Session`. `.claude/settings.json` turns the session link off too.

Then hand the PR to Hiro. If the GitHub REST API works (`gh api repos/knowyouareloved/kaze/pulls -f title=... -f head=day-NN-<slug> -f base=<base> -f body=...`), open the PR yourself using the template, and set the base to the branch you branched from. If not, finish your run with the compare link
`https://github.com/knowyouareloved/kaze/compare/main...day-NN-<slug>?expand=1`
and the filled-in PR description (from `.github/pull_request_template.md`), so Hiro can open it in one tap.

## 5. Hiro's 20 minutes
Every PR description includes a **"your 20 minutes"** section with one small hands-on task tied to the day's change that Hiro does himself before merging. For example: run one command and read the output, change one parameter and predict the result, answer two "why" questions in a PR comment, or rewrite the LOG "what i learned" line in his own words. The goal is that he can explain every day of this project in an interview.

## Repo settings
Some days need a repo setting changed (turning on GitHub Pages for `site/`, adding a workflow permission). An agent never changes settings: say in the PR exactly what Hiro needs to click, and build the day so it works once he has.

## Secrets
`EDINET_API_KEY` is a repo secret used only by workflows (only the EDINET package needs it; the re-planned days 03–30 don't). Never print it, never write it to a file, never ask for it. Open-Meteo, the grid operators, JEPX and fit-portal need no key.
