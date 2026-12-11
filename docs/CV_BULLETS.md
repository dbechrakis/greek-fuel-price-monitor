# CV bullets

Every number below comes from a result file or a VALIDATION entry in this repository.

- Built a daily pipeline that parses the Greek Ministry's PDF fuel price bulletins for every prefecture since 2017, validates them before loading into Databricks Delta tables, and agrees with an independent dataset on 98.23% of 348,618 values (VALIDATION entry 10), with every checked difference traced to the other source.
- Forecast pump prices 1 to 7 days ahead in a 52 week rolling origin backtest with no look ahead, and reported honestly that a gradient boosting model (1.75 cents per litre MAE) does not beat the naive forecast (1.85, interval of the difference includes zero), then served it through FastAPI on Azure with a daily feedback loop that scores every served forecast and a weekly retraining rule that promotes a model only when it wins on weeks it never saw.
