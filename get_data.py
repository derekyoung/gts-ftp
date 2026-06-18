import requests
import re
import os
import argparse
from collections import Counter
from datetime import date, datetime

# Base URL for the NOAA file list and data files
base_url = "https://tgftp.nws.noaa.gov/SL.us008001/DF.an/DC.sfmar/DS.tideg/"
file_list_url = base_url + "ls-lt"

snapshots_dir = "snapshots"
transmissions_dir = "transmissions"
os.makedirs(snapshots_dir, exist_ok=True)
os.makedirs(transmissions_dir, exist_ok=True)

LAST_FILE_PATH = "last_fetch_file.txt"
WHITELIST_PATH = "whitelist.txt"

FILENAME_PATTERN = re.compile(r"^sn\.\d+\.txt$")
LISTING_MONTH_PATTERN = re.compile(r"^[A-Za-z]{3}$")
HEADER_TIMESTAMP_PATTERN = re.compile(r"\b(\d{6})\b")
PID_HEX_PATTERN = re.compile(r"[0-9A-Fa-f]{8}")
PID_NUMERIC_LINE_PATTERN = re.compile(r"^\d{9,}$")
TRANSMISSION_PATTERN = re.compile(
    r"####(\d{9})####(.*?)(?=####\d{9}####|$)", re.DOTALL
)


def parse_listing_date(month_abbr, day, reference=None):
    """Infer a full date from the FTP listing's month/day fields."""
    reference = reference or datetime.now()
    month = datetime.strptime(month_abbr, "%b").month
    year = reference.year
    listing_date = date(year, month, day)
    if listing_date > reference.date() and (listing_date - reference.date()).days > 180:
        year -= 1
        listing_date = date(year, month, day)
    return listing_date


def get_file_list():
    """Return tideg snapshot entries from the server listing, newest first."""
    response = requests.get(file_list_url)
    if response.status_code != 200:
        print("Failed to retrieve the file list.")
        return []

    entries = []
    for line in response.text.splitlines():
        parts = line.split()
        if len(parts) < 9:
            continue
        name = parts[-1]
        month_abbr = parts[-4]
        if not FILENAME_PATTERN.match(name) or not LISTING_MONTH_PATTERN.match(month_abbr):
            continue
        entries.append(
            {
                "name": name,
                "listing_date": parse_listing_date(month_abbr, int(parts[-3])),
            }
        )
    return entries


def get_last_file():
    if os.path.exists(LAST_FILE_PATH):
        with open(LAST_FILE_PATH, "r") as f:
            value = f.read().strip()
            return value or None
    return None


def update_last_file(filename):
    with open(LAST_FILE_PATH, "w") as f:
        f.write(filename)


def files_since(last_file, file_list):
    """Return snapshot entries newer than last_file, oldest first."""
    if not file_list:
        return []

    if last_file is None:
        return [file_list[0]]

    new_files = []
    found_anchor = False
    for entry in file_list:
        if entry["name"] == last_file:
            found_anchor = True
            break
        new_files.append(entry)

    if not found_anchor:
        print(
            f"Warning: last file {last_file} not in listing; "
            f"downloading all {len(new_files)} available files"
        )

    return list(reversed(new_files))


def resolve_day_in_month(day, reference):
    """Resolve a GTS DD value into a calendar date near the reference date."""
    candidates = []
    for month_delta in (0, -1, 1):
        month = reference.month + month_delta
        year = reference.year
        while month < 1:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            continue

    if not candidates:
        return reference

    return min(candidates, key=lambda candidate: abs((candidate - reference).days))


def dominant_day_from_content(data_text):
    days = []
    for _, message_content in TRANSMISSION_PATTERN.findall(data_text):
        lines = non_empty_lines(message_content.strip())
        if not lines:
            continue
        match = HEADER_TIMESTAMP_PATTERN.search(lines[0])
        if match:
            days.append(int(match.group(1)[:2]))
    if not days:
        return None
    return Counter(days).most_common(1)[0][0]


def snapshot_date_from_content(data_text, reference_date):
    """Determine the calendar date a snapshot's data corresponds to."""
    day = dominant_day_from_content(data_text)
    if day is None:
        return reference_date
    return resolve_day_in_month(day, reference_date)


def snapshot_file_path(snapshot_date, filename):
    year = snapshot_date.year
    jday = snapshot_date.strftime("%j")
    return os.path.join(snapshots_dir, str(year), jday, filename)


def reference_date_from_path(file_path):
    """Read year/julianday from a snapshot path, or fall back to file mtime."""
    parts = os.path.normpath(file_path).split(os.sep)
    for index, part in enumerate(parts):
        if part == snapshots_dir and index + 2 < len(parts):
            year, jday = parts[index + 1], parts[index + 2]
            if year.isdigit() and jday.isdigit():
                return datetime.strptime(f"{year}-{jday}", "%Y-%j").date()
    return datetime.fromtimestamp(os.path.getmtime(file_path)).date()


def transmission_date_from_timestamp(timestamp, reference_date):
    """Resolve a GTS DDHHMM timestamp into a calendar date."""
    if timestamp == "unknown" or len(timestamp) < 2:
        return reference_date
    return resolve_day_in_month(int(timestamp[:2]), reference_date)


def transmission_file_path(transmission_date, filename):
    year = transmission_date.year
    jday = transmission_date.strftime("%j")
    return os.path.join(transmissions_dir, str(year), jday, filename)


def load_whitelist(path=WHITELIST_PATH):
    """Load WMO types and PIDs from the whitelist file."""
    if not os.path.exists(path):
        print(f"Warning: whitelist file {path} not found; nothing will be saved")
        return set()

    terms = set()
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            terms.add(line.upper())
    return terms


def download_file(filename, listing_date):
    file_url = base_url + filename
    response = requests.get(file_url)
    if response.status_code != 200:
        print(f"Failed to download {filename}")
        return None

    data_text = response.content.decode("utf-8", errors="ignore")
    snapshot_date = snapshot_date_from_content(data_text, listing_date)
    file_path = snapshot_file_path(snapshot_date, filename)
    os.makedirs(os.path.dirname(file_path), exist_ok=True)

    with open(file_path, "wb") as f:
        f.write(response.content)
    print(
        f"Downloaded {filename} -> "
        f"{snapshot_date.year}/{snapshot_date.strftime('%j')}/"
    )
    return file_path


def non_empty_lines(message_content):
    return [line.strip() for line in message_content.splitlines() if line.strip()]


def extract_wmo_type(message_content):
    lines = non_empty_lines(message_content)
    return lines[0].split()[0].upper() if lines else None


def extract_timestamp(message_content):
    """Extract DDHHMM timestamp from the first line of a GTS message header."""
    lines = non_empty_lines(message_content)
    if not lines:
        return "unknown"
    match = HEADER_TIMESTAMP_PATTERN.search(lines[0])
    return match.group(1) if match else "unknown"


def extract_pid(message_content):
    """Extract the PID from the first data line (8-char hex or longer numeric)."""
    lines = non_empty_lines(message_content)
    if len(lines) < 2:
        return None

    data_line = lines[1]
    if PID_NUMERIC_LINE_PATTERN.match(data_line):
        return data_line

    match = PID_HEX_PATTERN.search(data_line)
    return match.group(0).upper() if match else None


def matches_whitelist(wmo_type, pid, whitelist):
    if not whitelist:
        return False
    if wmo_type and wmo_type in whitelist:
        return True
    if pid and pid in whitelist:
        return True
    return False


def output_filename(pid, timestamp, occurrence):
    if occurrence > 1:
        return f"{pid}_{timestamp}_{occurrence}.txt"
    return f"{pid}_{timestamp}.txt"


def process_file(file_path, whitelist):
    with open(file_path, "rb") as f:
        data = f.read()

    data_text = data.decode("utf-8", errors="ignore")
    matches = TRANSMISSION_PATTERN.findall(data_text)
    reference_date = reference_date_from_path(file_path)

    seen_keys = {}
    saved = 0
    skipped = 0

    for _, message_content in matches:
        message_content = message_content.strip()
        wmo_type = extract_wmo_type(message_content)
        pid = extract_pid(message_content)

        if not matches_whitelist(wmo_type, pid, whitelist):
            skipped += 1
            continue

        if not pid:
            print(f"Skipping {wmo_type}: no PID found")
            skipped += 1
            continue

        timestamp = extract_timestamp(message_content)
        transmission_date = transmission_date_from_timestamp(timestamp, reference_date)
        key = (pid, timestamp, transmission_date)
        seen_keys[key] = seen_keys.get(key, 0) + 1
        filename = output_filename(pid, timestamp, seen_keys[key])
        output_file = transmission_file_path(transmission_date, filename)
        os.makedirs(os.path.dirname(output_file), exist_ok=True)

        with open(output_file, "w") as f:
            f.write(message_content)
        print(
            f"Saved transmission {transmission_date.year}/"
            f"{transmission_date.strftime('%j')}/{filename}"
        )
        saved += 1

    print(f"Processed {os.path.basename(file_path)}: saved {saved}, skipped {skipped}")


def parse_reprocess_target(value):
    """Parse a YEAR/JDAY string for --reprocess."""
    match = re.fullmatch(r"(\d{4})/(\d{1,3})", value)
    if not match:
        raise argparse.ArgumentTypeError(
            "expected format YEAR/JDAY, for example 2026/167"
        )

    year = int(match.group(1))
    jday = int(match.group(2))
    if not 1 <= jday <= 366:
        raise argparse.ArgumentTypeError("julian day must be between 1 and 366")

    return year, f"{jday:03d}"


def reprocess(year, jday, whitelist):
    """Re-extract transmissions from local snapshots for a given year/julianday."""
    snap_dir = os.path.join(snapshots_dir, str(year), jday)
    if not os.path.isdir(snap_dir):
        print(f"No snapshots found at {snap_dir}")
        return

    snapshots = sorted(
        filename
        for filename in os.listdir(snap_dir)
        if FILENAME_PATTERN.match(filename)
    )
    if not snapshots:
        print(f"No snapshot files in {snap_dir}")
        return

    print(f"Reprocessing {len(snapshots)} snapshot(s) from {year}/{jday}...")
    for filename in snapshots:
        process_file(os.path.join(snap_dir, filename), whitelist)


def main():
    parser = argparse.ArgumentParser(
        description="Download and unpack NOAA GTS tide-gauge data"
    )
    parser.add_argument(
        "--reprocess",
        metavar="YEAR/JDAY",
        type=parse_reprocess_target,
        help="re-extract transmissions from local snapshots, e.g. 2026/167",
    )
    args = parser.parse_args()

    whitelist = load_whitelist()
    if whitelist:
        print(f"Whitelist: {', '.join(sorted(whitelist))}")

    if args.reprocess:
        year, jday = args.reprocess
        reprocess(year, jday, whitelist)
        return

    file_list = get_file_list()
    last_file = get_last_file()
    to_fetch = files_since(last_file, file_list)

    if not to_fetch:
        print("No new files")
        return

    print(f"Fetching {len(to_fetch)} file(s) since {last_file or 'initial run'}...")

    for entry in to_fetch:
        filename = entry["name"]
        file_path = download_file(filename, entry["listing_date"])
        if file_path:
            process_file(file_path, whitelist)
            update_last_file(filename)


if __name__ == "__main__":
    main()
