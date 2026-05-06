#!/usr/bin/env python3
"""
Clean a directory by date range — with automatic timestamp backup/restore.

Dry-run (default): show files that would be deleted.
Apply (-a):        1) backup all timestamps  2) delete matching files  3) restore timestamps
"""

import os
import re
import sys
import json
import argparse
from datetime import datetime
from pathlib import Path


# ---------------------------------------------------------------------------
# yy년mm월전체 pattern inference
# ---------------------------------------------------------------------------

def infer_from_dirname(dirname: str):
    """
    If dirname matches 'yy년mm월전체', return (before, after, dat_filename).
    Otherwise return (None, None, None).
    """
    m = re.search(r'(\d{2})년(\d{2})월전체', dirname)
    if not m:
        return None, None, None

    yy, mm = int(m.group(1)), int(m.group(2))
    year = 2000 + yy
    next_year  = year + 1 if mm == 12 else year
    next_month = 1        if mm == 12 else mm + 1

    before   = datetime(year, mm, 1)
    after    = datetime(next_year, next_month, 2)
    dat_name = f"{yy:02d}{mm:02d}.dat"
    return before, after, dat_name


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

DATE_FMTS = ('%Y-%m-%d', '%Y%m%d', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S')


def parse_date(s: str) -> datetime:
    for fmt in DATE_FMTS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(
        f"Cannot parse '{s}'. Accepted: YYYY-MM-DD  YYYYMMDD  YYYY-MM-DD HH:MM:SS"
    )


def fmt_dt(dt: datetime) -> str:
    return dt.strftime('%Y-%m-%d %H:%M:%S')


# ---------------------------------------------------------------------------
# Timestamp backup / restore  (dirdate logic)
# ---------------------------------------------------------------------------

def _ts_to_str(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S.%f')


def _str_to_ts(s: str) -> float:
    return datetime.strptime(s, '%Y-%m-%d %H:%M:%S.%f').timestamp()


def _append_ts_entry(entries: list, path: Path, base: Path, kind: str):
    try:
        stat = path.stat()
        rel = str(path.relative_to(base)).replace('\\', '/')
        entry = {
            'path': rel if rel != '.' else '.',
            'type': kind,
            'mtime': _ts_to_str(stat.st_mtime),
            'atime': _ts_to_str(stat.st_atime),
        }
        if sys.platform == 'win32':
            entry['ctime'] = _ts_to_str(stat.st_ctime)
        entries.append(entry)
    except OSError as e:
        print(f"  Warning: cannot stat {path}: {e}", file=sys.stderr)


def collect_timestamps(directory: Path) -> list:
    entries = []
    for root, dirs, files in os.walk(str(directory)):
        dirs.sort()
        root_path = Path(root)
        if root_path != directory:
            _append_ts_entry(entries, root_path, directory, 'dir')
        for name in sorted(files):
            _append_ts_entry(entries, root_path / name, directory, 'file')
    _append_ts_entry(entries, directory, directory, 'dir')  # root last
    return entries


def save_timestamps(directory: Path, dat_file: Path):
    print(f"[1/3] Backing up timestamps: {directory}")
    entries = collect_timestamps(directory)
    data = {
        'version': 1,
        'tool': 'cleandir',
        'directory': str(directory),
        'created': datetime.now().isoformat(),
        'platform': sys.platform,
        'entries': entries,
    }
    with open(dat_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"      Saved {len(entries)} entries -> {dat_file}  ({dat_file.stat().st_size:,} bytes)")


def _set_ctime_windows(path: str, timestamp: float) -> bool:
    try:
        import ctypes, ctypes.wintypes
        GENERIC_WRITE          = 0x40000000
        OPEN_EXISTING          = 3
        FILE_FLAG_BACKUP_SEM   = 0x02000000
        EPOCH_DIFF             = 116444736000000000
        kernel32               = ctypes.windll.kernel32
        ft_val                 = int(timestamp * 10_000_000) + EPOCH_DIFF
        filetime               = ctypes.wintypes.FILETIME(ft_val & 0xFFFFFFFF, (ft_val >> 32) & 0xFFFFFFFF)
        handle = kernel32.CreateFileW(path, GENERIC_WRITE, 0, None, OPEN_EXISTING, FILE_FLAG_BACKUP_SEM, None)
        if handle == ctypes.wintypes.HANDLE(-1).value:
            return False
        try:
            return bool(kernel32.SetFileTime(handle, ctypes.byref(filetime), None, None))
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def restore_timestamps(directory: Path, dat_file: Path):
    print(f"[3/3] Restoring timestamps from {dat_file}")
    with open(dat_file, 'r', encoding='utf-8') as f:
        data = json.load(f)

    entries      = data['entries']
    file_entries = [e for e in entries if e['type'] == 'file']
    dir_entries  = [e for e in entries if e['type'] == 'dir']
    dir_entries.sort(key=lambda e: e['path'].count('/'), reverse=True)

    restored = skipped = errors = 0
    for entry in file_entries + dir_entries:
        rel  = entry['path'].replace('/', os.sep)
        path = directory if rel == '.' else directory / rel
        if not path.exists():
            skipped += 1
            continue
        try:
            os.utime(path, (_str_to_ts(entry['atime']), _str_to_ts(entry['mtime'])))
            if sys.platform == 'win32' and 'ctime' in entry:
                _set_ctime_windows(str(path), _str_to_ts(entry['ctime']))
            restored += 1
        except OSError as e:
            print(f"  Error {rel}: {e}", file=sys.stderr)
            errors += 1

    print(f"      {restored} restored, {skipped} skipped (deleted), {errors} errors")


# ---------------------------------------------------------------------------
# File deletion  (deldate logic)
# ---------------------------------------------------------------------------

def file_mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime)


def matches(mtime: datetime, before: datetime | None, after: datetime | None, use_or: bool) -> bool:
    cond_before = (mtime < before) if before else None
    cond_after  = (mtime > after)  if after  else None
    conditions  = [c for c in (cond_before, cond_after) if c is not None]
    if not conditions:
        return False
    return any(conditions) if use_or else all(conditions)


def collect_targets(directory: Path, before, after, use_or: bool) -> list[Path]:
    targets = []
    for root, dirs, files in os.walk(str(directory)):
        dirs.sort()
        for name in sorted(files):
            path = Path(root) / name
            try:
                if matches(file_mtime(path), before, after, use_or):
                    targets.append(path)
            except OSError as e:
                print(f"  Warning: cannot stat {path}: {e}", file=sys.stderr)
    return targets


def delete_targets(targets: list[Path], cwd: Path, step_label: str) -> tuple[int, int]:
    print(f"{step_label} Deleting {len(targets)} file(s)")
    deleted = errors = 0
    for path in targets:
        try:
            rel   = path.relative_to(cwd)
        except ValueError:
            rel   = path
        mtime = file_mtime(path).strftime('%Y-%m-%d %H:%M:%S')
        try:
            path.unlink()
            print(f"  Deleted  [{mtime}]  {rel}")
            deleted += 1
        except OSError as e:
            print(f"  Error    [{mtime}]  {rel}  ({e})", file=sys.stderr)
            errors += 1
    return deleted, errors


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def filter_description(before, after, use_or: bool) -> str:
    if before and after:
        logic = "OR" if use_or else "AND"
        return f"before {fmt_dt(before)} {logic} after {fmt_dt(after)}"
    if before:
        return f"before {fmt_dt(before)}"
    return f"after {fmt_dt(after)}"


class HelpOnErrorParser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_help(sys.stderr)
        print(f"\nError: {message}", file=sys.stderr)
        sys.exit(2)


def main():
    parser = HelpOnErrorParser(
        description='Delete out-of-range files in a directory, with automatic timestamp backup/restore.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Date formats accepted:\n"
            "  YYYY-MM-DD            e.g. 2026-04-01\n"
            "  YYYYMMDD              e.g. 20260401\n"
            "  YYYY-MM-DD HH:MM:SS   e.g. \"2026-04-01 09:00:00\"\n"
            "\n"
            "Workflow:\n"
            "  Dry-run  - show files that would be deleted (no changes)\n"
            "  Apply    - (1) backup timestamps  (2) delete files  (3) restore timestamps\n"
            "\n"
            "Examples:\n"
            "  cleandir.py -d D:\\Photos\\April --before 2026-04-01 --after 2026-05-02 --or\n"
            "  cleandir.py -d D:\\Photos\\April --before 2026-04-01 --after 2026-05-02 --or -a\n"
            "  cleandir.py -d D:\\Photos\\April --before 2026-04-01 --after 2026-05-02 --or -a -f 2604.dat\n"
        ),
    )

    parser.add_argument('-d', '--directory', metavar='DIR', default='.',
                        help='Target directory (default: current directory)')
    parser.add_argument('--before', metavar='DATE', type=parse_date,
                        help='Match files modified BEFORE this date (exclusive)')
    parser.add_argument('--after', metavar='DATE', type=parse_date,
                        help='Match files modified AFTER this date (exclusive)')
    parser.add_argument('--or', dest='use_or', action='store_true',
                        help='OR logic for --before/--after (default: AND)')
    parser.add_argument('-a', '--apply', action='store_true',
                        help='Actually delete files; without this flag runs as dry-run')
    parser.add_argument('-f', '--file', metavar='FILE',
                        help='Timestamp backup file name (default: auto-generated .dat in current dir)')

    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)

    args = parser.parse_args()

    directory = Path(args.directory).resolve()
    if not directory.is_dir():
        parser.error(f"'{directory}' is not a directory")

    # Auto-infer before/after/dat from directory name when not explicitly given
    inf_before, inf_after, inf_dat = infer_from_dirname(directory.name)
    if inf_before is not None:
        if not args.before and not args.after:
            args.before  = inf_before
            args.after   = inf_after
            args.use_or  = True
            print(f"(auto) detected '{directory.name}' -> --before {fmt_dt(args.before)} --after {fmt_dt(args.after)} --or")
            if not args.file:
                args.file = inf_dat
                print(f"(auto) backup file -> {args.file}")
            print()

    if not args.before and not args.after:
        parser.error("at least one of --before or --after is required")

    cond_desc = filter_description(args.before, args.after, args.use_or)

    print(f"Directory : {directory}")
    print(f"Condition : {cond_desc}")
    print(f"Mode      : {'APPLY (backup -> delete -> restore)' if args.apply else 'DRY-RUN (no changes)'}")
    print()

    targets = collect_targets(directory, args.before, args.after, args.use_or)

    if not targets:
        print("No matching files found.")
        return

    cwd = Path.cwd()

    if not args.apply:
        # Dry-run: just list
        for path in targets:
            try:
                rel = path.relative_to(cwd)
            except ValueError:
                rel = path
            mtime = file_mtime(path).strftime('%Y-%m-%d %H:%M:%S')
            print(f"  Would delete  [{mtime}]  {rel}")
        print()
        print(f"Dry-run: {len(targets)} file(s) would be deleted.  Add --apply / -a to actually delete.")
    else:
        # Apply: backup -> delete -> restore
        if args.file:
            dat_file = Path(args.file).resolve()
        else:
            ts       = datetime.now().strftime('%Y%m%d_%H%M%S')
            dat_file = Path(f"timestamp_{ts}.dat").resolve()

        print(f"Timestamp backup file: {dat_file}")
        print()

        save_timestamps(directory, dat_file)
        print()

        # Exclude the backup file itself from deletion
        safe_targets = [p for p in targets if p.resolve() != dat_file]
        if len(safe_targets) < len(targets):
            print(f"  (backup file excluded from deletion)")
            print()

        deleted, errors = delete_targets(safe_targets, cwd, '[2/3]')
        print()

        restore_timestamps(directory, dat_file)
        print()

        print(f"Complete: {deleted} deleted, {errors} errors  |  timestamps restored from {dat_file}")


if __name__ == '__main__':
    main()
