# Validation record

Each entry records what was decided before the result it concerns was seen. Entries are added, never edited. A correction goes in a later entry and says which entry it corrects.

## 1. Phase 0 decisions (2026-12-10, before any product code or model)

- Question 2 is rescoped. Costs per prefecture are not observed, so "a spread higher than costs explain" cannot be tested. The new question compares the retail margin over the ex refinery price with the prefecture's own history and with its peer group. The flagging rule will be written here before it is run.
- The word "margin" means pump price before VAT minus the ex refinery price, which already includes excise. It is a gross distribution and retail margin, not a profit.
- Forecasts cover unleaded 95, unleaded 100, diesel and autogas. Super and heating diesel are excluded because their series stop or are seasonal.
- 2022 (diesel pump subsidy, gross margin cap) and the 2026 oil shock are treated as separate regimes in the pass-through model.
- We expect the naive forecast to be hard to beat at short horizons, because pump prices are sticky. If the model does not beat naive, the README says so.
- The parser is checked against iMEdD on every day both cover, from 2022-07-11. iMEdD has known column shifts, so a disagreement is read against the PDF before either side is called wrong.
