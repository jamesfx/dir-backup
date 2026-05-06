#!/usr/bin/env python3
"""Directory timestamp backup and restore tool."""

import os
import sys
import json
import argparse
from datetime import datetime
from pathlib import Path


def collect_timestamps(directory: Path) -> list:
    entries = []

    for root, dirs, files in os.walk(str(directory)):
        dirs.sort()
        root_path = Path(root)

        if root_path != directory:
            _append_entry(entries, root_path, directory, 'dir')

        for name in sorted(files):
            _append_entry(entries, root_path / name, directory, 'file')

    # Root directory itself goes last so its mtime is captured after full walk
    _append_entry(entries, directory, directory, 'dir')

    return entries


def _ts_to_str(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S.%f')


def _str_to_ts(s: str) -> float:
    return datetime.strptime(s, '%Y-%m-%d %H:%M:%S.%f').timestamp()


def _append_entry(entries: list, path: Path, base: Path, kind: str):
    try:
        stat = path.stat()
        rel = path.relative_to(base)
        entry = {
            'path': str(rel).replace('\\', '/') if str(rel) != '.' else '.',
            'type': kind,
            'mtime': _ts_to_str(stat.st_mtime),
            'atime': _ts_to_str(stat.st_atime),
        }
        if sys.platform == 'win32':
            entry['ctime'] = _ts_to_str(stat.st_ctime)
        entries.append(entry)
    except OSError as e:
        print(f"  Warning: cannot stat {path}: {e}", file=sys.stderr)


def _set_creation_time_windows(path: str, timestamp: float) -> bool:
    """Set creation time via Win32 SetFileTime."""
    try:
        import ctypes
        import ctypes.wintypes

        GENERIC_WRITE = 0x40000000
        OPEN_EXISTING = 3
        FILE_FLAG_BACKUP_SEMANTICS = 0x02000000

        kernel32 = ctypes.windll.kernel32
        EPOCH_DIFF = 116444736000000000  # 100-ns intervals between 1601-01-01 and 1970-01-01
        ft_val = int(timestamp * 10_000_000) + EPOCH_DIFF
        filetime = ctypes.wintypes.FILETIME(ft_val & 0xFFFFFFFF, (ft_val >> 32) & 0xFFFFFFFF)

        handle = kernel32.CreateFileW(
            path, GENERIC_WRITE, 0, None, OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS, None
        )
        if handle == ctypes.wintypes.HANDLE(-1).value:
            return False
        try:
            return bool(kernel32.SetFileTime(handle, ctypes.byref(filetime), None, None))
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def cmd_backup(args):
    directory = Path(args.directory).resolve()
    if not directory.is_dir():
        sys.exit(f"Error: '{directory}' is not a directory")

    if args.file:
        output_file = Path(args.file)
    else:
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        output_file = Path(f"date_{ts}.dat")

    print(f"Scanning: {directory}")
    entries = collect_timestamps(directory)
    print(f"Collected {len(entries)} entries")

    # Write AFTER full scan so the output file itself is not included
    data = {
        'version': 1,
        'tool': 'dirdate',
        'directory': str(directory),
        'created': datetime.now().isoformat(),
        'platform': sys.platform,
        'entries': entries,
    }
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"Saved -> {output_file}  ({output_file.stat().st_size:,} bytes)")


def cmd_restore(args):
    if args.file:
        input_file = Path(args.file)
    else:
        candidates = sorted(Path('.').glob('date_????????_??????.dat'))
        if not candidates:
            sys.exit("Error: no backup file given and no date_*.dat found in current directory")
        input_file = candidates[-1]
        print(f"Using most recent backup: {input_file}")

    if not input_file.exists():
        sys.exit(f"Error: '{input_file}' not found")

    with open(input_file, 'r', encoding='utf-8') as f:
        data = json.load(f)

    directory = Path(args.directory).resolve() if args.directory else Path('.').resolve()
    if not directory.is_dir():
        sys.exit(f"Error: '{directory}' is not a directory")

    entries = data['entries']
    print(f"Restoring {len(entries)} entries to: {directory}")

    file_entries = [e for e in entries if e['type'] == 'file']
    dir_entries  = [e for e in entries if e['type'] == 'dir']

    # Restore deepest directories last so parent mtime is set after children are touched
    dir_entries.sort(key=lambda e: e['path'].count('/'), reverse=True)

    restored = skipped = errors = 0

    for entry in file_entries + dir_entries:
        rel = entry['path'].replace('/', os.sep)
        path = directory if rel == '.' else directory / rel

        if not path.exists():
            print(f"  Skip (missing): {rel}", file=sys.stderr)
            skipped += 1
            continue

        try:
            os.utime(path, (_str_to_ts(entry['atime']), _str_to_ts(entry['mtime'])))
            if sys.platform == 'win32' and 'ctime' in entry:
                _set_creation_time_windows(str(path), _str_to_ts(entry['ctime']))
            restored += 1
        except OSError as e:
            print(f"  Error {rel}: {e}", file=sys.stderr)
            errors += 1

    print(f"Done: {restored} restored, {skipped} skipped, {errors} errors")


class HelpOnErrorParser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_help(sys.stderr)
        print(f"\nError: {message}", file=sys.stderr)
        sys.exit(2)


def main():
    parser = HelpOnErrorParser(
        description='Backup and restore directory timestamps.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  dirdate.py backup\n"
            "  dirdate.py backup C:\\MyFolder\n"
            "  dirdate.py backup C:\\MyFolder -f my_backup.dat\n"
            "  dirdate.py restore\n"
            "  dirdate.py restore my_backup.dat\n"
            "  dirdate.py restore my_backup.dat -d C:\\MyFolder\n"
        ),
    )
    sub = parser.add_subparsers(dest='command', parser_class=HelpOnErrorParser)

    bp = sub.add_parser('backup', help='Backup timestamps to a file',
                        formatter_class=argparse.RawDescriptionHelpFormatter,
                        epilog=(
                            "Examples:\n"
                            "  dirdate.py backup\n"
                            "  dirdate.py backup C:\\MyFolder\n"
                            "  dirdate.py backup C:\\MyFolder -f my_backup.dat\n"
                        ))
    bp.add_argument('directory', nargs='?', default='.',
                    help='Directory to scan (default: current directory)')
    bp.add_argument('-f', '--file', metavar='FILE',
                    help='Output file (default: date_YYYYMMDD_HHMMSS.dat)')

    rp = sub.add_parser('restore', help='Restore timestamps from a file',
                        formatter_class=argparse.RawDescriptionHelpFormatter,
                        epilog=(
                            "Examples:\n"
                            "  dirdate.py restore\n"
                            "  dirdate.py restore my_backup.dat\n"
                            "  dirdate.py restore my_backup.dat -d C:\\MyFolder\n"
                        ))
    rp.add_argument('file', nargs='?',
                    help='Backup file (default: most recent date_*.dat in current directory)')
    rp.add_argument('-d', '--directory', metavar='DIR',
                    help='Target directory (default: current directory)')

    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)

    args, unknown = parser.parse_known_args()

    if args.command is None:
        parser.print_help()
        sys.exit(0)

    if unknown:
        subparser = bp if args.command == 'backup' else rp
        subparser.error(f"unrecognized arguments: {' '.join(unknown)}")

    if args.command == 'backup':
        cmd_backup(args)
    else:
        cmd_restore(args)


if __name__ == '__main__':
    main()
