# Stored data

The tables of [greek-fuel-price-monitor](https://github.com/dbechrakis/greek-fuel-price-monitor), as Parquet files. The daily job commits here, so each load is one commit.

| Folder | One row per | Files |
| --- | --- | --- |
| `prices_silver` | day, prefecture and fuel, in EUR per litre with VAT, from 2017-03-14 | one per month |
| `bulletin_runs` | bulletin and attempt, passed or failed, with the reasons | one per month |
| `refinery_daily` | day, fuel and refinery, from 2018-12-15 | one per year |
| `brent_daily`, `eurusd_daily` | day | one per year |
| `forecasts_served` | forecast the API showed | one per day |
| `models` | registered forecast model. `registry.json` names the champion | |

Read them without cloning anything:

```sql
-- DuckDB
SELECT day, price
FROM 'https://raw.githubusercontent.com/dbechrakis/greek-fuel-price-monitor/data/prices_silver/2026-12.parquet'
WHERE prefecture = 'ΑΤΤΙΚΗΣ' AND fuel = 'u95'
ORDER BY day;
```

The columns are described in [`store.py`](https://github.com/dbechrakis/greek-fuel-price-monitor/blob/main/src/fuelmon/store.py). The data belongs to its publishers and keeps their terms: Fuel Price Observatory and Ministry of Development, EIA through FRED, ECB.
