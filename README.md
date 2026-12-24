# Greek Fuel Price & Margin Monitor

[![Tests](https://github.com/dbechrakis/greek-fuel-price-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/dbechrakis/greek-fuel-price-monitor/actions/workflows/ci.yml)

**Where in Greece do fuel retailers keep margins high?** Greece publishes pump prices for every prefecture each day, but only as PDFs. This project turns them into clean data back to 2017, flags unusually high margins and forecasts prices a week ahead.

**[Open the price map](https://dbechrakis.github.io/greek-fuel-price-monitor/)** · [Live API](https://fuel-forecast-api.orangepond-baf85580.germanywestcentral.azurecontainerapps.io/docs) · [Validation](VALIDATION.md)

[![The live page: a map of the 51 prefectures coloured by price, with Attica at €1.858 on 10 December 2026](docs/fuel-page.png)](https://dbechrakis.github.io/greek-fuel-price-monitor/)

## What it found

- **Margins stay high in six cases:** the Cyclades for unleaded 95, and the Dodecanese, Corfu, Evrytania, Fokida and Evia for autogas.
- **Prices do not rise faster than they fall,** in normal times. Within 7 days, 48% of a refinery price rise reaches the pump, and 47% of a fall. Diesel and autogas rose faster only in the crises of 2022 and 2026.
- **The 2026 VAT cut on 19 islands: not proven.** By the rule fixed in advance, unleaded 95 passed on 76% of the cut. But in windows of one and two weeks the number is 12% and 34%, no different from zero.
- **The model is not a clear win.** Its error is 1.75 cents a litre against 1.85 for "same as today", too close to call by the rule fixed in advance. A later check found that the start day matters: it passes on five of the seven weekdays. A standard method, ETS, has a lower error on all seven.

The rule behind each answer was written in [VALIDATION.md](VALIDATION.md) before its result was seen.

## How it works

```mermaid
flowchart LR
    A["Daily PDFs"] --> B["Read and<br/>check"]
    R["Refinery prices,<br/>Brent, EUR/USD"] --> C
    B --> C["Tables in this repo<br/>(Parquet, DuckDB)"]
    C --> D["Forecast and<br/>margin flags"]
    D --> E["Page and API"]
```

- **The PDF reader is checked.** It agrees with a public dataset on 98.23% of 348,618 values, and every difference checked by hand was the other side's error.
- **Bad data stops the run.** A bulletin that fails a check is not loaded, and an issue opens.
- **The data is open.** Every load is one commit in the [`data` branch](https://github.com/dbechrakis/greek-fuel-price-monitor/tree/data), ten years in under 4 MB.
- **Every forecast is scored.** A new model replaces the old one only if it wins by a fixed rule.
- **An LLM writes the weekly brief,** and a number that cannot be traced to the data blocks it.

## Run it

```bash
docker build -t fuel-api .
docker run --rm -p 8000:8000 --read-only --tmpfs /tmp fuel-api   # http://127.0.0.1:8000/docs
```

Tests, endpoints and the daily job are in [DETAILS.md](DETAILS.md).

**Go deeper:** [Full write-up](DETAILS.md) · [Architecture](docs/architecture.md) · [Validation](VALIDATION.md)

Data: [Fuel Price Observatory](https://www.fuelprices.gr), [Ministry refinery prices](https://oil.mindev.gov.gr), FRED, ECB, and [iMEdD Lab](https://lab.imedd.org) (CC BY-NC 4.0, used only to check the reader). It belongs to its publishers and keeps their terms.

Built by [Dimitris Bechrakis](https://github.com/dbechrakis) · MIT License
