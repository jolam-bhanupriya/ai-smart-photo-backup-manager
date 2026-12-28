from pathlib import Path

import pandas as pd
from sklearn.linear_model import LinearRegression

HISTORY_CSV = Path(__file__).resolve().parent.parent / "data" / "storage_history.csv"


def predict_storage(account):
    df = pd.read_csv(HISTORY_CSV, parse_dates=["timestamp"])
    df = df[df["account"] == account].sort_values("timestamp")
    if len(df) < 2:
        print(f"{account}: need at least 2 snapshots to predict (have {len(df)}).")
        return None

    days = (df["timestamp"] - df["timestamp"].iloc[0]).dt.total_seconds() / 86400
    model = LinearRegression().fit(pd.DataFrame({"day": days}), df["usage_gb"])
    slope = model.coef_[0]
    limit_gb = df["limit_gb"].iloc[-1]
    if slope <= 0:
        print(f"{account}: usage is not growing; no full-storage date predicted.")
        return None

    full_day = (limit_gb - model.intercept_) / slope
    days_left = max(full_day - days.iloc[-1], 0)
    print(f"{account}: {df['usage_gb'].iloc[-1]:.2f} of {limit_gb:.2f} GB, "
          f"full in about {days_left:.1f} days")
    return days_left