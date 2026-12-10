# Phase 0: data inventory and risks (Greek Fuel Price & Margin Monitor)

Spike run on 2026-12-10. All probes were plain HTTP downloads from a home connection in Greece. No product code was written. The `reachability` workflow repeats the probes from a GitHub runner.

## Sources

| Source | Reachable | History | Coverage | License |
| --- | --- | --- | --- | --- |
| fuelprices.gr daily bulletin by prefecture (`IMERISIO_DELTIO_ANA_NOMO_*.pdf`) | Yes, HTTPS, listing page `deltia_dn.view` links every file | 2017-03-14 to 2026-12-09 | 3,452 of 3,558 calendar days. 50 prefectures plus a weighted national mean | No license stated on the site. Public sector information. [TBD] confirm reuse terms with the Ministry |
| fuelprices.gr daily national bulletin (`..._PANELLINIO_*.pdf`) | Yes | 2017-03-14 on | Country mean and number of stations per fuel | Same as above |
| fuelprices.gr weekly bulletin (`EBDOM_DELTIO_*.pdf`) | Yes, listing `deltia.view` | 760 weeks, 2012-04-27 on | Country and prefecture, weekly | Same as above |
| iMEdD Lab `iMEdD-Lab/fuel_prices_data` | Yes, raw GitHub CSV | National: 2017-03-14 on. Prefecture: only from 2022-07-11 | 50 prefectures plus national, 6 fuel columns | No LICENSE file in the repo. The iMEdD site is CC BY-NC 4.0. Non commercial use with attribution |
| mavroprovato/fuelpricesgr | Yes | Code only, no hosted data | Parser for all bulletin types | MIT (Kostas Kokkoros). Reference only, credit it |
| FRED DCOILBRENTEU | Yes, CSV endpoint, no key. It drops requests whose User-Agent has spaces | 1987 on, last value two days behind | Daily, trading days | Public domain (EIA data) |
| ECB EUR/USD (`EXR/D.USD.EUR.SP00.A`) | Yes, CSV, no key | 1999 on, same day | Daily, TARGET days | ECB reuse policy, free with source |
| Refinery prices, oil.mindev.gov.gr (ELPE and Motor Oil, ex refinery, incl. excise, before VAT) | The website refused the connection from this machine. Its JSON backend `oil-be.tcloudapp.net/api/Posts/GetLastPosts` answers and returns only the last 10 posts. The mirror `akosiaris/greek-oil-refinery-prices` reads the same backend from GitHub Actions twice a day | 2018-12-15 on, current to 2026-12-10 | 2,706 dates, about 15 products incl. unleaded 95, diesel, LPG auto | Ministry data. The mirror's code is AGPL-3.0, so we call the backend ourselves and copy no code. We do not store the staff user names the backend returns |

## What the spike found

1. **The PDFs need a coordinate based parser.** `pdftotext -layout` placed the autogas column one row lower on 2025-06-11, so Attica showed no autogas and every other prefecture got its neighbour's value. iMEdD has the correct values. The error passes any price range check. Rows must be assigned by y position and columns by header x position, then checked against iMEdD.
2. **Layout eras.** Before mid 2020 the Greek font maps to the wrong glyphs, so prefecture names come out garbled (numbers are fine). The reference parser has a branch at 2020-05-31 for this. The column set changes: Super is dropped around 2023, heating diesel appears only from 15 October to 30 April, and in 2017 it sits before autogas while later it sits after. The 2026-12-09 file switches row spacing halfway down the page.
3. **File names are irregular.** Single digit days (`4_03_2023`), copies (`(2)`) and Greek suffixes exist. The ingester must read the listing page, never build URLs.
4. **Gaps.** 106 missing days: 43 in 2017, 58 in 2023 (the longest run is 12 days, 2023-08-04 to 2023-08-15), 5 in other years. Prices for day D are published on D+1.
5. **iMEdD is not clean.** Its prefecture history starts in 2022, not 2017. About 3,400 rows (4%) have autogas shifted into the diesel column, and some prefecture names carry stray numbers. It is a cross check, not a ground truth.
6. **Station counts** exist only nationally, not per prefecture. The validation rule "count of stations" can only run on the national file.
7. **Taxes are sourced in the bulletin footer:** VAT 24%, excise 700 per 1,000 l for petrol, 410 for diesel, 430 per 1,000 kg for LPG, 280 for heating diesel in season. Some islands had reduced VAT for parts of the period, which mixes inside a prefecture mean. [TBD] list them with dates.

## Business questions

1. **Pass-through and asymmetry: answerable, rescoped.** Daily Brent in EUR and daily prefecture prices from 2017 support an asymmetric error correction model. The refinery series lets us split it into two stages, Brent to refinery and refinery to pump, which is more defensible. Rescope: report per fuel, national and by prefecture group (mainland, islands). Treat 2022 (diesel pump subsidy, gross margin cap) and the 2026 Hormuz shock as regimes with dummies, not as normal data.
2. **Unusually high spread: rescoped.** Costs per prefecture (transport, island logistics) are not observed, so "more than costs explain" cannot be tested. A real wholesale price does exist, so the margin is pump price before VAT minus the refinery price (which already includes excise). New question: where is the retail margin over the refinery price persistently high compared with the prefecture's own history and with its peer group, under a rule fixed before the run. The word "margin" in the README means this gross distribution and retail margin, not profit.
3. **1 to 7 day forecast: answerable.** Prices are sticky, so naive will be very hard to beat at short horizons. We say so in advance. Scope: unleaded 95, unleaded 100, diesel, autogas. Super and heating diesel are excluded.

## Risks

| Risk | Effect | What closes it |
| --- | --- | --- |
| Silent column or row shift in parsing | Wrong prices that look valid | Coordinate parser, agreement rate against iMEdD on 2022-07-11 to date, fixed test PDFs from each era |
| Layout change without notice | Daily job fails | Validation stops the run and opens an issue. LLM fallback only in Phase 3 |
| fuelprices.gr or oil.mindev.gov.gr blocks or times out for Actions runners | No new data | [TBD] one test workflow on day one of Phase 1. Indirect evidence: iMEdD and akosiaris both fetch from Actions |
| The refinery backend returns only the last 10 posts | No refinery backfill of our own | Backfill from the akosiaris files with attribution of data only, then our own fetch. [TBD] confirm that copying data from an AGPL repo is acceptable |
| iMEdD CC BY-NC | Only non commercial reuse | This is a portfolio project. Credit iMEdD in README |
| Policy regimes (subsidy, margin cap, VAT on islands) | Biased pass-through | Regime dummies and a written limits section |
| Garbled names before mid 2020 | Wrong prefecture mapping | Map by row order plus a fixed name table, checked against a known file |

