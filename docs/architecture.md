# Architecture

Everything runs on free tiers. GitHub Actions does the work on a schedule, Databricks Free Edition holds the data and the model registry, and the API on Azure Container Apps scales to zero.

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

  subgraph DBX[Databricks Free Edition]
    DELTA[(Delta tables<br/>bronze, silver, market,<br/>refinery, forecasts_served)]
    REG[(MLflow registry<br/>price_forecast @champion)]
  end

  FP --> DAILY
  MK --> DAILY
  RF --> DAILY
  IM -.-> AGR[agreement<br/>parser check, run by hand]
  DELTA -.-> AGR
  DAILY -->|bad bulletin| ISSUE[GitHub issue]
  DAILY --> DELTA
  DELTA --> SNAP
  REG --> SNAP
  SNAP --> ASSET[Release asset<br/>snapshot.json]
  ASSET --> MON
  MON --> DELTA
  MON --> PAGES[GitHub Pages<br/>monitoring page]
  MON -->|rule fires| ISSUE
  DELTA --> RET
  REG --> RET
  RET -->|wins by the rule| REG
  ASSET --> BRF
  DELTA --> BRF
  BRF <--> GROQ[Groq API<br/>gpt-oss-120b]
  BRF --> HIST[Release asset<br/>briefs.json]
  HIST --> MON
  REL --> GHCR[ghcr.io image]
  GHCR --> API[FastAPI on Azure<br/>Container Apps]
  ASSET --> API
```

## How the pieces fit

- **Ingestion runs in Actions, not Databricks.** Databricks Free Edition has limited outbound internet, so the runner downloads and parses the bulletins and loads them through the SQL Statement API. A bulletin that fails validation writes nothing and opens an issue.
- **The API holds no state.** It reads `snapshot.json`, a release asset rebuilt after each daily load, so it needs no database connection and no model library. It refreshes the file hourly.
- **Every served forecast is kept.** The monitor stores the snapshot's forecasts in `forecasts_served` and scores them once the real price is published. This is the daily feedback loop.
- **Promotion is a rule, not a habit.** The weekly retrain compares a challenger and ETS with the champion on the last 4 weeks, on weeks none of them was trained on, and moves the `@champion` alias only when the rule of VALIDATION entry 17 holds.
- **The LLM writes and does not compute.** The brief's numbers come from tools over the validated data, and a checker withholds any brief with a number no tool returned.
- **Secrets.** Databricks and Groq keys are repository secrets. Azure is reached through OIDC, with no stored credential. No secret is written to code or logs.
