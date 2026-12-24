# Architecture

Everything runs on free tiers. GitHub Actions does the work on a schedule, the `data` branch of this repository holds the tables and the model registry, and the API on Azure Container Apps scales to zero.

```mermaid
flowchart LR
  subgraph Sources
    FP[fuelprices.gr<br/>daily PDF bulletins]
    MK[FRED Brent<br/>ECB EUR/USD]
    RF[Ex refinery prices<br/>backend and mirror]
    IM[iMEdD Lab dataset]
  end

  subgraph Actions[GitHub Actions]
    DAILY[daily<br/>parse, validate, load]
    SNAP[snapshot<br/>forecast with champion]
    MON[monitor<br/>score served forecasts]
    RET[retrain<br/>weekly challenger and ETS]
    BRF[brief<br/>weekly LLM brief and checker]
    REL[release on tag v*<br/>build, push, deploy]
  end

  subgraph DATA[data branch]
    TABLES[(Parquet files<br/>prices, runs, market,<br/>refinery, forecasts_served)]
    REG[(Model registry<br/>price_forecast, champion)]
  end

  FP --> DAILY
  MK --> DAILY
  RF --> DAILY
  IM -.-> AGR[agreement<br/>parser check, run by hand]
  TABLES -.-> AGR
  DAILY -->|bad bulletin| ISSUE[GitHub issue]
  DAILY --> TABLES
  TABLES --> SNAP
  REG --> SNAP
  SNAP --> ASSET[Release asset<br/>snapshot.json]
  ASSET --> MON
  MON --> TABLES
  MON --> PAGES[GitHub Pages<br/>monitoring page]
  MON -->|rule fires| ISSUE
  TABLES --> RET
  REG --> RET
  RET -->|wins by the rule| REG
  ASSET --> BRF
  TABLES --> BRF
  BRF <--> GROQ[Groq API<br/>gpt-oss-120b]
  BRF --> HIST[Release asset<br/>briefs.json]
  HIST --> MON
  REL --> GHCR[ghcr.io image]
  GHCR --> API[FastAPI on Azure<br/>Container Apps]
  ASSET --> API
```

## How the pieces fit

- **The database is files under git.** The tables are small, about 800,000 prices in 2 MB, and are written once a day by one job, so they need no server. DuckDB merges each load on the table's key and rewrites only the files that changed, and the job commits them. History, undo and a public download come with git. The tables were in Databricks until its free warehouse stopped starting (VALIDATION entry 33). A bulletin that fails validation writes no price and opens an issue.
- **The API holds no state.** It reads `snapshot.json`, a release asset rebuilt after each daily load, so it needs no database connection and no model library. It refreshes the file hourly.
- **Every served forecast is kept.** The monitor stores the snapshot's forecasts in `forecasts_served` and scores them once the real price is published. This is the daily feedback loop.
- **Promotion is a rule, not a habit.** The weekly retrain compares a challenger and ETS with the champion on the last 4 weeks, on weeks none of them was trained on, and changes the champion only when the rule of VALIDATION entry 17 holds.
- **The LLM writes and does not compute.** The brief's numbers come from tools over the validated data, and a checker withholds any brief with a number no tool returned.
- **Secrets.** The Groq key is a repository secret. Azure is reached through OIDC, with no stored credential. No secret is written to code or logs.
