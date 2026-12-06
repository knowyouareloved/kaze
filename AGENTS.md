# AGENTS.md: how an automated session picks up the next day

This repo is a 30-day build. A scheduled session may run once a day to do that day's step if Hiro hasn't already done it with a human-in-the-loop session. Follow this exactly.

## 1. Decide whether to do anything
1. `git pull --rebase`.
2. Read `LOG.md`. Find the highest `**day NN · YYYY-MM-DD**` entry. That's the last completed day.
3. If an entry already exists with **today's date** (Europe/Madrid), **stop. Do nothing.** One day = one step.
4. Otherwise the task is day `NN+1` in `ROADMAP.md`. If `NN` is 30, stop: the project is done.

## 2. Do the day's task completely
- Read the day's row in `ROADMAP.md`, including its "done when", plus anything earlier days left in `notes/` or `LOG.md`.
- Facts about Hiro come only from the portfolio repo's fact sheet. Never invent data, numbers, quotes or results. Every number in a note must come from a committed file in `data/` or a cited source.
- The shell usually can't reach Japanese sites (EDINET, JEPX, fit-portal, JPX). Ingestion runs **in GitHub Actions** (`.github/workflows/fetch-*.yml`). If today's analysis needs data that hasn't been fetched yet, build it against a small **synthetic** fixture in `tests/fixtures/` (labelled `SYNTHETIC` in the file) and say so in LOG.md. Never commit synthetic data under `data/`.
- Tests: `pytest` must pass. Add tests for every new function.
- Keep the scope to that one day. If a task is bigger than a day, ship a working slice and note what's left; don't silently do two days.

## 3. Log it
Append to `LOG.md`, in Hiro's voice: lowercase, first person, honest, only about what was actually done today:

```
**day NN · YYYY-MM-DD** · <task title>

- **what i did:** ...
- **what i learned:** ...
```

If the roadmap changed (slipped, re-ordered, blocked fetch), say so here and update `ROADMAP.md` in the same commit.

## 4. Commit and push
```
git add -A
git commit -m "day NN: <task title>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: <session url>"
git pull --rebase && git -c push.negotiate=true push
```
One commit per day. If a push fails, retry the rebase once. Never force-push.

## Secrets
`EDINET_API_KEY` is a repo secret used only by workflows. Never print it, never write it to a file, never ask for it.
