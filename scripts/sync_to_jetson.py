#!/usr/bin/env python3
"""Sync a local folder to Jetson over WiFi.

Example
-------
poetry run python scripts/sync_to_jetson.py \\
    --host 192.168.1.50 \\
    --user jetson \\
    --remote-dir /home/jetson/visual_localization/data/query \\
    --local-dir data/query
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import paramiko

from svl.utils.jetson_sync import JetsonFolderSync, JetsonSyncError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Clear a folder on Jetson and upload new images/data over WiFi via SSH."
        )
    )
    parser.add_argument(
        "--host",
        required=True,
        help="Jetson IP address on the WiFi network, e.g. 192.168.1.50",
    )
    parser.add_argument(
        "--user",
        required=True,
        help="SSH username on Jetson",
    )
    parser.add_argument(
        "--remote-dir",
        required=True,
        help="Destination folder on Jetson, e.g. /home/jetson/data/query",
    )
    parser.add_argument(
        "--local-dir",
        default="data/query",
        help="Local source folder to upload (default: data/query)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=22,
        help="SSH port (default: 22)",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="SSH password. If omitted, key-based auth is used.",
    )
    parser.add_argument(
        "--key-file",
        default=None,
        help="Path to SSH private key",
    )
    parser.add_argument(
        "--keep-existing",
        action="store_true",
        help="Do not delete existing remote files before upload",
    )
    parser.add_argument(
        "--no-progress",
        action="store_true",
        help="Disable upload progress bar",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging level",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    local_dir = Path(args.local_dir)
    if not local_dir.is_absolute():
        local_dir = Path.cwd() / local_dir

    sync = JetsonFolderSync(
        host=args.host,
        username=args.user,
        remote_dir=args.remote_dir,
        port=args.port,
        password=args.password,
        key_filename=args.key_file,
    )

    try:
        uploaded = sync.sync_folder(
            local_dir,
            clear_first=not args.keep_existing,
            show_progress=not args.no_progress,
        )
    except JetsonSyncError as exc:
        logging.error("%s", exc)
        return 1
    except paramiko.SSHException as exc:
        logging.error("SSH error: %s", exc)
        return 1
    except OSError as exc:
        logging.error("Network error: %s", exc)
        return 1

    print(f"Done. Uploaded {uploaded} files to {args.user}@{args.host}:{args.remote_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
