# log

one line (or a few) per day. what i did, what i learned. no skipping, no backfilling.

---

**day 01 · 2026-12-06** · roadmap, scaffold and renewables universe

- **what i did:** planned the whole month in [`ROADMAP.md`](ROADMAP.md): four weeks for four data layers (companies, power prices, projects, green bonds), then the offshore wind model. set up the repo, the python package, tests and CI. built the peer universe of 18 listed names and checked every one against a live source.
- **what i learned:** the TSE infrastructure fund market is tiny right now, five funds, and the newest one (listed march 2026) has an alphanumeric code, 509A, so codes can't be treated as 4-digit numbers anymore. also, abalance, a solar name i expected to include, was delisted in september 2026, so i have to check a universe before trusting it.

**day 02 · 2026-12-07** · extract the EDINET engine into kaze/edinet

- **what i did:** pulled the EDINET reader out of tokyo-comps into its own package, `kaze/edinet`: the API client, the CSV parser and the element mapping, with a documented public API. ported 19 parser and client tests (synthetic data only, no network) and wrote 7 new ones, 36 passing in total. made it work with alphanumeric TSE codes like 509A, and made the report types and the element mapping injectable so the next layers can use it for infrastructure funds.
- **what i learned:** tokyo-comps quietly assumed every TSE code is four digits plus a "0" (7203 → 72030). that stopped being true in 2024, and the newest infra fund in my universe, 509A, would have been silently skipped, not errored. the bugs that worry me most are the ones where nothing breaks.
