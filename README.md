# Greek Fuel Price & Margin Monitor

[![Tests](https://github.com/dbechrakis/greek-fuel-price-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/dbechrakis/greek-fuel-price-monitor/actions/workflows/ci.yml)

**Greece publishes pump prices for every prefecture each day, but only as PDF bulletins.** This project turns them into clean daily data back to 2017, forecasts prices 1 to 7 days ahead behind a live API, and flags prefectures where the retail margin stays unusually high.

**[Open the live price map](https://dbechrakis.github.io/greek-fuel-price-monitor/)** · [Live API](https://fuel-forecast-api.orangepond-baf85580.germanywestcentral.azurecontainerapps.io/health) · [Architecture](docs/architecture.md) · [Validation](VALIDATION.md)

[![The live page: a map of the 51 prefectures coloured by price, with Attica at €1.858 on 10 December 2026](docs/fuel-page.png)](https://dbechrakis.github.io/greek-fuel-price-monitor/)

> **Status on 23 December 2026:** the newest prices are from 10 December. The daily load has failed since 14 December, because the free Databricks database behind it does not start. The page says how old its prices are, and both the page and the API keep serving the last published data.

## What it found

- **Where margins stay high.** 6 prefecture and fuel pairs flagged in the 90 days to 2026-12-10: the Cyclades for unleaded 95, and the Dodecanese, Corfu, Evrytania, Fokida and Evia for autogas. No diesel flag. The same rule now runs again every month, and the page shows the newest window.
- **Do prices rise faster than they fall?** Not in normal times. Nationally, unleaded 95 passes 48% of a refinery price rise and 47% of a fall to the pump within 7 days. Faster rises for diesel and autogas appear only in the 2022 and 2026 crisis windows.
- **The parser is more accurate than the public reference.** It agrees with iMEdD's dataset on 98.23% of 348,618 cells. Every difference checked by hand was a column shift on iMEdD's side.
- **The forecasting model does not beat naive, and that is the published result.** Over the last 52 weeks its error was 1.75 cents per litre against 1.85 for naive, and the interval of the difference includes zero. A damped trend model did best at 1.59.
- **Did the 2026 VAT cut on 19 islands reach the pump? Not shown.** The rule fixed in advance says yes for unleaded 95, with 76% of the cut passed on. But part of the fall came before the cut, and in windows of one and two weeks around it the number is 12% and 34%, no different from zero. The test, the pass and the doubt are all in [VALIDATION.md](VALIDATION.md), entries 30 and 31.
- **An LLM fallback for the parser was tested and turned off.** In 2 of 20 bulletins it swapped two fuels for every prefecture without being caught.

Every rule above was written in [VALIDATION.md](VALIDATION.md) before its result was seen.

## How it works

```mermaid
flowchart LR
    A["fuelprices.gr<br/>daily PDFs"] --> B["Parse + validate<br/>(GitHub Actions, daily)"]
    R["Refinery prices<br/>Brent, EUR/USD"] --> C
    B --> C["Delta tables<br/>on Databricks"]
    C --> D["Forecast with<br/>@champion model"]
    D --> E["snapshot.json"]
    E --> F["FastAPI on Azure"]
    E --> G["Monitoring page"]
```

- A bulletin that fails a check stops the run and opens an issue.
- Every served forecast is scored each day. A challenger is retrained weekly and promoted only if it wins under a fixed rule.
- A weekly brief is written by an LLM. A number checker withholds any brief with a number it cannot trace back to the data.

## The API

| Endpoint | Answer |
| --- | --- |
| `GET /health` | Model version, last data day and its age. From the next release also `stale` after 3 days |
| `GET /prefectures` | Prefectures and their fuels |
| `GET /forecast?prefecture=&fuel=&horizon=` | Forecast 1 to 7 days ahead, with naive beside it |
| `GET /history?prefecture=&fuel=&days=` | Recent prices, up to 90 days |

The API holds no database connection, model library or secret. It reads one published snapshot, so it runs read-only as a non-root user. The first call after an idle spell takes a few seconds.

## Run it

```bash
docker build -t fuel-api .
docker run --rm -p 8000:8000 --read-only --tmpfs /tmp fuel-api   # http://127.0.0.1:8000/docs
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest
```

The workflows need three secrets: `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `DATABRICKS_WAREHOUSE_ID`.

## Data

Fuel Price Observatory bulletins ([fuelprices.gr](https://www.fuelprices.gr)), Ministry refinery prices ([oil.mindev.gov.gr](https://oil.mindev.gov.gr)), Brent from FRED, EUR/USD from the ECB, and [iMEdD Lab](https://lab.imedd.org) data (CC BY-NC 4.0) used only to check the parser. Full source notes and status are in [DETAILS.md](DETAILS.md).

Built by [Dimitris Bechrakis](https://github.com/dbechrakis) · MIT License. The data belongs to its publishers and keeps their terms.
