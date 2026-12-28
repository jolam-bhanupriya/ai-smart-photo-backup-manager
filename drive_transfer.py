import argparse
import csv
import tempfile
from datetime import datetime
from pathlib import Path

from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

from storage_monitor import get_drive_service


PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"


def ask_yes_no(prompt: str) -> bool:
    return input(f"{prompt} [yes/no]: ").strip().lower() in {"yes", "y"}


def latest_move_plan() -> Path:
    plans = sorted(DATA_DIR.glob("move_plan_*.csv"))

    if not plans:
        raise FileNotFoundError("No move_plan_*.csv found in data/")

    return plans[-1]


def read_plan(plan_path: Path):
    with plan_path.open("r", newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def get_file_meta(service, file_id: str):
    return service.files().get(
        fileId=file_id,
        fields="id,name,size,md5Checksum,mimeType",
        supportsAllDrives=True,
    ).execute()


def download_file(service, file_id: str, destination: Path):
    request = service.files().get_media(
        fileId=file_id,
        supportsAllDrives=True,
    )

    with destination.open("wb") as stream:
        downloader = MediaIoBaseDownload(stream, request)
        done = False

        while not done:
            _, done = downloader.next_chunk()


def upload_file(
    service,
    source_path: Path,
    name: str,
    mime_type: str,
):
    media = MediaFileUpload(
        str(source_path),
        mimetype=mime_type,
        resumable=True,
    )

    created = service.files().create(
        body={"name": name},
        media_body=media,
        fields="id,name,size,md5Checksum,mimeType",
        supportsAllDrives=True,
    ).execute()

    return created


def trash_source(service, file_id: str):
    service.files().update(
        fileId=file_id,
        body={"trashed": True},
        supportsAllDrives=True,
    ).execute()


def run_transfer(
    plan_path: Path,
    apply: bool,
    trash_after_copy: bool,
):
    rows = read_plan(plan_path)

    if not rows:
        print("Plan CSV has no rows. Nothing to do.")
        return

    source_account = rows[0]["source_account"]
    target_account = rows[0]["target_account"]

    print(f"\nPlan file: {plan_path}")
    print(f"Source account: {source_account}")
    print(f"Target account: {target_account}")
    print(f"Files in plan: {len(rows)}")

    if not apply:
        print("\nDry run only. Use --apply to execute transfers.")
        return

    if not ask_yes_no("Proceed with transfer?"):
        print("Transfer cancelled.")
        return

    source_service = get_drive_service(source_account)
    target_service = get_drive_service(target_account)

    report_rows = []
    copied = 0
    failed = 0
    trashed = 0

    with tempfile.TemporaryDirectory() as temporary_directory:
        temporary_directory = Path(temporary_directory)

        for index, row in enumerate(rows, start=1):
            file_id = row["drive_file_id"]
            filename = row["filename"]
            mime_type = row.get(
                "mime_type",
                "application/octet-stream",
            )

            print(f"\n[{index}/{len(rows)}] {filename}")

            try:
                source_meta = get_file_meta(
                    source_service,
                    file_id,
                )

                temporary_path = temporary_directory / filename

                download_file(
                    source_service,
                    file_id,
                    temporary_path,
                )

                uploaded = upload_file(
                    target_service,
                    temporary_path,
                    filename,
                    mime_type,
                )

                target_meta = get_file_meta(
                    target_service,
                    uploaded["id"],
                )

                source_size = str(source_meta.get("size", ""))
                target_size = str(target_meta.get("size", ""))

                source_md5 = source_meta.get("md5Checksum")
                target_md5 = target_meta.get("md5Checksum")

                size_ok = source_size == target_size
                md5_ok = (
                    source_md5 == target_md5
                    if source_md5 and target_md5
                    else True
                )

                if not (size_ok and md5_ok):
                    raise RuntimeError(
                        "Verification failed: size or checksum mismatch."
                    )

                copied += 1
                source_trashed = "no"

                if trash_after_copy:
                    if ask_yes_no(
                        f"Trash source file '{filename}' after verified copy?"
                    ):
                        trash_source(source_service, file_id)
                        trashed += 1
                        source_trashed = "yes"

                report_rows.append({
                    "filename": filename,
                    "source_file_id": file_id,
                    "target_file_id": uploaded["id"],
                    "status": "copied",
                    "source_trashed": source_trashed,
                })

                print("Copied and verified.")

            except Exception as error:
                failed += 1

                report_rows.append({
                    "filename": filename,
                    "source_file_id": file_id,
                    "target_file_id": "",
                    "status": f"failed: {error}",
                    "source_trashed": "no",
                })

                print(f"Failed: {error}")

    report_path = DATA_DIR / (
        f"transfer_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )

    with report_path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "filename",
                "source_file_id",
                "target_file_id",
                "status",
                "source_trashed",
            ],
        )
        writer.writeheader()
        writer.writerows(report_rows)

    print("\n===== TRANSFER SUMMARY =====")
    print(f"Copied: {copied}")
    print(f"Failed: {failed}")
    print(f"Source trashed: {trashed}")
    print(f"Report: {report_path}")


def cleanup_verified_sources(
    plan_path: Path,
    report_path: Path,
    auto_confirm: bool = False,
):
    plan_rows = read_plan(plan_path)

    if not plan_rows:
        raise ValueError("The move plan is empty.")

    source_account = plan_rows[0]["source_account"]
    target_account = plan_rows[0]["target_account"]

    plan_source_ids = {
        row["drive_file_id"]
        for row in plan_rows
    }

    with report_path.open(
        "r",
        newline="",
        encoding="utf-8",
    ) as stream:
        report_rows = list(csv.DictReader(stream))

    successful_rows = [
        row
        for row in report_rows
        if row.get("status") == "copied"
        and row.get("source_file_id") in plan_source_ids
        and row.get("target_file_id")
    ]

    if not successful_rows:
        raise ValueError(
            "No successfully copied files were found in the report."
        )

    source_service = get_drive_service(source_account)
    target_service = get_drive_service(target_account)

    verified_rows = []
    cleanup_rows = []

    for row in successful_rows:
        source_id = row["source_file_id"]
        target_id = row["target_file_id"]
        filename = row["filename"]

        try:
            source_meta = get_file_meta(
                source_service,
                source_id,
            )

            target_meta = get_file_meta(
                target_service,
                target_id,
            )

            source_size = source_meta.get("size")
            target_size = target_meta.get("size")

            source_md5 = source_meta.get("md5Checksum")
            target_md5 = target_meta.get("md5Checksum")

            size_ok = source_size == target_size
            md5_ok = (
                source_md5 == target_md5
                if source_md5 and target_md5
                else True
            )

            if not (size_ok and md5_ok):
                print(f"Skipped {filename}: verification failed.")

                cleanup_rows.append({
                    "filename": filename,
                    "source_file_id": source_id,
                    "status": "skipped_verification_failed",
                })
                continue

            verified_rows.append({
                "filename": filename,
                "source_file_id": source_id,
            })

            print(f"Verified: {filename}")

        except Exception as error:
            print(f"Skipped {filename}: {error}")

            cleanup_rows.append({
                "filename": filename,
                "source_file_id": source_id,
                "status": f"cleanup_failed: {error}",
            })

    if not verified_rows:
        print("No verified files are available for cleanup.")

    else:
        print(
            f"\nVerified {len(verified_rows)} file(s) in the target account."
        )

        if auto_confirm:
            confirmation = "TRASH"
            print("Automatic cleanup enabled.")
        else:
            print("\nFiles eligible for cleanup:")
            for row in verified_rows:
                print(f"- {row['filename']}")

            confirmation = input(
                f"\nTrash all {len(verified_rows)} verified source files? "
                "Type TRASH to continue: "
            ).strip()

        if confirmation == "TRASH":
            for row in verified_rows:
                try:
                    trash_source(
                        source_service,
                        row["source_file_id"],
                    )

                    print(f"Trashed source: {row['filename']}")

                    cleanup_rows.append({
                        "filename": row["filename"],
                        "source_file_id": row["source_file_id"],
                        "status": "source_trashed",
                    })

                except Exception as error:
                    print(
                        f"Could not trash {row['filename']}: {error}"
                    )

                    cleanup_rows.append({
                        "filename": row["filename"],
                        "source_file_id": row["source_file_id"],
                        "status": f"trash_failed: {error}",
                    })

        else:
            print("Cleanup cancelled. Source files were kept.")

            for row in verified_rows:
                cleanup_rows.append({
                    "filename": row["filename"],
                    "source_file_id": row["source_file_id"],
                    "status": "source_kept",
                })

    cleanup_path = DATA_DIR / (
        f"cleanup_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )

    with cleanup_path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "filename",
                "source_file_id",
                "status",
            ],
        )
        writer.writeheader()
        writer.writerows(cleanup_rows)

    print(f"\nCleanup report: {cleanup_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Execute Drive move plan."
    )

    parser.add_argument(
        "--plan",
        type=str,
        default="",
        help="Path to move_plan CSV. Defaults to latest in data/.",
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually perform transfer. Without this, dry-run.",
    )

    parser.add_argument(
        "--trash-source",
        action="store_true",
        help="Ask to trash source after each verified copy.",
    )

    parser.add_argument(
        "--cleanup-source",
        action="store_true",
        help=(
            "Verify target copies, then optionally trash source files "
            "without uploading again."
        ),
    )

    parser.add_argument(
        "--report",
        type=str,
        default="",
        help="Transfer report used for safe source cleanup.",
    )

    parser.add_argument(
        "--auto-trash-verified",
        action="store_true",
        help=(
            "Automatically trash source files after target copies "
            "are verified."
        ),
    )

    args = parser.parse_args()

    if args.auto_trash_verified and not args.cleanup_source:
        parser.error(
            "--auto-trash-verified requires --cleanup-source"
        )

    if args.cleanup_source:
        if not args.plan or not args.report:
            parser.error(
                "--cleanup-source requires both --plan and --report"
            )

        cleanup_verified_sources(
            plan_path=Path(args.plan),
            report_path=Path(args.report),
            auto_confirm=args.auto_trash_verified,
        )
        return

    plan_path = (
        Path(args.plan)
        if args.plan
        else latest_move_plan()
    )

    run_transfer(
        plan_path=plan_path,
        apply=args.apply,
        trash_after_copy=args.trash_source,
    )


if __name__ == "__main__":
    main()