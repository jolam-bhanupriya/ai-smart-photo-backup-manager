from datetime import datetime
from pathlib import Path

import pandas as pd


PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"

RANKED_PATHS = [
    DATA_DIR / "ranked_drive_photos.csv",
    PROJECT_DIR / "ranked_drive_photos.csv",
]

STORAGE_HISTORY_CSV = DATA_DIR / "storage_history.csv"


def _latest_storage_row(df: pd.DataFrame, account: str) -> pd.Series:
    rows = df[df["account"] == account].copy()

    if rows.empty:
        raise ValueError(f"No storage history found for {account}")

    rows["timestamp"] = pd.to_datetime(rows["timestamp"], errors="coerce")
    return rows.sort_values("timestamp").iloc[-1]


def _pick_ranked_csv() -> Path:
    for path in RANKED_PATHS:
        if path.is_file():
            return path

    raise FileNotFoundError(
        "ranked_drive_photos.csv was not found in data/ or the project root."
    )


def _photo_date_column(df: pd.DataFrame) -> str:
    for column in ("capture_time", "photo_taken_time", "created_time"):
        if column in df.columns:
            return column

    raise ValueError(
        "Ranked CSV must contain capture_time, photo_taken_time, or created_time."
    )


def _ask_days_back() -> int:
    while True:
        answer = input(
            "\nHow many days back should files be moved? "
            "For example, enter 7, 10, or 30: "
        ).strip()

        try:
            days = int(answer)
        except ValueError:
            print("Please enter a whole number.")
            continue

        if days <= 0:
            print("Days must be greater than zero.")
            continue

        return days


def build_move_plan(
    source_account: str,
    target_account: str,
    target_reserve_gb: float = 1.0,
):
    ranked_df = pd.read_csv(_pick_ranked_csv())
    history_df = pd.read_csv(STORAGE_HISTORY_CSV)

    source = _latest_storage_row(history_df, source_account)
    target = _latest_storage_row(history_df, target_account)

    target_limit_gb = float(target["limit_gb"])
    target_usage_gb = float(target["usage_gb"])
    target_free_gb = max(target_limit_gb - target_usage_gb, 0.0)
    move_budget_gb = max(target_free_gb - target_reserve_gb, 0.0)
    move_budget_bytes = int(move_budget_gb * 1024**3)

    date_column = _photo_date_column(ranked_df)

    ranked_df["photo_date"] = pd.to_datetime(
        ranked_df[date_column],
        errors="coerce",
        utc=True,
    )

    ranked_df["size_bytes"] = pd.to_numeric(
        ranked_df["size_bytes"],
        errors="coerce",
    ).fillna(0).astype("int64")

    ranked_df = ranked_df.dropna(subset=["photo_date"]).copy()

    if ranked_df.empty:
        print("No files with valid dates were found.")
        return pd.DataFrame()

    days_back = _ask_days_back()

    end_date = pd.Timestamp.now(tz="UTC")
    start_date = end_date - pd.Timedelta(days=days_back)

    selected_df = ranked_df[
        (ranked_df["photo_date"] >= start_date)
        & (ranked_df["photo_date"] <= end_date)
    ].copy()

    if selected_df.empty:
        print(f"No files were found in the last {days_back} days.")
        return pd.DataFrame()

    selected_size = int(selected_df["size_bytes"].sum())

    if selected_size > move_budget_bytes:
        print(
            f"\nThe files from the last {days_back} days require "
            f"{selected_size / 1024**3:.3f} GB."
        )
        print(
            f"Only {move_budget_gb:.3f} GB is available after keeping "
            f"{target_reserve_gb:.3f} GB reserved."
        )
        print("No partial date range was selected.")
        return pd.DataFrame()

    selected_df = selected_df.sort_values(
        ["photo_date", "filename"],
    ).copy()

    selected_df["month"] = (
        selected_df["photo_date"]
        .dt.tz_convert(None)
        .dt.strftime("%Y-%m")
    )

    mime_types = (
        selected_df["mime_type"]
        if "mime_type" in selected_df.columns
        else pd.Series("", index=selected_df.index)
    )

    web_links = (
        selected_df["web_view_link"]
        if "web_view_link" in selected_df.columns
        else pd.Series("", index=selected_df.index)
    )

    output_df = pd.DataFrame({
        "source_account": source_account,
        "target_account": target_account,
        "drive_file_id": selected_df["drive_file_id"],
        "filename": selected_df["filename"],
        "size_bytes": selected_df["size_bytes"],
        "size_mb": (selected_df["size_bytes"] / 1024**2).round(3),
        "photo_date": selected_df["photo_date"].dt.strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "month": selected_df["month"],
        "mime_type": mime_types,
        "web_view_link": web_links,
        "reason": f"files_from_last_{days_back}_days",
    })

    output_name = (
        f"move_plan_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
    output_path = DATA_DIR / output_name

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    output_df.to_csv(output_path, index=False)

    first_date = output_df["photo_date"].iloc[0]
    last_date = output_df["photo_date"].iloc[-1]

    print("\n===== DATE-BASED MOVE PLAN =====")
    print(f"Source account: {source_account}")
    print(f"Target account: {target_account}")
    print(f"Source usage: {float(source['usage_gb']):.3f} GB")
    print(f"Target free space: {target_free_gb:.3f} GB")
    print(f"Target reserve: {target_reserve_gb:.3f} GB")
    print(f"Requested range: last {days_back} days")
    print(f"Selected date range: {first_date} through {last_date}")
    print(f"Selected files: {len(output_df)}")
    print(f"Selected size: {selected_size / 1024**3:.3f} GB")
    print(f"Plan saved to: {output_path}")

    print("\nFiles selected:")
    for _, row in output_df.iterrows():
        print(f"{row['photo_date']} | {row['filename']}")

    return output_df


if __name__ == "__main__":
    build_move_plan(
        source_account="aiusecasemail@gmail.com",
        target_account="aiusecasemail2@gmail.com",
        target_reserve_gb=1.0,
    )