"""One global model for every prefecture, fuel and horizon.

It predicts the change from the last known price, so a prediction of zero is the naive forecast.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from fuelmon.features import CATEGORICAL, FEATURES

PARAMS = {"loss": "absolute_error", "learning_rate": 0.05, "max_iter": 300, "max_leaf_nodes": 31,
          "min_samples_leaf": 50, "l2_regularization": 1.0, "random_state": 0}


def new_model() -> HistGradientBoostingRegressor:
    return HistGradientBoostingRegressor(categorical_features=[FEATURES.index(c) for c in CATEGORICAL], **PARAMS)


def fit(rows: pd.DataFrame) -> HistGradientBoostingRegressor:
    """rows: features plus 'actual'. The target is actual minus last."""
    m = new_model()
    m.fit(rows[FEATURES].to_numpy(dtype=float), (rows["actual"] - rows["last"]).to_numpy())
    return m


def predict(m: HistGradientBoostingRegressor, rows: pd.DataFrame) -> np.ndarray:
    return rows["last"].to_numpy() + m.predict(rows[FEATURES].to_numpy(dtype=float))
