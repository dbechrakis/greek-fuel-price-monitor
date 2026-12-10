# Validation record

Each entry records what was decided before the result it concerns was seen. Entries are added, never edited. A correction goes in a later entry and says which entry it corrects.

## 1. Phase 0 decisions (2026-12-10, before any product code or model)

- Question 2 is rescoped. Costs per prefecture are not observed, so "a spread higher than costs explain" cannot be tested. The new question compares the retail margin over the ex refinery price with the prefecture's own history and with its peer group. The flagging rule will be written here before it is run.
- The word "margin" means pump price before VAT minus the ex refinery price, which already includes excise. It is a gross distribution and retail margin, not a profit.
- Forecasts cover unleaded 95, unleaded 100, diesel and autogas. Super and heating diesel are excluded because their series stop or are seasonal.
- 2022 (diesel pump subsidy, gross margin cap) and the 2026 oil shock are treated as separate regimes in the pass-through model.
- We expect the naive forecast to be hard to beat at short horizons, because pump prices are sticky. If the model does not beat naive, the README says so.
- The parser is checked against iMEdD on every day both cover, from 2022-07-11. iMEdD has known column shifts, so a disagreement is read against the PDF before either side is called wrong.

## 2. Parser checks, fixed before the first agreement run (2026-12-10)

- Validation limits are in `src/fuelmon/validate.py`: price ranges per fuel, at most 2 missing prefectures, at least 45 prefectures with unleaded 95 and diesel, a day over day move above 0.30 EUR per litre is an error and above 0.10 a warning, and at most 2 prefectures may break the usual order between fuels (unleaded 100 above 95, autogas below 95 and below diesel, diesel over unleaded 95 between 0.65 and 1.25). The limits were set from the national series, whose largest daily move from 2017 to 2026 is about 6 cents.
- Agreement with iMEdD is measured on a fixed sample before the full backfill: every 10th day from 2022-07-11 to 2026-12-08, counting from the first day. A cell is a prefecture, fuel and day that both sources report. Two cells agree when the prices are equal to the third decimal. Cells that only one source reports are counted apart and not as disagreements.
- Every disagreement is checked by hand against the PDF on a sample of at least 10 before either source is called wrong. The result is reported whether it is good or bad.
- The full agreement rate on all overlapping days is produced by the backfill in Phase 1, PR 3.
