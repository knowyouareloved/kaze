# kaze 風

**japan's shift to renewables, in data.**

> 🚧 **status: day 2 of 30.** This is a 30-day build in public, with one shippable step per day. See [`ROADMAP.md`](ROADMAP.md) for the plan and [`LOG.md`](LOG.md) for what's actually been done.

## the idea

Japan wants a lot more renewable power, but it's hard to see, in one place, who is building it, what the power is worth and whether the economics work. kaze puts four public data sources side by side:

| layer | question | source |
|---|---|---|
| **1. companies** | which listed companies are betting on renewables, and how does the market value them? | EDINET annual securities reports (有価証券報告書) + share prices |
| **2. power** | what is solar power actually worth in japan, area by area, hour by hour? | JEPX day-ahead spot prices |
| **3. projects** | where are the solar and wind farms, who owns them, and what was certified but never built? | METI FIT/FIP certified business-plan disclosure (事業計画認定情報) |
| **4. money** | who is raising green money, and how much? | JPX ESG Bond Information Platform |

It ends with a deal model: **why did mitsubishi walk away?** In August 2025 a Mitsubishi Corporation-led group exited the three offshore wind projects it won in Japan's first auction (2021). kaze rebuilds the project economics with 2021 and 2025 assumptions to show where they broke.

## data sources and attribution

| source | what | terms |
|---|---|---|
| [EDINET](https://disclosure2.edinet-fsa.go.jp/) (Financial Services Agency) | annual securities reports, XBRL | credit as `出典：EDINET（金融庁）`; needs a free API key |
| [JEPX](https://www.jepx.jp/en/electricpower/market-data/spot/) | day-ahead spot prices, 30-min, by area | credit JEPX as the source |
| [FIT/FIP portal](https://www.fit-portal.go.jp/PublicInfo) (METI / ANRE) | certified renewable facilities | Government Standard Terms of Use 2.0 (CC BY 4.0-compatible): credit the source and add a processed-data notice |
| [JPX ESG Bond Information Platform](https://www.jpx.co.jp/english/corporate/sustainability/esg-investment/products/03.html) | green, social, sustainability, transition bonds | credit JPX; JPX does not guarantee completeness |

Fetching runs in GitHub Actions; the raw data is committed under `data/` so every chart can be traced back to a file.

## layout

```
kaze/            python package (edinet, jepx, fit, bonds, projfin, ...)
data/            committed data: universe.json, then raw + tidy data per source
notes/           weekly analysis notes
site/            static pages (GitHub Pages), no build step
tests/           pytest, with synthetic fixtures only and no network
.github/workflows/  CI + one fetch workflow per source
```

## kaze.edinet

The reader for Japanese annual reports (有価証券報告書), extracted from [tokyo-comps](https://github.com/knowyouareloved/tokyo-comps) so every layer can reuse it. It knows nothing about a particular universe or output path: you pass codes, a cache folder and state in.

```python
from kaze import edinet as ke

client = ke.Edinet(cache_dir="cache")            # key from EDINET_API_KEY
state = ke.scan_filings(client, ["9519", "509A"], state={})
for code, filing in state["filings"].items():
    parsed = ke.parse_zip(client.csv_zip(filing["doc_id"]))
    print(code, parsed.accounting, parsed.financials["revenue"], parsed.provenance["revenue"])
```

- **Codes:** TSE codes can be alphanumeric since 2024 (`509A`); `ke.sec_code("509A")` gives EDINET's `509A0`.
- **Filings:** `scan_filings` only scans days it hasn't seen, and an amendment (130) never replaces the original annual report (120). `doc_types=` picks other report types.
- **Numbers:** `parse_zip` maps Japanese GAAP, IFRS and US GAAP line items to one set of metrics using `kaze/edinet/elements.yaml`, records the XBRL element behind every figure (`provenance`) and flags anything estimated or missing. Pass your own `cfg` to override the mapping.
- **Splits:** `ke.split_factor(splits, fy_end)` scales fiscal-year-end share counts for later stock splits.
- **Key:** only ever read from the environment, and redacted from every error message.

## run it

```bash
pip install -e ".[dev]"
pytest
```

## the universe

[`data/universe.json`](data/universe.json): 18 TSE-listed entities across four groups: renewable developers, utilities, trading houses, and the five funds on the TSE infrastructure fund market. Each one was checked as still listed in December 2026, with a source link. One delisting is recorded too (Abalance, delisted September 2026).

---

built by [hiroyuki sen](https://hiroyukisen.com) · MIT licence · for education, not investment advice.
