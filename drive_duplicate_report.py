import argparse
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from storage_monitor import get_drive_service


PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"

# Drive query: normal files, images only, not trashed
IMAGE_QUERY = "trashed = false and mimeType contains 'image/'"


def list_drive_images(account_label):
    service = get_drive_service(account_label)

    files = []
    page_token = None

    while True:
        response = (
            service.files()
            .list(
                q=IMAGE_QUERY,
                spaces="drive",
                fields=(
                    "nextPageToken,"
                    "files(id,name,mimeType,size,md5Checksum,createdTime,parents,webViewLink)"
                ),
                pageSize=1000,
                pageToken=page_token,
                includeItemsFromAllDrives=True,
                supportsAllDrives=True,
            )
            .execute()
        )

        files.extend(response.get("files", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return files


def group_exact_duplicates(files):
    groups = defaultdict(list)

    for file_item in files:
        checksum = file_item.get("md5Checksum")
        size = file_item.get("size")

        # Skip files without checksum/size (rare for images, but possible)
        if not checksum or size is None:
            continue

        key = (checksum, int(size))
        groups[key].append(file_item)

    # Keep only groups with >1 file
    duplicate_groups = {k: v for k, v in groups.items() if len(v) > 1}
    return duplicate_groups


def write_report(account_label, duplicate_groups):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now().strftime("%Y-%m-%d")
    safe_label = account_label.replace("@", "_at_").replace(".", "_")
    report_path = DATA_DIR / f"duplicates_{safe_label}_{date_str}.csv"

    fieldnames = [
        "group_id",
        "drive_file_id",
        "name",
        "size_bytes",
        "md5_checksum",
        "created_time",
        "mime_type",
        "web_view_link",
        "keep",
    ]

    with report_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()

        group_id = 1
        for (checksum, size), items in sorted(duplicate_groups.items()):
            # Oldest createdTime as "keep=yes", rest "keep=no"
            sorted_items = sorted(items, key=lambda x: x.get("createdTime", ""))
            keep_id = sorted_items[0]["id"]

            for item in sorted_items:
                writer.writerow(
                    {
                        "group_id": group_id,
                        "drive_file_id": item.get("id", ""),
                        "name": item.get("name", ""),
                        "size_bytes": size,
                        "md5_checksum": checksum,
                        "created_time": item.get("createdTime", ""),
                        "mime_type": item.get("mimeType", ""),
                        "web_view_link": item.get("webViewLink", ""),
                        "keep": "yes" if item.get("id") == keep_id else "no",
                    }
                )
            group_id += 1

    return report_path


def print_summary(account_label, files, duplicate_groups):
    duplicate_file_count = sum(len(items) for items in duplicate_groups.values())
    duplicate_groups_count = len(duplicate_groups)
    duplicate_extra_copies = sum(len(items) - 1 for items in duplicate_groups.values())
    duplicate_wasted_bytes = sum((len(items) - 1) * size for (checksum, size), items in duplicate_groups.items())

    print(f"\nAccount: {account_label}")
    print(f"Total image files scanned: {len(files)}")
    print(f"Duplicate groups found: {duplicate_groups_count}")
    print(f"Duplicate files (including originals): {duplicate_file_count}")
    print(f"Extra copies: {duplicate_extra_copies}")
    print(f"Potential reclaimable size: {duplicate_wasted_bytes / (1024 ** 3):.3f} GB")

def ask_yes_no(prompt):
    answer = input(f"{prompt} [yes/no]: ").strip().lower()
    return answer in {"yes", "y"}


def trash_file(service, file_id):
    service.files().update(
        fileId=file_id,
        body={"trashed": True},
        supportsAllDrives=True,
    ).execute()


def review_and_delete_duplicates(account_label, duplicate_groups):
    service = get_drive_service(account_label)
    deleted = 0

    for (_, size), items in sorted(duplicate_groups.items()):
        sorted_items = sorted(items, key=lambda x: x.get("createdTime", ""))
        keep_item = sorted_items[0]
        remove_items = sorted_items[1:]

        print("\n--- Duplicate group ---")
        print(f"Name: {keep_item.get('name')}")
        print(f"Count: {len(sorted_items)} | Size each: {size} bytes")
        print(f"Keeping: {keep_item.get('id')} ({keep_item.get('createdTime')})")

        for item in remove_items:
            print(
                f"  Delete candidate: {item.get('id')} | "
                f"{item.get('createdTime')} | {item.get('webViewLink')}"
            )

        if ask_yes_no("Delete duplicate copies in this group?"):
            for item in remove_items:
                trash_file(service, item["id"])
                deleted += 1
            print(f"Deleted {len(remove_items)} duplicate(s) from this group.")
        else:
            print("Skipped this group.")

    print(f"\nTotal duplicates deleted: {deleted}")

def main():
    parser = argparse.ArgumentParser(description="Generate exact-duplicate report from Google Drive images.")
    parser.add_argument(
        "--account",
        required=True,
        help="Account label/token name used in storage_monitor (example: aiusecasemail@gmail.com)",
    )
    args = parser.parse_args()

    files = list_drive_images(args.account)
    duplicate_groups = group_exact_duplicates(files)
    report_path = write_report(args.account, duplicate_groups)
    print_summary(args.account, files, duplicate_groups)

    print(f"\nDuplicate report saved to: {report_path}")

    if duplicate_groups and ask_yes_no("Proceed to interactive duplicate cleanup now?"):
        review_and_delete_duplicates(args.account, duplicate_groups)
    else:
        print("Cleanup skipped. No files were deleted or moved.")


if __name__ == "__main__":
    main()