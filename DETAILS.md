> The full technical write-up. It was the README until 2026-12-14 and moved here so the README can stay short. Nothing was removed.

# Greek Fuel Price & Margin Monitor

Greece publishes average pump prices for every prefecture each day, but only as PDF bulletins. This project turns them into clean daily data, adds Brent in euros and the ex refinery price, and answers three questions:

1. How much and how fast does a change in Brent reach pump prices, and do prices rise faster than they fall?
2. Where is the retail margin over the refinery price persistently high compared with the prefecture's own history and its peers?
3. What will the price be in each prefecture over the next 1 to 7 days, and does a model beat simple baselines?

## Status

All phases are built. The tables were in Databricks until December 2026, when its free warehouse stopped starting and the daily load stood still from the 15th to the 24th. They are now files in this repository. See [VALIDATION.md](VALIDATION.md) entry 33. Phase 0, the feasibility spike, is in [docs/PHASE0_DATA_INVENTORY.md](docs/PHASE0_DATA_INVENTORY.md). Phase 1 loads, validates and forecasts the daily bulletins from 2017-03-14, with 21 days missing for reasons in the source, and serves the forecast through the live API. Phase 2 answers the pass-through and margin questions, scores every served forecast each day and retrains weekly under a promotion rule. Phase 3 writes a weekly brief with an LLM whose numbers are checked. How the pieces fit is in [docs/architecture.md](docs/architecture.md). Every rule was written in [VALIDATION.md](VALIDATION.md) before its result was seen.

| Item | Value |
| --- | --- |
| Live API | [https://fuel-forecast-api.orangepond-baf85580.germanywestcentral.azurecontainerapps.io](https://fuel-forecast-api.orangepond-baf85580.germanywestcentral.azurecontainerapps.io/health), deployed from `v0.1.2` through OIDC. The first request after an idle spell takes several seconds |
| Monitoring page | [https://dbechrakis.github.io/greek-fuel-price-monitor/](https://dbechrakis.github.io/greek-fuel-price-monitor/), rebuilt after each snapshot: a map of the prefectures, prices with the 7-day forecast, live forecast errors and the alert rule of [VALIDATION.md](VALIDATION.md) entry 16. Served forecasts are recorded from 2026-12-10. The `page` workflow rebuilds it from the published files alone |
| Parser agreement with iMEdD | 98.23% of 348,618 cells on every day both sources cover, 2022-07-11 to 2026-12-09. Every difference checked by hand, 23 cells on 6 days, was an iMEdD column shift. See [VALIDATION.md](VALIDATION.md) entry 10 |
| Forecast MAE, last 52 weeks | Model 1.75 cents per litre, naive 1.85, damped trend ETS 1.59. **The model does not beat naive by the rule fixed in advance**: the 95% interval of the difference, -0.24 to +0.05 cents, includes zero. The forecasts of that run start on Thursdays. Repeated for every weekday, the model passes on five of seven, and ETS has the lowest error on all seven. See [VALIDATION.md](VALIDATION.md) entries 8 and 34, `results/backtest.json` and `results/backtest_weekdays.json` |
| Pass-through, rises against falls | **No asymmetry found** in the two tests fixed in advance. From refinery to pump, nationally, unleaded 95 passes 48% of a rise and 47% of a fall within 7 days, diesel 48% and 44%, and both intervals include zero. Including the 2022 and 2026 crisis windows, diesel and autogas show faster rises, so the pattern is tied to those periods. See [VALIDATION.md](VALIDATION.md) entry 13 |
| Prefectures with a persistently high margin | 6 pairs flagged in the 90 days to 2026-12-10, by the rule fixed in advance: the Cyclades for unleaded 95, and the Dodecanese, Corfu, Evrytania, Fokida and Evia for autogas. No diesel flag. A flag means the margin moved apart from its peers and its own past, not why. See [VALIDATION.md](VALIDATION.md) entry 15 |
| VAT cut on 19 islands, January 2026 | **Not settled.** Under the rule fixed in advance unleaded 95 passes on 76% of the cut (exact p 0.004) and diesel does not pass. Checks added later show that part of the fall came before the cut, and narrow windows give 12% and 34%. Runs from the committed prices with `python -m fuelmon.island_vat`. See [VALIDATION.md](VALIDATION.md) entry 31 |
| Weekly retraining | A challenger and ETS are compared with the champion each Monday on the last 4 weeks. The first run, on 2026-12-11, promoted nothing because the champion had been trained on part of the window. The first fair comparison needs data to 2027-01-06. See [VALIDATION.md](VALIDATION.md) entry 17 |
| Weekly brief with a number checker | First run on 2026-12-11: the English brief used 25 numbers with none flagged and was published. The Greek brief had 3 of 24 flagged, all the 95 in a fuel name the checker missed, and was withheld. The Greek text also reversed a reason, which the checker cannot see. See [VALIDATION.md](VALIDATION.md) entries 18 to 21 |
| LLM fallback for the parser | **Failed and turned off.** Under its third rule it was accepted on 9 of 20 fixed bulletins, and in 2 of them it swapped the autogas and heating prices of every prefecture without being caught. See [VALIDATION.md](VALIDATION.md) entries 23 to 28 |

## Data sources

- Daily bulletins of the Fuel Price Observatory, Ministry of Development ([fuelprices.gr](https://www.fuelprices.gr)).
- Ex refinery prices published by the Ministry ([oil.mindev.gov.gr](https://oil.mindev.gov.gr)), read each day from its backend. The history from 2018-12-15 comes from the data file of [akosiaris/greek-oil-refinery-prices](https://github.com/akosiaris/greek-oil-refinery-prices), which has collected the same backend since 2018. Only its data was used, none of its code.
- Brent: FRED series DCOILBRENTEU, tried three times, then the same EIA series mirrored on GitHub (datasets/oil-prices). EUR/USD: ECB reference rates.
- [iMEdD Lab](https://lab.imedd.org) open datasets (CC BY-NC 4.0), used only to check the parser.
- [mavroprovato/fuelpricesgr](https://github.com/mavroprovato/fuelpricesgr) (MIT) was read as a reference for the bulletin layouts. No code was copied.

## How data gets in

A GitHub Actions job runs each afternoon. It reads the listing page of fuelprices.gr, downloads new bulletins, parses and validates them, and merges them into the stored tables. It also reloads Brent and EUR/USD and merges the last 10 posts of ex refinery prices. If one of these sources cannot be read, the bulletins still load and the summary says so. Refinery posts older than the last 10 cannot be read again, so the run fails once the stored ones are more than 7 days old. A bulletin that fails a check stops the run and opens an issue. History is loaded with the `backfill` workflow, one year at a time.

The tables are Parquet files in the [`data` branch](https://github.com/dbechrakis/greek-fuel-price-monitor/tree/data), read and merged with DuckDB (`fuelmon.store`). A load rewrites only the files whose rows changed and saves them as one commit, so any load can be read, compared or undone with git. The registered models are in the same branch (`fuelmon.registry`). To run a command on your machine, check the branch out into the folder `store`:

```bash
git worktree add store data
PYTHONPATH=src python -m fuelmon.snapshot --out snapshot.json
```

## The API

After each daily load, the `snapshot` workflow forecasts every prefecture and fuel with the champion model and publishes one file, `snapshot.json`, as an asset of the release `snapshot`. The API (`fuelmon.api`) reads that file and refreshes it every hour. It holds no database connection, no model library and no secret, so the image is small and can run read-only.

| Endpoint | Answer |
| --- | --- |
| `GET /health` | Model version, last data day and its age in days. `status` is `stale` when the data is more than 3 days old |
| `GET /prefectures` | Prefectures and their fuels |
| `GET /forecast?prefecture=&fuel=&horizon=` | Forecast for 1 to 7 days ahead, with the naive forecast beside it |
| `GET /history?prefecture=&fuel=&days=` | Recent prices, up to 90 days |

A version tag (`v*`) runs the `release` workflow. It builds the image, runs it read-only as a non-root user against the test snapshot, and pushes it to `ghcr.io`. If the Azure variables are set, it then rolls an Azure Container App to the new image through OIDC and checks the live URL. The one-time Azure setup is in [deploy/azure](deploy/azure): `setup.sh` creates the app and `setup-oidc.sh` the identity the workflow signs in with.

```bash
docker build -t fuel-api .
docker run --rm -p 8000:8000 --read-only --tmpfs /tmp fuel-api   # then http://127.0.0.1:8000/docs
```

The daily load, the forecast and the page need no secret. Only the weekly brief does: `GROQ_API_KEY`.

## Run the tests

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

To check that every source answers from your machine:

```bash
PYTHONPATH=src python -m fuelmon.reachability
```

## License

MIT. The data belongs to its publishers and keeps their terms.
