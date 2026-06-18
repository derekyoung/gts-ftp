# gts-ftp

Polls NOAA's public GTS tide-gauge feed, downloads snapshot files, and extracts whitelisted sensor transmissions.

## Data source

Files come from NOAA's FTP-over-HTTP server:

```
https://tgftp.nws.noaa.gov/SL.us008001/DF.an/DC.sfmar/DS.tideg/
```

Every ~5 minutes NOAA publishes a new snapshot file named `sn.NNNN.txt` (for example `sn.0110.txt`). Each snapshot contains many GTS transmissions concatenated together, delimited by `####<9-digit-id>####` markers.

## How it works

1. **List files** — fetches the directory listing (`ls-lt`), sorted newest first.
2. **Find new files** — reads `last_fetch_file.txt` and downloads every snapshot newer than that file.
3. **Download** — saves raw snapshots into `snapshots/{year}/{julianday}/`, where the Julian day is derived from the dominant date in the snapshot's message headers.
4. **Filter** — reads `whitelist.txt` and keeps transmissions whose WMO type or PID matches.
5. **Save** — writes matching transmissions to `transmissions/` as `{pid}_{DDHHMM}.txt`.
6. **Update marker** — after each file is successfully downloaded and processed, writes its filename to `last_fetch_file.txt`.

On the first run (no marker file), only the newest snapshot is downloaded. On later runs, the script catches up on however many files have appeared since the last run — so an hourly cron job will pull ~12 snapshots, not just the latest one.

## Message format

A typical transmission looks like:

```
SEPO40 KWAL 171010

354271CC 168101000 :PRS 1 #1 -1931 -1934 -1934 -1945 -1933 :RAD 1 #1 4609 4607 4605 4600 4598 :RA2 2 #5 4597 4597 :SW1 10 #60 60 :SW2 40 #60 60 :BAT 4 #5 12.5  34-0NN 215E
```

- **WMO type** — first token of the header (`SEPO40`, `SXXX20`, etc.)
- **Timestamp** — `DDHHMM` in the header (`171010` = day 17, 10:10 UTC)
- **PID** — sensor ID on the first data line: either an 8-character hex value (for example `354271CC`) or a longer numeric ID on its own line (for example `300434066941690`)

## Whitelist

Edit `whitelist.txt` to control which transmissions are saved. One entry per line; lines starting with `#` are comments.

Entries can be either a WMO type or a PID:

```
# WMO types and PIDs to keep (one per line)
SXXX20
# 354271CC
```

A transmission is saved if its WMO type or PID matches any whitelist entry.

## Output layout

```
gts-ftp/
├── get_data.py
├── whitelist.txt
├── last_fetch_file.txt
├── snapshots/
│   └── 2026/
│       ├── 168/
│       │   ├── sn.0614.txt
│       │   └── sn.0615.txt
│       └── 169/
│           └── sn.0116.txt
└── transmissions/
    └── 2026/
        ├── 168/
        │   └── 354271CC_171010.txt
        └── 169/
            └── 33A0BFB2_171009.txt
```

Filtered transmissions are saved to `transmissions/{year}/{julianday}/{pid}_{DDHHMM}.txt`. The Julian day comes from the `DD` portion of each message's header timestamp. If the same PID and timestamp appear more than once in a single snapshot on the same day, a numeric suffix is added (for example `354271CC_171010_2.txt`).

Snapshot directories use the same `{year}/{julianday}` layout. The date is determined from the most common `DD` value in message headers, using the NOAA listing date as context for month and year.

## Setup

Requires Python 3 and `requests`:

```bash
pip install requests
```

## Running manually

Fetch new snapshots from NOAA:

```bash
python3 get_data.py
```

Re-extract transmissions from snapshots already on disk (for example after updating `whitelist.txt`):

```bash
python3 get_data.py --reprocess 2026/167
```

The `YEAR/JDAY` value matches the snapshot directory under `snapshots/`. To find yesterday's Julian day:

```bash
python3 -c "from datetime import date, timedelta; d=date.today()-timedelta(days=1); print(f'{d.year}/{int(d.strftime(\"%j\"))}')"
```

Reprocessing overwrites existing transmission files for that day. It does not contact NOAA or change `last_fetch_file.txt`.

When there is nothing new to fetch, a normal run prints `No new files` and exits.

## Crontab

Use absolute paths in cron entries. Replace `/path/to/gts-ftp` with the real project directory.

**Every hour** (recommended — catches ~12 snapshots per run):

```cron
0 * * * * cd /path/to/gts-ftp && /usr/bin/python3 get_data.py >> /path/to/gts-ftp/fetch.log 2>&1
```

**Every 15 minutes** (stays closer to real time):

```cron
*/15 * * * * cd /path/to/gts-ftp && /usr/bin/python3 get_data.py >> /path/to/gts-ftp/fetch.log 2>&1
```

**Every 5 minutes** (matches NOAA's publish rate):

```cron
*/5 * * * * cd /path/to/gts-ftp && /usr/bin/python3 get_data.py >> /path/to/gts-ftp/fetch.log 2>&1
```

To install, run `crontab -e` and paste one of the lines above.

Find your Python path with `which python3` if it differs from `/usr/bin/python3`.

## Notes

- **Resume on failure** — the marker is updated per file, so a partial run picks up where it left off.
- **Whitelist only** — transmissions that don't match `whitelist.txt` are skipped entirely.
- **Raw snapshots** — downloaded `sn.*.txt` files are kept in `snapshots/`. Delete them periodically if disk space is a concern.
- **Long outages** — if cron is down long enough for the marker file to rotate off NOAA's listing, the next run re-downloads the full visible history.
