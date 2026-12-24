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

## 3. Parser agreement with iMEdD, results (2026-12-10)

Run 1, with the parser as committed in entry 2 (`results/imedd_agreement_run1.json`):

- 162 days in the sample, 10 with no bulletin on fuelprices.gr (all in 2023), 150 parsed.
- **2 days failed to parse.** On 2023-01-07 the first data row is printed over the header. On 2026-03-22 the label "(Autogas)" is printed in two pieces.
- 33,834 cells compared, 33,206 equal: an agreement rate of 0.981439.

Fixes after run 1, each with a test on the real bulletin:

- Header labels are matched in pieces, so a split "(Autogas)" is found.
- Words are split by font, so the bold header and the first row of 2023-01-07 come apart.
- Duplicate characters are dropped first. This found a silent error that run 1 did not show: on 2017-03-14 the Karditsa row is printed twice on top of itself, and the parser skipped it without an error. It looked like a missing prefecture. It is now read once and its values are tested.

Run 2, after the fixes (`results/imedd_agreement.json`):

- 152 days parsed, none failed to parse, none failed validation.
- 34,337 cells compared, 33,709 equal: an agreement rate of 0.981711.
- Unleaded 95, unleaded 100 and heating diesel agree on every cell. All 628 differences are in diesel, autogas and Super, on 7 days listed in the results file.
- 23 of the differences, on 5 of those 7 days, were checked by hand against the word positions in the PDF. In all 23 the parser matches the PDF. iMEdD moved values one column to the left where the Super cell is blank, which also explains the 349 Super cells that only iMEdD reports (they are diesel prices) and most of the 815 cells that only the parser reports (heating diesel).
- The rule asked for at least 10 cells checked by hand. The remaining 5 days follow the same pattern in the results file, but were not opened one by one.

What this does not show: agreement before 2022-07-11, where iMEdD has no prefecture data. The fixtures from 2017 to 2021 are checked against values read by eye, and the 2017 national row against the iMEdD national file. The full backfill in PR 3 will report parse and validation failures for every day since 2017.

## 4. Ingestion rules, fixed before the first load (2026-12-10)

- Daily runs stop at the first bulletin that fails to parse or validate. Good days before it are written. The failed day gets a row in `bulletin_runs` with its errors and nothing in the price tables. The run fails and an issue is opened, or commented on if one is already open.
- Backfills log a failed day and go on, because stopping a nine year load at its first odd day would hide every later problem. They still write no row of a failed day, and the run still fails and opens an issue when any day failed.
- The day over day check of the first day in a run uses the latest day already stored in `prices_silver`.
- Brent and EUR/USD from 2017 are reloaded each day and merged on the day. Days with no value are dropped and never filled at this stage.

## 5. Backfill of 2017, first run, and parser corrections (2026-12-10)

The first backfill of 2017-03-14 to 2017-12-31 (`results/backfill/2017_run1.md`, copied from the run summary) wrote 232 days and **failed on 18**. No row of a failed day was written. The failures had five causes:

- **Partly garbled names, 14 days in November and December.** A second form of the old font fault moves only three letters, so ΑΤΤΙΚΗΣ is printed ΑΣΣΙΚΗ΢. The parser now knows this form too, and a check at import stops it if any printed form would match two prefectures.
- **Names printed over the price columns, 2017-03-27.** A word reads ΑΤΤΙΚΗ1Σ,485. Names never hold digits, so digits in a word of capital letters are taken out and cut into prices. If they do not form prices, the parse stops.
- **A second national list below the table, 2017-09-03.** The parser now stops at the national row.
- **No autogas column at all, 2017-11-08.** Autogas is no longer a required column. A bulletin without it passes with a warning.
- **A real outlier, 2017-08-08.** Thesprotia autogas is 0.765 the day before, 1.105 that day and 0.771 the day after. The parser reads the PDF correctly. The day stays rejected, as the rule in entry 4 says, and no rule was changed to let it in.

Each of the first four has a test on the real bulletin. The days will be loaded again with the corrected parser, and the second run is reported here in a later entry, failures first.

## 6. Forecast backtest rules, fixed before the first run on real data (2026-12-10)

- **Target.** The price of each prefecture and fuel 1 to 7 calendar days after the origin. A target day with no bulletin is not scored.
- **What is known at an origin.** The bulletin of the origin day and everything before it. Brent with a lag of 7 days, because FRED publishes it late. EUR/USD of the day before.
- **Methods.** Naive (last price), seasonal naive (the price 7 days before the target day), damped trend ETS fitted per series on the last 120 days, and one HistGradientBoosting model for all series that predicts the change from the last price.
- **Backtest.** Weekly origins over the last 364 days of data. The model is refitted every 28 days on rows whose target day is on or before the refit day, from origins every 3 days over the 3 years before it.
- **Scores.** MAE per method, overall and per horizon. For each scored cell, whether the model is closer than naive, further, or within 0.0005 EUR of it (a tie). 95% intervals by resampling the weekly origins 1,000 times.
- **Decision rule.** The model is said to beat naive only if the whole interval of MAE(model) minus MAE(naive) is below zero. If it is not, the README says so plainly.
- **One choice made before any real data was seen.** The 3 day change in Brent was added as a feature after the synthetic test in `tests/test_forecast.py` showed the model could not follow a fast change without it. No setting was tuned on real data.
- **Leakage tests.** Changing every price and market value after an origin changes no feature, no training row and no forecast made at that origin.

## 7. Full backfill of 2017 to 2026, failures and corrections (2026-12-11)

The backfill of 2020 to 2026 and the reload of 2017 to 2019 with the corrected parser of entry 5 wrote 3,323 days and **failed on 129** (`results/backfill/2017_2026_run2_failures.json`). No row of a failed day was written. The causes, by number of days:

- **A jump in super or autogas, 55 days.** Most are May to July 2022, when super in Attica, Thessaloniki, Larissa and Chalkidiki moved by 0.3 to 0.8 EUR from one day to the next. Few stations sell these fuels in a prefecture. Because the reference was the last accepted day, one jump kept every later day out. The rule of entry 4 now applies in full only to unleaded 95, unleaded 100 and diesel. A jump above 0.30 in super, autogas or heating drops that one cell, with a warning, and keeps the day. Each cell is compared with its own last accepted price if that is at most 7 days old, so a dropped value never becomes the reference. This also lets in 2017-08-08 of entry 5, without its Thesprotia autogas cell.
- **Header variants, 35 days in 2018 to 2020.** The heating label is split ("Θέρμα" and "νσης") or garbled ("Θζρμανςη"), the autogas label is cut ("(Autoga"), or the diesel label is garbled ("Κίνηςησ"). On 2018-08-07, 2018-08-08 and 2019-08-03 there is no header at all. Labels are now matched on their first letters. With no header, columns are read from where the prices sit, only if exactly five or six columns are found, in the order of the bulletins around those days. Such a day carries a warning.
- **A price printed as two words, 15 days.** For example "1,4" and "10" touching each other, "0.950" with a dot, or "000.,000" for an empty cell. Touching pieces are joined only when the result is one price.
- **No visible text, 15 days.** 2020-07-29 to 2020-08-10 are scanned images. 2024-01-26 and 2024-08-31 are notices that no bulletin was issued. These stay out. Reading images would need OCR, which is not used.
- **The bulletin names another day, 5 days.** 2021-08-20 and four days in 2023 hold the bulletin of a nearby day. These stay out, as the rule says.
- **No price date, 3 days.** 2018-03-15 prints it in capitals with dashes, which is now read. 2020-05-05 prints none, so the day before the issue date is used, with a warning. 2020-02-02 is in fact the bulletin of 2 August 2020, filed under February, and stays out.
- **A national row with a third garble, 1 day.** On 2019-10-19 the national row starts "ΠΑΝΔΛΛΗΝΙΟΣ". A row whose first word starts with ΠΑΝ and has at least 10 letters is now the national row.

Each correction has a test on the real bulletin. On a random sample of 40 days that had loaded before, the old and the corrected parser give the same prices. The 129 days will be loaded again with the backfill's new list of days, and the result is reported here, failures first.

### 7, result. Rerun of the 129 failed days (2026-12-11)

The rerun with the corrected parser (`results/backfill/2017_2026_run3_rerun.json`) wrote 108 of the 129 days and **failed on 21**, the 21 that entry 7 said would stay out: 15 with no text, 5 holding the bulletin of another day, and 2020-02-02. Nothing else failed.

- 39 cells of super, autogas or heating were dropped for a jump, on 33 days.
- Columns were read from price positions on 3 days with no header.
- The price date was taken from the issue date on 3 days: 2020-05-05, and 2020-09-01 and 2020-09-02, whose header variant had hidden the same missing date.

The history from 2017-03-14 to 2026-12-09 now misses 21 days of bulletins, all for reasons in the source.

## 8. Forecast backtest on real data, result (2026-12-11)

Run once, with the rules of entry 6 unchanged, on the full history (`results/backtest.json`, code commit 97a72dc). 52 weekly origins from 2025-12-04 to 2026-11-26, 305 series, 84,221 scored cells.

**The model does not beat naive by the rule of entry 6.** MAE(model) minus MAE(naive) is -0.10 cents per litre, but its 95% interval runs from -0.24 to +0.05 cents and so includes zero.

| Method | MAE, cents per litre | 95% interval |
| --- | --- | --- |
| Naive | 1.85 | 1.47 to 2.28 |
| Seasonal naive | 3.14 | 2.53 to 3.81 |
| Damped trend ETS | 1.59 | 1.29 to 1.88 |
| Global model | 1.75 | 1.37 to 2.16 |

- The model is closer than naive on 50.0% of cells, further on 40.2%, and within 0.05 cents on 9.8%.
- By horizon, the model has the lowest MAE at 1 day (0.68 cents, naive 0.71, ETS 0.71). From 2 to 7 days ETS has the lowest MAE, and at 7 days it is 2.59 cents against 2.98 for the model and 3.09 for naive.
- ETS was a baseline, and the rule of entry 6 tests only the model against naive. No interval was planned for ETS against naive, so this entry does not claim that ETS beats it.
- Nothing was retuned after this run. The model was registered as version 1 of `workspace.fuel.price_forecast` and set as `@champion`, because no champion existed. The API shows the naive forecast beside each model forecast.

What would close this: a rule, fixed before the next run, that compares ETS and the model with naive on the same intervals, scored on the months after 2026-12-09 that no run has seen.

## 9. Full agreement with iMEdD, fixed before the run (2026-12-11)

Entry 2 promised the agreement rate on every day both sources cover. This entry fixes how it is run, before it is run.

- Our side is what is stored in `workspace.fuel.prices_silver` after the backfill and the rerun of entry 7, not a fresh parse. This is the data the forecast and the API use. Cells dropped by validation are missing on our side.
- Their side is `prefectures/update_master/master_pref_upd.csv` at iMEdD commit `445f57c`, the latest on 2026-12-11. Its hash goes in the results file.
- Every day from 2022-07-11 to 2026-12-09 that both sources have. Days that only one source has are listed, not compared. The cell rule is the one in entry 2: equal to the third decimal.
- The 152 days of the entry 3 sample are part of this run. A rate far below the 98.17% of entry 3 would mean the backfill and the sample disagree, and that is checked before anything else.
- At least 10 differences on days outside the entry 3 sample are checked by hand against the PDF before either side is called wrong. The result is reported whether it is good or bad, and nothing in the parser is changed because of it in the same pull request.

## 10. Full agreement with iMEdD, result (2026-12-11)

Run once with the rule of entry 9 (`results/imedd_agreement_full.json`, iMEdD file hash in the results file).

- 1,542 days in both sources. 5 days are stored here and missing in iMEdD. 4 days are in iMEdD and missing here, and all 4 are among the days entry 7 lists as bulletins of another day.
- 348,618 cells compared, 342,435 equal: an agreement rate of 0.982264. The sample of entry 3 gave 0.981711, so the backfill and the sample agree.
- Unleaded 95 and unleaded 100 agree on every cell. The 6,183 differences are in diesel (3,516), autogas (2,614), Super (40) and heating diesel (13). They fall on 69 days, 7 of them in the entry 3 sample, and 3,837 of them are in 2022.
- **The differences come from one pattern in iMEdD.** In 2,614 of the 3,516 prefecture rows with a difference, the iMEdD diesel price equals our autogas price. In 890 more rows only diesel differs, by 0.57 to 1.18 EUR per litre, which is the gap between diesel and autogas. iMEdD reads the columns one place to the left on these days.
- 23 differences on 6 days outside the entry 3 sample, from 2022 to 2025, were checked by hand against the PDF (`results/imedd_agreement_full_handcheck.json`). Our value equals the PDF in all 23. The iMEdD value equals the PDF in none.

What this does not show: agreement before 2022-07-11, where iMEdD has no prefecture data. The 2017 to 2021 history rests on the parser tests and the validation rules alone. Cells that only one source reports (8,328 only here, mostly heating diesel, and 3,498 only in iMEdD, mostly Super) are not compared.

## 11. Ex refinery prices, rules fixed before the first load (2026-12-11)

- Products used: unleaded 95, unleaded 100, diesel, heating diesel (both its winter and summer names) and autogas (LPG AUTO), for ELPE and Motor Oil. Every other product is ignored.
- Values are kept in the published unit: EUR per cubic metre, and EUR per metric ton for autogas. Any conversion to litres, and the density it needs for autogas, is fixed in the margin entry before that analysis runs.
- A value is dropped if its day is after the day it was fetched, or if it is outside 300 to 3,000 in its unit. Dropped values are counted in the run summary.
- History from 2018-12-15 comes from the mirror's `fuels.csv` at commit `a48c091`, loaded once. When the mirror has a day twice, the last value in file order is kept for each day, fuel and refinery.
- From then on, the daily job merges the last 10 posts of the Ministry backend. A backend value replaces a mirror value for the same key.
- On 2026-12-11 the backend and the mirror were compared before any load, on the 75 values both had. They agreed on all 75. This checks the last 10 posts only. The older history rests on the mirror alone.

## 12. Pass-through and asymmetry, rules fixed before the first run (2026-12-11)

Nothing about question 1 has been estimated on real data before this entry. The code is `src/fuelmon/passthrough.py`, tested on built data with known answers.

**Model.** Two stages: Brent in EUR per litre to the ex refinery price (mean of ELPE and Motor Oil), then the ex refinery price to the pump price. Each stage is a long run regression in levels and an asymmetric error correction model in daily changes, with rises and falls of the input split at lags 0 to 14 days, 7 lags of the output, and separate adjustment rates for a price below and above its long run level. Inputs are carried over days without a new value, because that is the price in force. Pump prices are not filled.

**Series.** Unleaded 95, diesel and autogas. Heating diesel is left out because it is sold only in winter. Stage 2 is fitted for the national mean, the mainland and the islands. The islands are 13 prefectures: Dodecanese, Zakynthos, Heraklion, Corfu, Kefalonia, Cyclades, Lasithi, Lesvos, Lefkada, Rethymno, Samos, Chania and Chios. Evia counts as mainland. A group mean is used only on days when at least 80% of its prefectures report.

**Period and regimes.** From 2019-01-01, the first full month of refinery prices, to the last loaded day. Two windows are left out of the main fit, together with every row whose lags reach into them. They were set from dated sources before any result:
- 2022: 2022-02-24 (invasion of Ukraine) to 2022-12-31. A diesel pump subsidy started on 2022-03-17 ([Eurofound](https://static.eurofound.europa.eu/covid19db/cases/GR-2022-12_2264.html)).
- 2026: 2026-02-28 (strikes on Iran and the Hormuz crisis, [Greek City Times](https://greekcitytimes.com/2026/03/01/strait-of-hormuz-closed-oil-surge/)) to the end of the data, with diesel pump subsidies during 2026.

A second fit on every day, with a level dummy per regime in both equations, is reported as a robustness check. It does not decide anything.

**What is measured.** From the fitted model, the share of the long run pass-through reached 7 days after a permanent rise of the input, and after a permanent fall. The asymmetry is the rise share minus the fall share. A 95% interval comes from a moving block bootstrap of the short run rows, 28 day blocks, 1,000 draws, seed 0. Half-lives (first day the share reaches one half) are reported with the same draws.

**Decision rule.**
- A series has a long run relation only if the Engle and Granger test on its long run residuals gives a t statistic below -3.34 (5%, MacKinnon), with 7 lags. If not, its asymmetry is reported but not read.
- "Rises pass through faster" (rockets and feathers) only if the whole interval of the asymmetry is above zero. "Falls pass through faster" only if it is all below zero. Otherwise "no asymmetry found at 7 days".
- **The primary tests are stage 2, national, for unleaded 95 and for diesel.** The other 10 fits are secondary and described, not used for a claim, because 12 tests at 5% would give a false finding by chance too often.

**Limits known in advance.** The long run residual is estimated once and treated as known in the bootstrap, so the intervals are somewhat too narrow. Prices in a group are a simple mean of prefectures, not weighted by volume. VAT and excise are in the pump price and the refinery price, so changes in them, and reduced VAT on some islands for part of the period, move the long run level. Nothing is retuned after the run.

## 13. Pass-through and asymmetry, result (2026-12-11)

Run once with the rules of entry 12 (`results/passthrough.json`, code commit 7923a3f). The main fit uses 2019-01-16 to 2026-02-27 without the 2022 window.

**Both primary tests find no asymmetry.** From the refinery to the pump, nationally:

| Fuel | Share after 7 days, rise | Share after 7 days, fall | Rise minus fall, 95% interval | Half-life, rise and fall |
| --- | --- | --- | --- | --- |
| Unleaded 95 | 0.48 | 0.47 | -0.12 to +0.09 | 8 and 8 days |
| Diesel | 0.48 | 0.44 | -0.08 to +0.15 | 8 and 10 days |

- Both series have a long run relation with the refinery price (t of -5.36 and -5.14, against -3.34). The long run slopes are 1.22 and 1.24, close to the 24% VAT.
- Secondary fits, described only. Brent to refinery passes about 70% to 75% within 7 days for unleaded 95 and diesel, with no asymmetry. Mainland and islands follow the national pattern, with slower adjustment on the islands (half-lives of 10 to 13 days). Autogas from Brent to refinery, and autogas on the islands, have no long run relation by the test, so their asymmetry is not read.
- **The robustness fit points the other way for diesel and autogas.** On every day, with a level dummy for each regime, diesel nationally passes 0.67 of a rise and 0.44 of a fall within 7 days (interval +0.01 to +0.42), and autogas 0.49 against 0.35 (interval +0.01 to +0.40). Unleaded 95 stays symmetric. By the rule this fit does not decide, but it shows that what looks like rockets and feathers in diesel and autogas comes from the 2022 and 2026 windows, when subsidies and very large moves were in the data, and not from normal years.

What this does not show: whether the asymmetry in the regime windows is retail behaviour or the timing of subsidies, which the data cannot separate. What would close it is a fit inside each window with the subsidy amounts as a regressor, fixed in a later entry before it is run.

## 14. Persistently high retail margin, rule fixed before the first run (2026-12-11)

Nothing about question 2 has been computed on real data before this entry. The code is `src/fuelmon/margin.py`, tested on built data.

**Margin.** Pump price before VAT (divided by 1.24) minus the ex refinery price in force, the mean of ELPE and Motor Oil. It is a gross margin for transport, wholesale and retail, not a profit. Its level is reported for unleaded 95 and diesel, by year and by prefecture.

**Relative margin.** The refinery price is one national price. On any day, a prefecture's margin minus the median margin of its peer group is the same as its pump price before VAT minus the peer median. So the refinery price, any national subsidy at the pump, and the density of autogas all cancel. Peer groups are the mainland and the islands, as listed in entry 12.

**Rule.** For unleaded 95, diesel and autogas, and every prefecture, on the last 90 days of data (the window) and the 3 years before it (the history):
- High against peers: the mean relative margin in the window is at least 0.03 EUR per litre before VAT, and it is above zero on at least 80% of the window days.
- High against its own history: the mean relative margin in the window is at least 0.02 EUR per litre above its mean in the history.
- **Flagged only if both hold**, with at least 60 window days and 365 history days. A prefecture that has always been dear is not flagged, and neither is one that rose but is still below its peers.

The thresholds were set before any real data was looked at, from what a driver would notice: a few cents per litre. They are not tuned after the run.

**Limits known in advance.** Some islands had reduced VAT for part of the history, which this rule cannot see. A VAT change inside the history would show as a change against the prefecture's own past. Costs such as transport to an island are not observed, so a flag says the margin moved apart from the peers, not why. The prefecture price is a mean over its stations, so a few stations can move it.

## 15. Persistently high retail margin, result (2026-12-11)

Run once with the rule of entry 14 (`results/margin.json`, code commit 0f9e257). Window 2026-09-12 to 2026-12-10. Every prefecture had enough days.

**6 prefecture and fuel pairs are flagged.** Relative margin in EUR per litre before VAT, in the window and in the 3 years before:

| Prefecture | Fuel | Window | History |
| --- | --- | --- | --- |
| Cyclades | Unleaded 95 | 0.179 | 0.149 |
| Dodecanese | Autogas | 0.112 | 0.068 |
| Corfu | Autogas | 0.104 | 0.050 |
| Evrytania | Autogas | 0.088 | 0.061 |
| Fokida | Autogas | 0.078 | 0.046 |
| Evia | Autogas | 0.042 | 0.019 |

- Diesel has no flag. 5 prefectures are high against their peers, but none rose against its own history by 2 cents.
- For unleaded 95, 5 prefectures are high against their peers and only the Cyclades also rose against its own past.
- Autogas has the most movement: 8 prefectures high against peers and 12 above their own history. Chios has the highest autogas relative margin (0.124) but is not flagged, because it was even higher in its history (0.142).
- Context, not part of the rule: the national median margin over the refinery price, before VAT, for full years 2019 to 2025 ranged from 0.121 to 0.154 for unleaded 95 and from 0.142 to 0.186 for diesel. For 2026 to date it is 0.162 and 0.192, the highest of the period, in a year with pump subsidies for diesel.

What this does not show: why. Transport, rent and station mix are not observed, and reduced island VAT for part of the history is not modelled. A flag is a place to look, not a finding of excess profit.

## 16. Daily monitoring, alert rule fixed before the first run (2026-12-11)

From now on every forecast in the daily snapshot is kept in `forecasts_served`, with its origin day and model version. Once the target day has a price, the forecast is scored. Nothing has been scored yet. The code is `src/fuelmon/monitor.py`, tested on built data.

**Rule.** After each snapshot, an issue labelled `monitor-alert` is opened or updated if either holds:
- **Stale data.** The last data day is more than 3 days before the run day.
- **Live error too high.** For any horizon from 1 to 7 days, over the target days of the last 28 days up to the last data day, with at least 14 of those days scored, the live mean absolute error of the model is above 1.5 times its backtest error for that horizon in `results/backtest.json`.

The ratio of 1.5 leaves room for the backtest's own uncertainty (its 95% interval for the model's error runs from about 0.8 to 1.2 times the point value) and for ordinary weeks that are harder than average. It is fixed now and not tuned after alerts are seen.

**What the page shows.** The status, live and backtest errors per horizon with the naive forecast beside them, the margin flags of entry 15 and the pass-through verdicts of entry 13. It is rebuilt after each snapshot.

**Limits known in advance.** The first scores arrive one day after the first recorded snapshot, and the error rule cannot fire before 14 days are scored at a horizon, so for about two weeks only the stale data rule is active. A forecast is scored against the price published later, so a correction to a bulletin changes the score.

## 17. Weekly retraining and promotion, rule fixed before the first run (2026-12-11)

Nothing has been retrained or compared before this entry. The code is `src/fuelmon/retrain.py`, tested on built data.

**Window.** The last 4 weekly origins whose 7 forecast days all have a price, so the last origin is 7 days before the last data day. Every prefecture, fuel and horizon of those origins is scored.

**Candidates.** A challenger, the same boosted model trained only on rows whose target day is on or before the first origin of the window. And damped trend ETS, which needs no training. Both are compared with the champion as it is in the registry.

**Rule.** A candidate replaces the champion only if both hold:
- its mean absolute error over the window is lower than the champion's, and
- its error is lower in at least 3 of the 4 weeks.

If both candidates pass, the one with the lower error wins. If the champion was trained on a day after the first origin, it has seen part of the window, the comparison is not fair, and nothing is promoted that week.

**Promotion.** The model that was compared is the one registered and given the alias `@champion`, with its kind and training day as tags. It is not refitted on the newest weeks, so next week's window is new to it and the next comparison is fair. The snapshot serves the new champion from its next run, ETS included.

**Limits known in advance.** The current champion, version 1, was trained on data to 2026-12-09, so the first fair comparison needs data to 2027-01-06 and nothing can be promoted before then. Four weeks is a short window, and the rule of 3 better weeks is there so that one unusual week does not decide it. The champion and challenger are refitted from fixed settings, so retraining does not search for new settings.

## 18. Weekly brief, number check fixed before the first run (2026-12-11)

No brief has been written before this entry. The code is `src/fuelmon/brief.py`, tested with a fake model.

**How it is written.** Each Monday the model `openai/gpt-4.1-mini` on GitHub Models writes a brief in Greek and one in English, under 180 words each. It is told to call tools for every number and to compute none. The tools return numbers from the validated data: the national median price of each fuel now and 7 days before, the prefectures with the largest moves, Brent in euros, EUR/USD and the ex refinery price, the margin flags of entry 15, and the 7 day forecast with its backtest error.

**Check.** Every number in the text is found, after taking out ISO dates and the 95 in the fuel's name. A number is supported if some value returned by a tool, or 100 times that value, rounds to it at the decimals written. Signs are ignored, so a fall written as a positive number is accepted. The day, month and year of a returned date are also accepted. Any other number is flagged.

**Rule.** A brief with at least one flag is not published. The flag rate is the share of numbers flagged, and it is kept for every brief, published or not, in the release asset `briefs.json`. The monitoring page shows the latest published brief and the checks of the last 8.

**Limits known in advance.** The check is about numbers only. A wrong word, such as "rose" for a fall, or a wrong reason, passes. A small whole number written in text can match many returned values, so the check is weaker for whole numbers than for decimals. The free tier of GitHub Models has a daily limit of requests per model, so a run can fail on a busy day, and then no brief is published that week.

## 19. Weekly brief, change of model provider (2026-12-11)

A correction to entry 18. The first run on 2026-12-11 failed before any brief was written: GitHub Models was retired on 2026-07-30, and its endpoint now answers every request with the text "OK". The brief now uses `openai/gpt-oss-120b` through the Groq API, with a key stored as the repository secret `GROQ_API_KEY`. Groq's free tier needs no card and has per model limits of requests and tokens per minute and per day, far above one run a week. Nothing else in entry 18 changes: the tools, the check and the publication rule are the same, and no brief had been seen when this change was made.

## 20. Weekly brief, first run (2026-12-11)

Run once on the branch of this change (run 48788147013), with data to 2026-12-10. Both briefs called all five tools.

| Language | Numbers | Flagged | Flag rate | Published |
| --- | --- | --- | --- | --- |
| English | 25 | 0 | 0% | Yes |
| Greek | 24 | 3 | 12.5% | **No** |

- **The Greek brief was withheld by the rule.** All three flags are the 95 in "βενζίνη 95", a name of the fuel that the checker of entry 18 does not take out. It only takes out "unleaded 95", "αμόλυβδη 95" and "u95". So the flags are a gap in the checker, not invented numbers, but the rule was applied as written.
- **The Greek text also has errors the checker cannot see.** It says the small fall in the pump price "is linked to" the rise in Brent, which reverses the reasoning, and it has grammar errors. The English text has no such error that I found. This is the limit stated in entry 18: words and reasons are not checked.
- Two earlier runs on 2026-12-11 wrote nothing. One got a 403 because Groq refuses Python's default User-Agent. The other hit the free tier's limit of 8000 tokens per minute. Both are fixed in this change.

What closes the rest: a fix to the fuel names in the checker can only be made in a later entry and applies from the next brief, and the Greek quality needs either a model that writes Greek better or a review step, neither of which is decided here.

## 21. Weekly brief, a fuel name added to the checker (2026-12-11)

A correction to the checker of entry 18, made after the first run of entry 20. "βενζίνη 95", in any case form, is now taken out with the other names of the fuel, so its 95 is not counted as a number. It applies from the next brief. The Greek brief of entry 20 stays withheld and stays in the history with its 3 flags. Nothing else in the check or the rule changes.

## 22. LLM fallback for the parser, rule fixed before the first run (2026-12-11)

Nothing has been extracted by a model before this entry. The code is `src/fuelmon/fallback.py`, tested with a fake model on a real bulletin.

**When it runs.** Only in the daily load, only when a Groq key is set, and only for a bulletin the parser cannot read or that fails validation. Backfills never use it.

**Rule.** The model, `openai/gpt-oss-120b` on Groq, gets the bulletin's text and returns each printed row with its label and its prices by fuel. The result is accepted only if both hold:
- every price is printed, character for character, on the text line of its row label or on the line after it, so the model can place printed numbers in columns but cannot invent one or take one from another row, and
- the bulletin built from them passes the same validation as the parser's, with the price date read by the parser's own code.

An accepted bulletin is written with the status `ok_llm` in `bulletin_runs`, with the parser's errors kept as a warning, so how often the fallback is used is a count of that status. A refused one is treated as today: nothing is written and the run opens an issue.

**Measurement.** One run, writing nothing to the tables:
- **Sample, fixed now:** the bulletin of the 15th of April and October of each year from 2017 to 2026, or the next published day when that day has none, 20 bulletins. For each, whether the fallback is accepted, and on accepted ones the share of cells equal to the parser's.
- **Failed history:** every day whose latest run did not pass and that has no stored prices, and how many the fallback would have accepted.

**Limits known in advance.** A price placed in the wrong fuel column of its own row passes the first check, and only the validation's order and ratio checks can catch it. The free tier's limit of tokens per minute is close to the size of one bulletin, so a long bulletin can fail on the limit. A bulletin that is wrong in itself, such as one that states another day, is refused, as it should be.

## 23. LLM fallback, first result under entry 22: it fails (2026-12-11)

`results/fallback_eval.json`, run at commit `188034c` of the branch `fix/fallback-eval`. A first run on `main` stopped at its first bulletin, because Groq's JSON mode refused the answer and the error ended the whole run. That run produced no result. The fix is in the same pull request as this entry.

**Failed.** The fallback was accepted on 3 of the 20 fixed bulletins (2021-04-15, 2022-10-15 and 2023-10-15). On none of the 21 days that never loaded would it have been accepted.

**Passed, on what was accepted.** On the 3 accepted bulletins, all 867 cells equal the parser's. No accepted value was wrong.

**Why the rest were refused.** On 17 of the 20 and on 6 of the 21, rows were refused because its number of prices differed from the number of fuel columns the answer declared. The code dropped any declared column whose key is not one of its six fuel keys, so a column given another name shortens the list. The answer's declared columns were not saved, so how many refusals come from this and how many from the model is not known. Some rows also put an empty cell at the end where the bulletin has it in the middle, which is the wrong-column error named in entry 22, and these were refused too.

**The other 15 failed days.** Each has no price date and none of the core fuel columns in its text, the same as the parser found. They are refused as they should be, and the fallback cannot rescue them.

**What closes the rest.** A change to how columns are declared, written as a new rule before a new run on a new fixed sample. This entry is not changed by it.

## 24. LLM fallback, second rule, fixed before its run (2026-12-11)

Written after entry 23 was seen and before any run under this rule. Entry 23 stands as it is.

**What changes.** Only how the answer's columns are read. Each declared column name is mapped to a fuel key: an exact key, or a name that clearly marks one fuel (heating, 100, 95, super, autogas or LPG, diesel, in that order, ignoring case and accents). An unknown or doubled column refuses the whole answer, where before it was dropped silently and shifted every price after it. The prompt now names the six keys the answer must use. The declared columns are saved in the results.

**What does not change.** Every price must still be printed on its row's line, and the bulletin must still pass the same validation, with the date read by the parser's code. The model, the daily-only use and the `ok_llm` status are as in entry 22.

**Measurement.** One run, writing nothing to the tables, saved as `results/fallback_eval_2.json`:
- **New sample, fixed now:** the bulletin of the 15th of January and July of each year from 2017 to 2026, or the next published day, 20 bulletins, none shared with entry 22's sample. For each, whether it is accepted, and on accepted ones the share of cells equal to the parser's.
- **Failed history:** the same query as entry 22, every day that never loaded.

**Reading it.** The fallback is worth keeping on if it is accepted on at least 15 of the 20 and no accepted cell differs from the parser. If not, it stays wired in, since it can write nothing unchecked, and the result is reported as a failure.

## 25. LLM fallback under entry 24: no valid result (2026-12-12)

**Failed, and the measurement itself did not complete.** Entry 24's pass mark cannot be read from this run.

**Two runs.** The first, at commit `d0f945b`, printed nothing and was cancelled at the 90 minute job limit with no file, so where it stalled is not known. The harness was then changed to print and save after each bulletin, with no change to the rule. The second, at commit `91c3d8b`, stopped at its 100 minute step limit. Its partial file is `results/fallback_eval_2.json`.

**What the second run shows.**
- **Sample.** On 15 of the 20 bulletins the model API refused the request with a rate limit (status 429) after its retries, so the model never answered. The answer was cut at 300 characters, so whether the limit was per minute or per day is not known. Each refusal took about 4 minutes of retries, which is why the run ran out of time.
- **Answered.** 5 bulletins got an answer, and none was accepted.
  - 2017-03-14 and 2017-07-16 were refused because cells printed as `0,000` were read as a price of zero. The parser reads `0,000` as an empty cell, so this is a fault in the fallback's code, not in the model.
  - 2023-07-18 and 2026-07-15 were refused because the price order broke in 51 and 49 prefectures. The model declared a super column that these bulletins do not have, so every price after it shifted. The validation caught it, as entry 22 said it would.
  - 2020-07-15 was refused because its rows had fewer prices than the columns declared.
- **Failed history.** 15 of the 21 days were reached before the limit. None was accepted. 12 have no price date, as in entry 23, and 3 hit the rate limit.

**What this means.** No wrong price reached the tables or the accepted set, because nothing was accepted. Whether the fallback works under entry 24 is not known. Two things are known to block it: the free tier's limit makes a 41 bulletin run longer than the job allows, and `0,000` cells are refused. The second was found in this run, so fixing it needs a new rule and a new sample. The fallback stays wired into the daily load, where it can write nothing unchecked.

## 26. Correction to entry 25: the limit was per day (2026-12-12)

This corrects entry 25, which said whether the rate limit was per minute or per day is not known. The saved reasons in `results/fallback_eval_2.json` name it. Every one of the 18 refusals, 15 in the sample and 3 in the failed history, says the limit was on tokens per day, with a limit of 200000 for this model on the free tier. By the third bulletin of the sample, 199434 of those tokens were already used that day. Which earlier calls used them is not recorded.

What this changes. A measurement shares the day's 200000 tokens with the weekly brief and any other run that day, so it has to start on a day with the limit unused. How many tokens one bulletin needs in full was not measured. The daily load is affected too: on a day the limit is used up, the fallback is refused and the day fails as it would without it. Entry 25's other findings stand.

## 27. LLM fallback, third rule, fixed before its run (2026-12-12)

Written after entries 25 and 26 were seen and before any run under this rule. Those entries stand as they are.

**What changes.**
- A cell printed as `0,000` is read as an empty cell, as the parser reads it. It must still be printed on its row's line.
- A refusal for the daily token limit no longer counts as a refused bulletin. The run stops, keeps what it has, and a later run continues from that file. A bulletin refused only by the API is tried again.
- The run waits 65 seconds between model calls, for the per minute limit.
- The tokens each call used are saved.

**What does not change.** Every price must be printed on its row's line, the bulletin must pass the same validation with the date read by the parser's code, and declared columns are read as in entry 24. The model, the daily-only use and the `ok_llm` status are as in entry 22.

**Measurement.** Runs that write nothing to the tables, continued across days if the daily limit stops one, saved as `results/fallback_eval_3.json`:
- **New sample, fixed now:** the bulletin of the 15th of March and September of each year from 2017 to 2026, or the next published day, 20 bulletins, none shared with the earlier samples.
- **Failed history:** the same query as entry 22, after the sample.

**Reading it.** The fallback is worth keeping on if it is accepted on at least 15 of the 20 and no accepted cell differs from the parser. The result is read only when all 20 have an answer from the model. If not, it stays wired in, since it can write nothing unchecked, and the result is reported as a failure.

## 28. LLM fallback under entry 27: it fails, and it accepted wrong prices (2026-12-12)

`results/fallback_eval_3.json`, run at commit `c91b96d`. All 20 bulletins of the sample got an answer from the model before the daily limit stopped the run, so entry 27's pass mark can be read. The failed history was not reached.

**Failed, on both counts.**
- **Accepted on 9 of the 20**, below the mark of 15.
- **Wrong prices were accepted.** Of 2448 cells in the 9 accepted bulletins, 2244 equal the parser's. The other 204 are in 2018-03-15 and 2019-03-15, 102 in each. In these two bulletins the heating oil column is printed before the autogas column. The model declared the columns in the order the prompt lists them, autogas first, so every prefecture's autogas and heating prices were swapped. Every price was printed on its row's line, and the validation's order and ratio checks did not catch the swap. This is the limit entry 22 named, and it happened.

**Why the other 11 were refused.**
- 7 because the price order broke in 8 to 51 prefectures. In the bulletins from 2023 on, the model declared a super column that is not printed, so the prices after it shifted.
- 3 because too few prefectures had a diesel price or a price was out of range.
- 1 because the model did not return JSON.

**Each call used 4600 to 5604 tokens**, so the free tier's 200000 a day holds about 35 bulletins.

**What this means.** Entries 22, 24 and 27 said the fallback could write nothing unchecked. This run shows that it can accept wrong prices, so that is no longer true. The fallback is turned off in the daily load from this commit: the daily workflow no longer passes the model key, and without it the load runs as before the fallback. The code and its tests stay. Turning it on again needs a rule that catches a swap between two columns of the same row, written and measured before it is turned on.

## 29. The margin flags are recomputed monthly (2026-12-22)

The rule of entry 14 and its thresholds are unchanged. `margin` now runs on the 6th of each month as well as by hand, and from `main` it stores the result as the asset of the `margin` release. The monitoring page and the weekly brief use that file when it exists and the committed `results/margin.json` otherwise. The committed file stays as the record of the first run, the one the text above quotes. A later list can differ from it because the 90-day window has moved.

## 30. Did the VAT cut on 19 islands reach the pump: rules (2026-12-23)

**The event.** From 1 January 2026 VAT is 30% lower, 17% instead of 24%, on the islands of the North Aegean region, Samothrace and the Dodecanese with up to 20,000 residents. The tax authority's [circular E.2113/2025](https://www.aade.gr/egkyklioi-kai-apofaseis/e-2113-31-12-2025) lists 24 islands by name. Lesbos, Kos, Samos, Chios and Leros had the lower rate already, so it is new on 19. Only tobacco and vehicles are left out, so fuel is in.

**What had been seen before this was written.** In iMEdD's data, not in these bulletins: the gap of seven prefectures to the mainland median by month for four fuels, and the daily gap to Attica for unleaded 95 from 22 December 2025 to 20 January 2026. The Dodecanese, Lesbos and Samos visibly fell on 2 January, by 1 to 2 cents. So the direction for unleaded 95 is not a prediction. Its size against the tax, the other fuels, the comparison with fake dates and the exact p value had not been computed.

**Data.** The bulletins themselves, read with this project's parser, for October to 27 February of two winters and for 24 November to 21 December 2026. The days after 27 February 2026 are left out because of the crisis window of entry 12. The prices used are in `results/island_vat_prices.csv`, so the result does not need the warehouse.

**The dose.** A bulletin has one price per prefecture, not per island. The dose of a prefecture is the share of its residents, 2021 census, who live on an island where the rate is new: Samos 24%, Dodecanese 18%, Lesbos 17%, Chios 3%, Evros 2%, all others 0. Shares of residents stand in for shares of stations, which the bulletins do not give. This is the weakest part. If the small islands have fewer stations per resident, the true pass-through is higher than the estimate, and the other way round.

**The estimate.** For each prefecture, the mean log price of days 8 to 35 after the start minus that of the 28 days before it. Across the prefectures this change is regressed on the dose times log(1.17/1.24), with a constant and one more for island prefectures. The slope is the pass-through: 1 means all of the cut, 0 none. The first 7 days are left out so that stations can sell what they had.

**Main fuels:** unleaded 95 and diesel. Heating oil and autogas are reported too, and nothing is concluded from them alone.

**How it can fail.**
- **Exact test.** The four island doses are handed to the 13 island prefectures in every possible way, 17,160 of them. The p value is the share of these with a slope at least as far from zero. The range holds the values that are not rejected at 10%.
- **Fake starts.** The same number for every Monday on which nothing happened, in this winter before the cut and in the winter before. If one in ten or more is as large as the real one, the result is not separated from normal movement.

**Reading it.** "The cut reached the pump" needs, for a main fuel, a p value below 0.10 and fewer than one fake start in ten as large. "Most of it" needs an estimate above 0.5 as well. "It lasted" is read from the same regression one year apart, 24 November to 21 December 2026 against the same days of 2025, under the same exact test. A year is long, so other things that moved these islands are in it too.

## 31. Did the VAT cut on 19 islands reach the pump: it passes entry 30, and that is not enough (2026-12-23)

`results/island_vat.json`, first run after entry 30 was pushed in commit 31bd5f8. One of the 328 bulletins, 2026-12-13, was not read.

**Under the rules of entry 30.** Pass-through 28 days before against days 8 to 35 after:

| Fuel | Pass-through | 90% range | p, no effect | Fake starts as large |
| --- | --- | --- | --- | --- |
| Unleaded 95 | 0.76 | 0.40 to 1.18 | 0.004 | 0 of 16 |
| Diesel | 0.62 | -0.06 to 1.30 | 0.128 | 0 of 16 |
| Heating oil | 1.42 | 0.88 to 1.96 | 0.001 | 1 of 16 |
| Autogas | 2.05 | -0.12 to 4.22 | 0.120 | 0 of 16 |

Unleaded 95 passes: the p value is below 0.10, no fake start is as large, and the estimate is above 0.5. Diesel fails on the p value. One year later unleaded 95 is not separated from zero (0.74, p 0.214), so "it lasted" is not shown.

**Why the pass is not believed.** The weekly path of each prefecture was in the same output. It shows Samos, the prefecture with the largest dose, falling against the other islands from the middle of December, before the cut. Three checks were then added. They were chosen after the result was seen.

| Unleaded 95 | Pass-through | p, no effect |
| --- | --- | --- |
| 7 days before against days 4 to 10 after | 0.12 | 0.662 |
| 14 days before against days 8 to 21 after | 0.34 | 0.297 |
| 18 to 31 December against 20 November to 17 December, both before the cut | 0.52 | 0.294 |

A tax that changes on one day should show in a narrow window around it. Here most of the estimate comes from slow moves, and part of it was there before the cut. The exact test of entry 30 did not catch this, because it asks whether other islands could give such a slope, not when the prices moved.

**What this means.** The data do not show that the cut reached the pump, and they do not show that it did not. The Dodecanese did fall by about 0.7% against the other islands on 2 January, in one step and near the size that a full pass-through would give for them (1.0%), but one prefecture is not a test. Heating oil holds up best in the narrow windows (0.62 and 0.91, p 0.097 and 0.053), and entry 30 said that nothing would be concluded from it alone.

**What would settle it.** Prices per island. The Observatory has them per station, but its search is closed to automatic collection on purpose, so they were not collected.

## 32. Author names in the commit history (2026-12-23)

The author names in the history of `main` were cleaned on this day, so every commit id from the first changed commit on is new. The files, the order and the dates of every commit are the same, which was checked commit by commit before the change. Commit ids quoted in this repository are the original ones, up to `66101bc`. They still open on GitHub through the tags and the pull requests, which also keep the original push times.

## 33. The tables move from Databricks to files in this repository (2026-12-24)

**Why.** The free Databricks warehouse has not started since 15 December, so nothing was loaded, forecast or scored for ten days. The rules, the parser checks and the model are not touched by this change. Only the place of the tables is new: Parquet files in the `data` branch, merged with DuckDB on the same keys, one commit per load. The model registry moved from MLflow on Databricks to `models/registry.json` in the same branch.

**How the history came over.** The warehouse was not needed for it. Every load had left its CSV file in the workspace, 188 files, and the champion could still be downloaded. The files were replayed in the order they were loaded.

**Checks before the switch.** All against what this project had already published:

| Check | Result |
| --- | --- |
| Snapshot rebuilt for 2026-12-10, 255 series with 90 days of prices and 7 forecasts | identical |
| Margin flags of entry 15 | identical |
| Backtest of entry 8, data cut at 2026-12-09 | identical, every score and interval |
| Days whose bulletin never loaded | 21, the ones of entry 7 |

**What is different.**
- `bulletin_bronze`, the copy of every cell as read with the empty ones, is not kept. Nothing read it, and the hash and address of each bulletin are in `bulletin_runs`.
- A stored row changes only when its value changes, so `run_id` names the load that brought the current value and not the last load that saw it.
- The same key twice in one load is now an error. DuckDB would keep one of the two silently.
- Old entries name tables as `workspace.fuel.*` and the model as `workspace.fuel.price_forecast`. They are now `fuel.*` and `price_forecast`.

**The days without forecasts.** No forecast was made on 11 to 22 December, and none is added afterwards. The live errors of entry 16 skip those days.

**The bulletin of 2026-12-13.** It would have stopped the daily load even with the warehouse running. The digits of its header `100` are in two fonts, so the parser read `10` and `0` and found no column for unleaded 100. Touching pieces that form `100` are now joined. The bulletin has a test with values read by eye. Entry 31 was written without this day and is not rerun.

## 34. The verdict of entry 8 depends on the weekday (2026-12-24)

**How it was found.** While checking entry 33 the backtest was first run on data to 2026-12-10, one day more than entry 8. The weekly forecasts then start on Fridays instead of Thursdays, and the model beat naive by the rule. So the same backtest was run for all seven weekdays, by cutting the data one day earlier each time. **This was done after seeing one result, so it is a check and not a new decision.** All seven are in `results/backtest_weekdays.json`. MAE in cents per litre:

| Forecasts made on | Naive | ETS | Model | Model minus naive | 95% interval | Beats naive |
| --- | --- | --- | --- | --- | --- | --- |
| Monday | 1.97 | 1.66 | 1.77 | -0.20 | -0.36 to -0.04 | yes |
| Tuesday | 1.97 | 1.73 | 1.83 | -0.14 | -0.27 to -0.01 | yes |
| Wednesday | 1.91 | 1.65 | 1.81 | -0.11 | -0.25 to +0.03 | no |
| **Thursday, entry 8** | 1.85 | 1.59 | 1.75 | -0.10 | -0.24 to +0.05 | **no** |
| Friday | 1.69 | 1.42 | 1.53 | -0.15 | -0.28 to -0.02 | yes |
| Saturday | 1.66 | 1.39 | 1.48 | -0.18 | -0.35 to -0.03 | yes |
| Sunday | 1.95 | 1.55 | 1.78 | -0.18 | -0.35 to -0.01 | yes |

**What this means.** The decision of entry 8 stands, because its rule was fixed first. But "no better than naive" was partly the weekday: the model has the lower error on all seven, by 0.10 to 0.20 cents, and passes the rule on five. The seven runs share the same year and the same shocks, so they are not seven independent tests. ETS has a lower error than the model on every weekday. No interval was planned for that comparison, so it is reported and not claimed as a win.

**The mistake in the design.** Entry 6 took one forecast a week to save computing time and did not ask whether the day matters. The next rule should use every day as a starting day, resample whole weeks, compare both the model and ETS with naive, and score only days after this entry.
