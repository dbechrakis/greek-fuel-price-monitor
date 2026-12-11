# Greek Fuel Price & Margin Monitor

Greece publishes average pump prices for every prefecture each day, but only as PDF bulletins. This project turns them into clean daily data, adds Brent in euros and the ex refinery price, and answers three questions:

1. How much and how fast does a change in Brent reach pump prices, and do prices rise faster than they fall?
2. Where is the retail margin over the refinery price persistently high compared with the prefecture's own history and its peers?
3. What will the price be in each prefecture over the next 1 to 7 days, and does a model beat simple baselines?

## Status

Phase 0, the feasibility spike, is done. See [docs/PHASE0_DATA_INVENTORY.md](docs/PHASE0_DATA_INVENTORY.md) for the sources, their history and the risks. Phase 1 is done: the bulletin parser, its validation and the load into Databricks run daily, the history from 2017-03-14 is loaded with 21 days missing for reasons in the source, the forecast backtest has run once, and the API is live. Phase 2 is in progress, starting with the ex refinery prices.

| Item | Value |
| --- | --- |
| Live API | [https://fuel-forecast-api.orangepond-baf85580.germanywestcentral.azurecontainerapps.io](https://fuel-forecast-api.orangepond-baf85580.germanywestcentral.azurecontainerapps.io/health), deployed from `v0.1.1` through OIDC. The first request after an idle spell takes several seconds |
| Monitoring page | [https://dbechrakis.github.io/greek-fuel-price-monitor/](https://dbechrakis.github.io/greek-fuel-price-monitor/), rebuilt after each snapshot, with live forecast errors and the alert rule of [VALIDATION.md](VALIDATION.md) entry 16. Served forecasts are recorded from 2026-12-10 |
| Parser agreement with iMEdD | 98.23% of 348,618 cells on every day both sources cover, 2022-07-11 to 2026-12-09. Every difference checked by hand, 23 cells on 6 days, was an iMEdD column shift. See [VALIDATION.md](VALIDATION.md) entry 10 |
| Forecast MAE, last 52 weeks | Model 1.75 cents per litre, naive 1.85, damped trend ETS 1.59. **The model does not beat naive by the rule fixed in advance**: the 95% interval of the difference, -0.24 to +0.05 cents, includes zero. See [VALIDATION.md](VALIDATION.md) entry 8 and `results/backtest.json` |
| Pass-through, rises against falls | **No asymmetry found** in the two tests fixed in advance. From refinery to pump, nationally, unleaded 95 passes 48% of a rise and 47% of a fall within 7 days, diesel 48% and 44%, and both intervals include zero. Including the 2022 and 2026 crisis windows, diesel and autogas show faster rises, so the pattern is tied to those periods. See [VALIDATION.md](VALIDATION.md) entry 13 |
| Prefectures with a persistently high margin | 6 pairs flagged in the 90 days to 2026-12-10, by the rule fixed in advance: the Cyclades for unleaded 95, and the Dodecanese, Corfu, Evrytania, Fokida and Evia for autogas. No diesel flag. A flag means the margin moved apart from its peers and its own past, not why. See [VALIDATION.md](VALIDATION.md) entry 15 |

## Data sources

- Daily bulletins of the Fuel Price Observatory, Ministry of Development ([fuelprices.gr](https://www.fuelprices.gr)).
- Ex refinery prices published by the Ministry ([oil.mindev.gov.gr](https://oil.mindev.gov.gr)), read each day from its backend. The history from 2018-12-15 comes from the data file of [akosiaris/greek-oil-refinery-prices](https://github.com/akosiaris/greek-oil-refinery-prices), which has collected the same backend since 2018. Only its data was used, none of its code.
- Brent: FRED series DCOILBRENTEU. EUR/USD: ECB reference rates.
- [iMEdD Lab](https://lab.imedd.org) open datasets (CC BY-NC 4.0), used only to check the parser.
- [mavroprovato/fuelpricesgr](https://github.com/mavroprovato/fuelpricesgr) (MIT) was read as a reference for the bulletin layouts. No code was copied.

## How data gets in

A GitHub Actions job runs each afternoon. It reads the listing page of fuelprices.gr, downloads new bulletins, parses and validates them, and loads them into Delta tables in a Databricks Free Edition workspace (`workspace.fuel`). It also reloads Brent and EUR/USD and merges the last 10 posts of ex refinery prices. A bulletin that fails a check stops the run and opens an issue. History is loaded with the `backfill` workflow, one year at a time.

## The API

After each daily load, the `snapshot` workflow forecasts every prefecture and fuel with the `@champion` model and publishes one file, `snapshot.json`, as an asset of the release `snapshot`. The API (`fuelmon.api`) reads that file and refreshes it every hour. It holds no database connection, no model library and no secret, so the image is small and can run read-only.

| Endpoint | Answer |
| --- | --- |
| `GET /health` | Model version, last data day and its age in days |
| `GET /prefectures` | Prefectures and their fuels |
| `GET /forecast?prefecture=&fuel=&horizon=` | Forecast for 1 to 7 days ahead, with the naive forecast beside it |
| `GET /history?prefecture=&fuel=&days=` | Recent prices, up to 90 days |

A version tag (`v*`) runs the `release` workflow. It builds the image, runs it read-only as a non-root user against the test snapshot, and pushes it to `ghcr.io`. If the Azure variables are set, it then rolls an Azure Container App to the new image through OIDC and checks the live URL. The one-time Azure setup is in [deploy/azure](deploy/azure): `setup.sh` creates the app and `setup-oidc.sh` the identity the workflow signs in with.

```bash
docker build -t fuel-api .
docker run --rm -p 8000:8000 --read-only --tmpfs /tmp fuel-api   # then http://127.0.0.1:8000/docs
```

The workflows need three repository secrets: `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `DATABRICKS_WAREHOUSE_ID`.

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
