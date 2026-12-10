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
