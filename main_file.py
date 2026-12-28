"""Run the complete Google Drive analysis, planning, transfer, and cleanup workflow."""

import sys
from pathlib import Path

from drive_move_planner import build_move_plan
from drive_transfer import (
    cleanup_verified_sources,
    run_transfer,
)
from storage_monitor import ACCOUNTS, check_all_accounts
from storage_analyzer import predict_storage


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

SOURCE_ACCOUNT = "aiusecasemail@gmail.com"
TARGET_ACCOUNT = "aiusecasemail2@gmail.com"


def ask_yes_no(prompt: str) -> bool:
    answer = input(f"{prompt} [yes/no]: ").strip().lower()
    return answer in {"yes", "y"}


def latest_file(pattern: str) -> Path | None:
    files = list(DATA_DIR.glob(pattern))

    if not files:
        return None

    return max(files, key=lambda path: path.stat().st_mtime)


def run_workflow() -> int:
    print("=" * 60)
    print("GOOGLE DRIVE PHOTO MOVE WORKFLOW")
    print("=" * 60)

    print("\nSTEP 1: Storage check and prediction")

    try:
        results = check_all_accounts()

        for result in results:
            predict_storage(result["label"])

    except Exception as error:
        print(f"Storage check failed: {error}")
        return 1

    print("\nSTEP 2: Drive duplicate check")

    try:
        from drive_duplicate_report import (
            group_exact_duplicates,
            list_drive_images,
            print_summary,
            review_and_delete_duplicates,
            write_report,
        )

        for account in ACCOUNTS:
            print(f"\nChecking Drive duplicates for: {account}")

            files = list_drive_images(account)
            duplicate_groups = group_exact_duplicates(files)

            report_path = write_report(account, duplicate_groups)
            print_summary(account, files, duplicate_groups)
            print(f"Duplicate report saved to: {report_path}")

            if duplicate_groups:
                if ask_yes_no(
                    "Delete duplicate copies now? "
                    "This cannot be automatically undone."
                ):
                    review_and_delete_duplicates(
                        account,
                        duplicate_groups,
                    )
                else:
                    print("Duplicate cleanup skipped.")
            else:
                print("No duplicate cleanup required.")

    except Exception as error:
        print(f"Duplicate check failed: {error}")
        return 1

    print("\nSTEP 3: Create date-based move plan")
    print("The planner will ask how many days back to include.")

    try:
        plan_df = build_move_plan(
            source_account=SOURCE_ACCOUNT,
            target_account=TARGET_ACCOUNT,
            target_reserve_gb=1.0,
        )

    except Exception as error:
        print(f"Move-plan creation failed: {error}")
        return 1

    if plan_df is None or plan_df.empty:
        print("No files were selected. Transfer cancelled.")
        return 0

    plan_path = latest_file("move_plan_*.csv")

    if plan_path is None:
        print("Move plan file was not found.")
        return 1

    print(f"\nMove plan created: {plan_path}")
    print(f"Files selected: {len(plan_df)}")

    if not ask_yes_no(
        "Continue with transfer using this move plan?"
    ):
        print("Transfer cancelled by user.")
        return 0

    print("\nSTEP 4: Transfer and verify files")
    print("Source files will be kept during this step.")

    try:
        run_transfer(
            plan_path=plan_path,
            apply=True,
            trash_after_copy=False,
        )

    except Exception as error:
        print(f"Transfer failed: {error}")
        return 1

    transfer_report = latest_file("transfer_report_*.csv")

    if transfer_report is None:
        print("No transfer report was created.")
        return 1

    print(f"\nTransfer report: {transfer_report}")

    if not ask_yes_no(
        "Automatically trash source files after re-verifying "
        "the target copies?"
    ):
        print("Source files were kept.")
        return 0

    print("\nSTEP 6: Verify target copies and clean up sources")

    try:
        cleanup_verified_sources(
            plan_path=plan_path,
            report_path=transfer_report,
            auto_confirm=True,
        )

    except Exception as error:
        print(f"Source cleanup failed: {error}")
        return 1

    print("\nWorkflow completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(run_workflow())