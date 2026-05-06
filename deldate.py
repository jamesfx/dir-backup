#!/usr/bin/env python3
"""Delete files older/newer than a given date. Dry-run by default."""

import os
import sys
import argparse
from datetime import datetime
from pathlib import Path


DATE_FMTS = ('%Y-%m-%d', '%Y%m%d', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S')


def parse_date(s: str) -> datetime:
    for fmt in DATE_FMTS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(
        f"Cannot parse date '{s}'. Accepted formats: YYYY-MM-DD, YYYYMMDD, YYYY-MM-DD HH:MM:SS"
    )


def file_mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime)


def matches(mtime: datetime, before: datetime | None, after: datetime | None, use_or: bool) -> bool:
    cond_before = (mtime < before) if before else None
    cond_after  = (mtime > after)  if after  else None

    conditions = [c for c in (cond_before, cond_after) if c is not None]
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
                mtime = file_mtime(path)
                if matches(mtime, before, after, use_or):
                    targets.append(path)
            except OSError as e:
                print(f"  Warning: cannot stat {path}: {e}", file=sys.stderr)
    return targets


class HelpOnErrorParser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_help(sys.stderr)
        print(f"\nError: {message}", file=sys.stderr)
        sys.exit(2)


def main():
    parser = HelpOnErrorParser(
        description='Delete files before and/or after a given date.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Date formats accepted:\n"
            "  YYYY-MM-DD          e.g. 2024-01-15\n"
            "  YYYYMMDD            e.g. 20240115\n"
            "  YYYY-MM-DD HH:MM:SS e.g. \"2024-01-15 09:30:00\"\n"
            "\n"
            "Examples:\n"
            "  deldate.py --before 2024-01-01\n"
            "  deldate.py --after  2024-12-31\n"
            "  deldate.py --before 2024-01-01 --after 2024-12-31          (AND: between)\n"
            "  deldate.py --before 2024-01-01 --after 2024-12-31 --or     (OR: outside)\n"
            "  deldate.py --before 2024-01-01 -d C:\\MyFolder --apply\n"
        ),
    )

    parser.add_argument('-d', '--directory', metavar='DIR', default='.',
                        help='Target directory (default: current directory)')
    parser.add_argument('--before', metavar='DATE', type=parse_date,
                        help='Match files modified BEFORE this date (exclusive)')
    parser.add_argument('--after', metavar='DATE', type=parse_date,
                        help='Match files modified AFTER this date (exclusive)')
    parser.add_argument('--or', dest='use_or', action='store_true',
                        help='Use OR logic when both --before and --after are given (default: AND)')
    parser.add_argument('-a', '--apply', action='store_true',
                        help='Actually delete files (default: dry-run)')

    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)

    args = parser.parse_args()

    if not args.before and not args.after:
        parser.error("at least one of --before or --after is required")

    directory = Path(args.directory).resolve()
    if not directory.is_dir():
        parser.error(f"'{directory}' is not a directory")

    before = args.before
    after  = args.after
    use_or = args.use_or

    # Describe the filter being applied
    if before and after:
        logic = "OR" if use_or else "AND"
        desc = f"before {before.strftime('%Y-%m-%d %H:%M:%S')} {logic} after {after.strftime('%Y-%m-%d %H:%M:%S')}"
    elif before:
        desc = f"before {before.strftime('%Y-%m-%d %H:%M:%S')}"
    else:
        desc = f"after {after.strftime('%Y-%m-%d %H:%M:%S')}"

    print(f"Directory : {directory}")
    print(f"Condition : {desc}")
    print(f"Mode      : {'APPLY (delete)' if args.apply else 'DRY-RUN (no changes)'}")
    print()

    targets = collect_targets(directory, before, after, use_or)

    if not targets:
        print("No matching files found.")
        return

    cwd = Path.cwd()
    deleted = errors = 0

    for path in targets:
        try:
            rel = path.relative_to(cwd)
        except ValueError:
            rel = path

        mtime = file_mtime(path).strftime('%Y-%m-%d %H:%M:%S')

        if args.apply:
            try:
                path.unlink()
                print(f"  Deleted  [{mtime}]  {rel}")
                deleted += 1
            except OSError as e:
                print(f"  Error    [{mtime}]  {rel}  ({e})", file=sys.stderr)
                errors += 1
        else:
            print(f"  Would delete  [{mtime}]  {rel}")

    print()
    if args.apply:
        print(f"Done: {deleted} deleted, {errors} errors")
    else:
        print(f"Dry-run: {len(targets)} file(s) would be deleted. Add --apply / -a to actually delete.")


if __name__ == '__main__':
    main()
