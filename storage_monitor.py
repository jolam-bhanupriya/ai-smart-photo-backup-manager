import csv
from datetime import datetime
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/drive"]
PROJECT_DIR = Path(__file__).resolve().parent
if PROJECT_DIR.name == "codes":
    PROJECT_DIR = PROJECT_DIR.parent
CREDENTIALS_FILE = PROJECT_DIR / "credentials.json"
TOKEN_DIR = PROJECT_DIR / "storage_monitor" / "tokens"
HISTORY_CSV = PROJECT_DIR / "data" / "storage_history.csv"
ACCOUNTS = ["aiusecasemail@gmail.com", "aiusecasemail2@gmail.com"]
GB = 1024 ** 3
HISTORY_FIELDS = [
    "timestamp", "account", "email", "limit_gb", "usage_gb",
    "drive_gb", "other_gb", "free_gb", "usage_pct",
]


def get_drive_service(label):
    token_path = TOKEN_DIR / f"{label}.json"
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            # Opens the browser; sign in with the Gmail account for this label.
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN_DIR.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json())
    return build("drive", "v3", credentials=creds)


def get_storage_quota(label):
    response = get_drive_service(label).about().get(
        fields="user(emailAddress),storageQuota(limit,usage,usageInDrive)"
    ).execute()
    quota = response["storageQuota"]
    return {
        "label": label,
        "email": response["user"]["emailAddress"],
        "limit_bytes": int(quota["limit"]) if quota.get("limit") else None,  # missing for unlimited plans
        "usage_bytes": int(quota["usage"]),
        "drive_bytes": int(quota.get("usageInDrive", 0)),
    }


def to_gb(value):
    return round(value / GB, 3) if value is not None else ""


def save_snapshot(results):
    HISTORY_CSV.parent.mkdir(parents=True, exist_ok=True)
    is_new = not HISTORY_CSV.exists()
    timestamp = datetime.now().isoformat(timespec="seconds")
    with HISTORY_CSV.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=HISTORY_FIELDS)
        if is_new:
            writer.writeheader()
        for result in results:
            limit = result["limit_bytes"]
            usage = result["usage_bytes"]
            writer.writerow({
                "timestamp": timestamp,
                "account": result["label"],
                "email": result["email"],
                "limit_gb": to_gb(limit),
                "usage_gb": to_gb(usage),
                "drive_gb": to_gb(result["drive_bytes"]),
                "other_gb": to_gb(usage - result["drive_bytes"]),
                "free_gb": to_gb(limit - usage) if limit else "",
                "usage_pct": round(usage / limit * 100, 2) if limit else "",
            })


def check_all_accounts():
    results = []
    for label in ACCOUNTS:
        try:
            results.append(get_storage_quota(label))
        except Exception as error:
            print(f"Could not check {label}: {error}")
    if results:
        save_snapshot(results)
    return results


if __name__ == "__main__":
    for result in check_all_accounts():
        limit = result["limit_bytes"]
        usage = result["usage_bytes"]
        print(f"\n{result['email']}")
        if limit:
            print(f"  Total used : {usage / GB:.2f} of {limit / GB:.2f} GB ({usage / limit * 100:.1f}%)")
            print(f"  Free       : {(limit - usage) / GB:.2f} GB")
        else:
            print(f"  Total used : {usage / GB:.2f} GB (no fixed limit reported)")
        print(f"  Drive      : {result['drive_bytes'] / GB:.2f} GB")
        print(f"  Gmail+Photos+other: {(usage - result['drive_bytes']) / GB:.2f} GB")
