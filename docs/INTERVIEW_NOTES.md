# Interview notes

## Phase 0: feasibility spike

### What was built

No product code. A one page data inventory ([PHASE0_DATA_INVENTORY.md](PHASE0_DATA_INVENTORY.md)), a record of the decisions taken before any result ([VALIDATION.md](../VALIDATION.md)), and a small probe (`fuelmon.reachability`) that checks every source from a GitHub runner.

### Why each choice was made

- **Check the data before the design.** Three of the original assumptions changed: the iMEdD prefecture history starts in 2022, not 2017, a real ex refinery price exists, and plain text extraction from the PDFs gives wrong numbers that still look valid.
- **Read the listing page, never build file URLs.** File names on fuelprices.gr are irregular (single digit days, copies, corrected files with Greek suffixes).
- **Rescope question 2.** Costs per prefecture are not observed, so "more than costs explain" cannot be tested. The margin over the refinery price, compared with the prefecture's own history and its peers, can.
- **Standard library only in the probe.** It must run on a bare runner with no install step that could itself fail.

### Alternatives rejected

- **Use iMEdD as the main history.** Rejected: it covers 2022 on only, about 4% of its rows have shifted columns, and its license is non commercial.
- **Use `pdftotext -layout` for parsing.** Rejected: on 2025-06-11 it moved the autogas column down one row for every prefecture.
- **Copy the mirror of refinery prices.** Rejected for code, because it is AGPL. We call the same public backend ourselves.

### Questions an interviewer would ask

1. **Why not just scrape the PDFs and start modelling?** Because a parser error that shifts a column passes every range check. I found one on a single spot check. The parser is checked against an independent dataset before any model uses it.
2. **What is the "margin" you report?** Pump price before VAT minus the ex refinery price, which already includes excise. It is a gross margin for distribution and retail, not profit.
3. **How do you know GitHub Actions can reach a Greek government site?** The `reachability` workflow runs the same probes from a runner and fails if a required source does not answer.
4. **What did you drop and why?** Super and heating diesel from the forecast, because one stops and the other is seasonal. And the claim that I can explain spreads by costs, because I do not observe costs.
5. **What would make you stop the project?** If the runner could not reach fuelprices.gr. The fallback would be the iMEdD feed, with its gaps and its license written in the README.

## Phase 1, step 2: bulletin parser and validation

### What was built

- `fuelmon.parse_bulletin` reads a daily prefecture bulletin with pdfplumber. Every word keeps its position. Columns come from the header labels, rows from words on the same line, and each price goes to the nearest header column.
- `fuelmon.prefectures` holds the 51 prefecture names and maps the garbled names of the old font (up to mid 2020) back to them.
- `fuelmon.validate` runs the checks that stop the pipeline: the date printed in the bulletin, missing or unknown prefectures, price ranges, the usual order between fuels, and day over day moves.
- `fuelmon.agreement` compares the parser with iMEdD on a sample of days fixed in `VALIDATION.md` before the run.
- Ten real bulletins, one per layout era plus the odd cases found by the agreement run, are test fixtures.

### Why each choice was made

- **Positions instead of text.** Text extraction moved a whole column by one row on at least two days and gave prices that pass every range check. With positions, a price that sits far from every column, or two prices in one column, stop the parse instead of shifting silently.
- **A fixed character map for the old font.** The old font prints Τ as Σ, Ι as Η and so on, always the same way. Garbling each canonical name with the same map and looking it up exactly is simpler and safer than fuzzy matching. A test checks that no two names collide.
- **Order checks between fuels.** Range checks alone cannot catch a column shift, because autogas in the diesel column is still a plausible number. The ratio of diesel to unleaded 95 can catch it.
- **Rule before result.** The sample and the meaning of "agree" were committed and pushed before the first run.

### Alternatives rejected

- **Fuzzy name matching** (edit distance). Rejected: it can match the wrong prefecture without saying so.
- **Camelot or tabula for tables.** Rejected: an extra Java or Ghostscript dependency, and the header spans three lines with labels that move between eras.
- **An LLM to read the PDFs.** Kept for Phase 3 as a fallback only, accepted only when it passes the same validation.

### Questions an interviewer would ask

1. **How do you know the parser is right?** Ten real bulletins from every layout era with values read by eye, a match with iMEdD on the 2017 national row, and an agreement rate of 98.17% with iMEdD on a sample of days fixed in advance. Every difference I checked by hand was a column shift in iMEdD, not in my parser.
2. **What happens when the ministry changes the layout?** If a header label is missing or a price falls between columns, the parse stops. The daily job then opens an issue and writes nothing.
3. **Why are some limits warnings and others errors?** A missing prefecture is a gap, not wrong data, so up to two are a warning. A price out of range or a broken fuel order points to a parse error, so it stops the run.
4. **How did you choose the jump limit?** From the national series: the largest daily move from 2017 to 2026 is about 6 cents. The error limit is 30 cents, five times that.
5. **What did you get wrong along the way?** Two things. My own expected value for the Kyklades in 2019: the test failed, I checked the word positions, and the parser was right, because that row has no Super price. And a silent skip: on 2017-03-14 the Karditsa row is printed twice on top of itself, and the first parser dropped it without an error, so it looked like a gap in the data. Only rebuilding the words from deduplicated characters showed it. The lesson: a missing row is a finding to explain, not a gap to accept.

## Phase 1, step 3: loading into Databricks

### What was built

- `fuelmon.databricks`: a small client for the SQL Statement Execution API and the Files API, standard library only.
- `fuelmon.store`: the schema `workspace.fuel`, a volume for landing files, and five Delta tables: `bulletin_runs` (every attempt, passed or failed), `bulletin_bronze` (every parsed cell as read), `prices_silver` (one price per day, prefecture and fuel), `brent_daily` and `eurusd_daily`.
- `fuelmon.market`: Brent from FRED and EUR/USD from the ECB, with header and range checks.
- `fuelmon.ingest` and two workflows: `daily` on a cron and `backfill` by hand, one year at a time. A failed run opens an issue.

### Why each choice was made

- **Ingestion runs in GitHub Actions, not in Databricks.** Databricks Free Edition has limited outbound internet. Actions can reach the sources, as the reachability check showed.
- **CSV into a volume, then one SQL statement.** One upload and one `MERGE` per batch instead of thousands of `INSERT` statements. The landing file stays as a record of what was loaded.
- **`MERGE` on the key for silver, append for bronze.** Loading a day twice keeps one price in silver, while bronze keeps every load for audit.
- **A token, not OIDC, for Databricks.** OIDC from GitHub to Databricks is set up in the account console, which Free Edition does not have. The token lives only in GitHub secrets, has a 90 day life, and the client never puts it in an error message (a test checks this). Azure, in the release step, will use OIDC as in the earlier project.
- **Daily stops, backfill goes on.** A daily failure needs a person today. A backfill failure is one of many to read in one report.

### Alternatives rejected

- **`databricks-sql-connector`.** Rejected for now: two REST calls do the job without a heavy dependency.
- **Parquet landing files.** Rejected: it adds pyarrow for a few thousand rows a day. CSV with every field quoted is enough.
- **Filling holidays in Brent at load time.** Rejected: filling is a modelling choice and belongs in the feature step, where it can be tested for leakage.

### Questions an interviewer would ask

1. **What happens if the same day is loaded twice?** Silver keeps one row per key because of the `MERGE`. Bronze gets a second copy with a new run id, which is the audit trail.
2. **How would you know if the ministry stopped publishing?** The daily run writes nothing new and `bulletin_runs` shows no new day. A freshness check in the API health endpoint will show the age of the latest day.
3. **Why not stop the backfill at the first error?** Nine years of PDFs have odd days. One report with all of them is more useful than many runs that each stop at the next one.
4. **Where could SQL injection come in?** Values go in as statement parameters or inside an uploaded file, never as text in SQL. Table names are checked against a fixed list.
5. **What is not tested yet?** The SQL itself against the real workspace. The tests use a fake transport. The first real run is the check, and a failure there opens an issue.

## Phase 1, step 4: the forecast

### What was built

- `fuelmon.features`: causal features at a forecast origin. Last price and its age, price changes over 1, 7, 14 and 28 days, Brent in EUR lagged 7 days and its changes over 3, 7, 14 and 28 days, EUR/USD, horizon, day of week of the target, prefecture and fuel.
- `fuelmon.baselines`: naive, seasonal naive and a damped trend ETS written in numpy.
- `fuelmon.model`: one HistGradientBoosting model for every series and horizon, predicting the change from the last price with an absolute error loss.
- `fuelmon.backtest` and `fuelmon.train`: a rolling origin backtest with bootstrap intervals, then training on all data and registration in the Unity Catalog registry as `workspace.fuel.price_forecast`.

### Why each choice was made

- **Predict the change, not the level.** A prediction of zero is the naive forecast, so the model starts from the baseline it must beat.
- **One global model.** 255 series share the same mechanics (Brent, taxes, weekday habits). One model learns them from all series at once, which matters for small prefectures with noisy prices.
- **Absolute error loss.** The score is MAE, and most daily changes are zero. A squared loss would chase the rare large moves.
- **Brent lagged 7 days.** FRED publishes the Brent series several days late. Using the value of the origin day would be look-ahead in a live system even if the backtest looked fine.
- **Intervals by resampling weeks.** All series move together on a given day, so resampling single cells would make the intervals far too narrow.
- **ETS in numpy.** A small grid of damped Holt settings per series is enough as a baseline and avoids a heavy dependency.

### Alternatives rejected

- **LightGBM.** HistGradientBoosting is in scikit-learn, which is already pinned, and handles categories natively.
- **Refitting at every origin.** Thirteen refits over a year give the same answer to the question "does it beat naive" at a fraction of the run time.
- **Choosing the feature set on the real backtest.** That would make the reported score optimistic. The one change (the 3 day Brent change) was made on synthetic data before any real run.

### Questions an interviewer would ask

1. **How do you know there is no leakage?** A test changes every price and market value after an origin and checks that features, training rows and forecasts at that origin do not change.
2. **What if the model does not beat naive?** Then the README says so. Pump prices are sticky, so naive is a strong baseline at 1 to 3 days.
3. **Why bootstrap over origins?** Cells on the same day are correlated. Resampling weeks keeps that structure.
4. **What is not done yet?** The score on real data, which needs the full backfill. Promotion of a new model over the champion, which needs the daily scoring of Phase 2.

## Phase 1, step 5: the API

### What was built

- `fuelmon.snapshot`: after each daily load, forecasts every series with the `@champion` model and writes one JSON file with the forecast and 90 days of history.
- `fuelmon.api`: a FastAPI service that serves that file. It checks each new file before it replaces the old one.
- A Dockerfile, the `snapshot` workflow that publishes the file as a release asset, and the `release` workflow that builds, checks and pushes the image and can deploy it to Azure with OIDC.

### Why each choice was made

- **Serve a precomputed file.** Prices change once a day, so the forecast can be computed once a day. The API then needs no database, no model library and no secret, and it starts in about a second.
- **A release asset as the store.** It costs nothing, needs no extra account, and every version stays visible.
- **Keep the last good file.** If a new file is missing or malformed, the API keeps serving the previous one and reports the error in `/health`.
- **The naive forecast beside the model.** A user can see how far the model moves from the last price.

### Alternatives rejected

- **Loading the model in the container.** It would pull in scikit-learn and pandas and need Databricks credentials at runtime.
- **Databricks Model Serving.** Not available on the Free Edition.

### Questions an interviewer would ask

1. **How fresh is the answer?** `/health` reports the last data day and its age, so a stale feed is visible.
2. **What if the snapshot job fails?** The API serves the last good file, and the age in `/health` grows.
3. **How is the image checked?** The release workflow runs it read-only, as a non-root user, against the committed test snapshot, before it is pushed.


## Phase 2, step 1: ex refinery prices

### What was built

- `fuelmon.refinery`: reads the ex refinery prices of ELPE and Motor Oil for unleaded 95, unleaded 100, diesel, heating diesel and autogas, from two sources, with the same checks.
- A Delta table `refinery_daily`, one value per day, fuel and refinery, in the unit the Ministry publishes.
- The daily job now also reads the Ministry backend. A one time workflow, `refinery-history`, loads the history from 2018-12-15.

### Why each choice was made

- **Two sources.** Without a login the Ministry backend returns only its last 10 posts. The history exists only in a public mirror that has read the same backend twice a day since 2018. On the 75 values both had on 2026-12-11, they agreed on all 75.
- **Data from the mirror, not its code.** The mirror's code is AGPL. Only its data file is read, at a pinned commit, and the README credits it.
- **Store the published unit.** Fuels are in EUR per cubic metre and autogas in EUR per metric ton. Turning tons into litres needs a density, which is a modelling choice. It is made and sourced in the margin step, not hidden in the load.
- **The last value wins.** The mirror sometimes has a day twice, the second time with the missing refinery filled in. Reading the rows in order and keeping the last value per key gives the corrected day.
- **No staff names.** The backend returns the user names of the people who post. They are never stored.

### Alternatives rejected

- **Only collect from today.** Rejected: the pass-through and margin questions need years of history.
- **Scraping the Ministry website.** Rejected: it refused connections in Phase 0, and the backend gives the same numbers as JSON.

### Questions an interviewer would ask

1. **How do you know the mirror is right?** It agreed with the Ministry backend on every value both had. The checks drop days in the future, which the mirror does have (dated 2027), and values outside a plausible range.
2. **What if the mirror disappears?** The history is already in the table. The daily job reads the Ministry directly and does not need the mirror.
3. **What if the backend changes its format?** The parser checks the shape of the answer, and the daily job fails and opens an issue if no usable price comes back.
4. **Why both refineries and not an average?** Keeping both is cheaper than undoing an average later. The analysis can use the mean, and a gap between the two is itself worth seeing.
5. **What is not covered?** Prices before 2018-12-15, so the pass-through model can start there and not in 2017. Autogas needs a density to compare with pump prices per litre.

## Phase 2, step 2: pass-through and asymmetry

### What was built

- `fuelmon.passthrough`: a two stage asymmetric error correction model, Brent to refinery and refinery to pump, fitted per fuel and per group of prefectures, with a block bootstrap.
- A `passthrough` workflow that reads the tables in Databricks and keeps the result as an artifact.
- The rules, regimes and primary tests in VALIDATION entry 12, written before the first run.

### Why each choice was made

- **Two stages.** Brent to pump in one step mixes the refiners and the retailers. With the refinery price in between, a delay can be placed where it happens.
- **Error correction in levels and changes.** Prices and costs wander but move together over time. The model keeps that long run link and measures how fast the price returns to it from above and from below.
- **Simulated response, not single coefficients.** With 15 lags of rises and falls, no one coefficient answers "how fast". Simulating a permanent step of +1 and -1 gives a share reached after 7 days that anyone can read.
- **Two primary tests.** Twelve fits at 5% would find something by chance. National unleaded 95 and diesel decide the headline. The rest describe.
- **Regimes left out, with dates from sources.** 2022 and 2026 had subsidies at the pump and extreme moves. Leaving them out keeps the normal pattern clean, and the full sample with dummies shows how much that choice matters.

### Alternatives rejected

- **statsmodels.** Rejected to keep the dependencies small. The model is ordinary least squares, written with numpy and tested on built data with known answers.
- **Weekly averages.** Rejected: Greek pump prices react within days, so weekly data would hide the asymmetry it is meant to find.
- **Choosing the regime dates from the data.** Rejected: the dates come from news and agency sources, written down before the run.

### Questions an interviewer would ask

1. **What is rockets and feathers?** Prices that rise fast when costs go up and fall slowly when costs go down. Here it means the share passed through after 7 days is larger for a rise than for a fall, with the whole 95% interval above zero.
2. **How do you know the code finds asymmetry when it is there?** Tests build data with a known fast up and slow down adjustment and check that the model finds it, and build symmetric data and check that it does not.
3. **Why a block bootstrap?** Daily errors are correlated. Resampling blocks of 28 days keeps that, where resampling single days would make the intervals too narrow.
4. **What does the model not see?** Station level prices, sales volumes and tax changes inside the period. A tax change moves the long run level and can look like slow pass-through.
5. **What would you do if the long run test fails?** Report that the series has no stable link to its cost in this period, and not read its asymmetry.

## Phase 2, step 3: the retail margin

### What was built

- `fuelmon.margin`: the margin over the refinery price per prefecture, and a flag for a prefecture and fuel whose margin is high against its peers and also higher than its own usual position.
- A `margin` workflow that keeps the result as an artifact, and the rule in VALIDATION entry 14, written before the first run.

### Why each choice was made

- **Compare within the same day.** The refinery price is national, so on any one day it is the same for every prefecture. A prefecture's margin minus its peers' median is then just its pump price minus theirs, before VAT. National subsidies and the unit of autogas drop out, which removes the three biggest sources of error.
- **Two conditions, not one.** High against peers alone would flag islands that are always dearer because of transport. Higher than its own past alone would flag every prefecture in a national price rise. Both together point at a margin that moved apart.
- **Mainland and islands as peer groups.** Island costs differ, so islands are compared with islands.
- **Thresholds in cents, set in advance.** A few cents per litre is what a driver notices. Setting them before the run stops the rule from being bent to produce a list.

### Alternatives rejected

- **A statistical model of expected margin per prefecture.** Rejected: transport and rent costs per prefecture are not observed, so the model would explain the margin with the prefecture itself and could not find anything.
- **Converting autogas to litres with an assumed density.** Rejected: no official density was found, and the relative margin does not need one.

### Questions an interviewer would ask

1. **Does a flag mean profiteering?** No. It means the margin moved apart from similar prefectures and from its own past. Costs that are not observed, a new station or a VAT change could do the same.
2. **Why is the refinery price in the project if it cancels in the flag?** It sets the margin level, which shows how much of the pump price is margin over the years, and it is the input of the pass-through model.
3. **What happens in a subsidy period?** A subsidy at every pump moves all prefectures together, so the relative margin and the flags do not change. A test checks this.
4. **How sensitive is it to the thresholds?** The run reports each prefecture's numbers, not only the flags, so anyone can see how close the next ones are.
5. **What would make the rule better?** Station level prices and volumes, so a prefecture mean is not moved by a few stations.

## Phase 2, step 4: daily monitoring

### What was built

- A `forecasts_served` table that keeps every forecast the API served, with its origin day and model version.
- `fuelmon.monitor`: scores the served forecasts once the real price is published, checks an alert rule, and builds a static page.
- A `monitor` workflow after each snapshot. It opens an issue on an alert and publishes the page on GitHub Pages.
- The alert rule in VALIDATION entry 16, written before anything was scored.

### Why each choice was made

- **Keep what was served, not recompute it.** A forecast rebuilt later could use data that did not exist on the day. Storing the served number is the only honest live score.
- **Compare with the backtest per horizon.** Errors grow with the horizon, so one threshold for all would either miss day 1 problems or flag every day 7.
- **A ratio of 1.5 and 14 days.** The backtest error is itself uncertain by about a fifth, and a single bad week should not page anyone. Both are fixed in advance.
- **A static page on GitHub Pages.** It costs nothing, needs no server, and is rebuilt by the same workflow that checks the rule.

### Alternatives rejected

- **A monitoring service such as Grafana.** Rejected: a running server costs money and adds a login, for a page that changes once a day.
- **Statistical drift tests on the inputs.** Rejected for now: the inputs are a handful of prices, and the error on the published price is what matters to a user.

### Questions an interviewer would ask

1. **How do you know the model still works?** Every served forecast is scored against the price published later, and an issue opens if the error passes 1.5 times the backtest at any horizon.
2. **Why not alert on the first bad day?** Daily errors are noisy. With 14 days scored, one shock does not trip the rule, a lasting shift does.
3. **What if the data stops?** The stale data rule fires after 3 days, and the daily load already opens an issue when it fails.
4. **What does the page cost?** Nothing. GitHub Pages and Actions are free for a public repository.
5. **What would you add next?** Retraining on a schedule, with a new model promoted only if it beats the current one on recent weeks.

## Phase 2, step 5: weekly retraining

### What was built

- `fuelmon.retrain`: each Monday it trains a challenger, scores it, ETS and the champion on the last 4 weeks, and promotes a winner in the MLflow registry.
- The snapshot can now serve an ETS champion as well as the boosted model.
- A `retrain` workflow and the rule in VALIDATION entry 17, written before the first run.

### Why each choice was made

- **The challenger never sees the window.** It is trained up to the first day of the window, so its score is out of sample like the champion's.
- **Promote the model that was compared.** Refitting the winner on the newest weeks would make it see next week's window and break the next comparison.
- **Lower error and 3 of 4 weeks.** A lower average alone can come from one week, and fuel prices have shocks. Both together ask for a steady improvement.
- **ETS as a candidate.** It beat the boosted model in the backtest. If it keeps doing so, the system should serve it rather than defend the more complex model.

### Alternatives rejected

- **Retrain and replace every week.** Rejected: a new model is not a better model, and swapping without a test hides regressions.
- **Search settings each week.** Rejected: tuning on 4 weeks overfits them, and it would make each comparison depend on a search.

### Questions an interviewer would ask

1. **How do you avoid promoting a lucky model?** It has to win overall and in 3 of the 4 weeks, on weeks it never saw.
2. **Why could nothing be promoted for the first few weeks?** The current champion was trained to the end of the backtest, so it has seen those weeks. The code checks this and skips the week rather than compare unfairly.
3. **What if ETS wins?** It is registered as the champion and the snapshot serves it. The API needs no change, since it only reads the snapshot.
4. **How do you roll back?** Set the `@champion` alias back to the previous version in the registry. Every version is kept.
5. **What would you add next?** A longer comparison as weeks accumulate, and live scores from `forecasts_served` in the rule once there are enough.

## Phase 3, step 1: the weekly brief

### What was built

- `fuelmon.brief`: five tools that return numbers from the validated data, a tool loop with GitHub Models, and a checker that flags any number in the text that no tool returned.
- A `brief` workflow each Monday, a history of every brief with its checks, and a section on the monitoring page.
- The check and the publication rule in VALIDATION entry 18, written before the first brief.

### Why each choice was made

- **The model does not compute.** LLMs get arithmetic and data wrong in fluent text. Tools return the numbers and the model only writes words around them.
- **A checker after writing.** Telling a model not to invent numbers does not stop it. Checking every number does, and the flag rate shows how often it tries.
- **Do not publish a flagged brief.** A wrong number in a public text is worse than no text that week.
- **Groq.** Its free tier needs no card and is far above one call a week. GitHub Models was the first choice, but it was retired in July 2026, which the first run found (VALIDATION entry 19).

### Alternatives rejected

- **Give the model a table and ask for a summary.** Rejected: it would still be free to compute differences and round them its own way, and the checker could not tell a correct sum from an invented number.
- **Fix flagged numbers automatically.** Rejected: that hides how often the model invents numbers, which is the measure that matters.

### Questions an interviewer would ask

1. **How do you know the brief is right?** Every number is checked against the tool outputs, and a brief with a flag is not published. Words are not checked, and that is a stated limit.
2. **What is the flag rate?** It is measured on every brief and shown on the page. [TBD] until the first runs.
3. **Why two languages?** The data and readers are Greek, and the portfolio is read in English.
4. **What happens if the API is down or over its limit?** The run fails, nothing is published that week, and the page keeps the last published brief.
5. **What would you add next?** A check on direction words against the sign of the change, so "rose" for a fall is caught too.

## Phase 3, step 2: the LLM fallback for the parser

### What was built

- `fuelmon.fallback`: when the daily bulletin cannot be parsed or fails validation, a model reads its text and returns rows and prices, which are accepted only if every price is printed on its row's line and the result passes the same validation.
- The daily load writes an accepted bulletin with the status `ok_llm`, so its use can be counted.
- A `fallback-eval` workflow that measures it on 20 bulletins fixed in advance and on every day that never loaded, and the rule in VALIDATION entry 22.

### Why each choice was made

- **Ground every number in the PDF.** A model that reads a table can invent a plausible price. Requiring each price to be printed on the row's own line turns the model into a column mapper, which is the part a fixed parser finds hard after a layout change.
- **The same validation, not a looser one.** The fallback is for layouts the parser does not know, not for data that looks wrong.
- **The date from the parser.** A wrong date would file a whole bulletin under another day, so it is never left to the model.
- **Daily only.** Backfills are rerun by hand after a parser fix, which is the better repair for history.

### Alternatives rejected

- **Send the PDF image to a vision model.** Rejected: the free API takes text, and the text layer of these PDFs is good, the hard part is the layout.
- **Let the fallback write with a warning only.** Rejected: an unchecked model output in the price table would undo the validation the rest of the pipeline relies on.

### Questions an interviewer would ask

1. **Can the model invent a price?** Not one that gets written. Every price must be printed on its row's line in the PDF, and the bulletin must pass the validation.
2. **What can still go wrong?** A real price put in the wrong fuel column of its own row. The validation's order and ratio checks catch most of those, and the evaluation measures the rest.
3. **How often is it used?** It is counted as the `ok_llm` status in `bulletin_runs`. [TBD] until it has run for a while.
4. **Why not replace the parser with the model?** The parser is deterministic, free and checked to 98.23% agreement. The model is the fallback, not the source.
5. **How did you measure it?** On 20 bulletins fixed in advance across every layout era, cell by cell against the parser, and on every day that never loaded.

### What happened when it was measured

Three rules, each written before its run, and three failures, all in VALIDATION entries 23 to 28. The first two runs were spoiled by the code and by the free tier's daily token limit. The third got an answer for all 20 bulletins: 9 were accepted, and 2 of those had the autogas and heating columns swapped for every prefecture. Each price was printed on its own row, so the grounding check passed, and the ratio checks did not catch it. The fallback was turned off in the daily load.

**What I would say about it.** Grounding each number in the source stops invented numbers but not numbers put in the wrong column. A column swap needs its own check, for example comparing each column's median with the day before. The value of fixing the rule first is that the failure could not be explained away after the fact.
