"""Sync a local folder to a Jetson device over WiFi via SSH/SFTP."""

from __future__ import annotations

import logging
import shlex
from pathlib import Path
from typing import Iterable, Optional, Union

import paramiko
from tqdm import tqdm

logger = logging.getLogger(__name__)

UNSAFE_REMOTE_DIRS = {
    "/",
    "/home",
    "/root",
    "/etc",
    "/usr",
    "/var",
    "/bin",
    "/sbin",
    "/opt",
    "/tmp",
}


class JetsonSyncError(Exception):
    """Raised when sync configuration or transfer fails."""


class JetsonFolderSync:
    """Clear a remote folder on Jetson and upload new files over SSH/SFTP.

    Parameters
    ----------
    host
        Jetson IP address or hostname on the local WiFi network.
    username
        SSH username on the Jetson.
    remote_dir
        Absolute path of the destination folder on the Jetson.
    port
        SSH port. Defaults to 22.
    password
        SSH password. Optional if key-based auth is used.
    key_filename
        Path to a private key file for SSH authentication.
    """

    def __init__(
        self,
        host: str,
        username: str,
        remote_dir: Union[str, Path],
        *,
        port: int = 22,
        password: Optional[str] = None,
        key_filename: Optional[Union[str, Path]] = None,
    ) -> None:
        self.host = host
        self.username = username
        self.remote_dir = self._validate_remote_dir(remote_dir)
        self.port = port
        self.password = password
        self.key_filename = str(key_filename) if key_filename else None
        self._client: Optional[paramiko.SSHClient] = None
        self._sftp: Optional[paramiko.SFTPClient] = None

    @staticmethod
    def _validate_remote_dir(remote_dir: Union[str, Path]) -> str:
        normalized = str(remote_dir).rstrip("/")
        if not normalized.startswith("/"):
            raise JetsonSyncError(
                "remote_dir must be an absolute path, e.g. /home/jetson/data/query"
            )
        if normalized in UNSAFE_REMOTE_DIRS:
            raise JetsonSyncError(f"Refusing to use unsafe remote_dir: {normalized}")
        if len(normalized.split("/")) < 3:
            raise JetsonSyncError(
                "remote_dir is too broad; use a dedicated folder such as "
                "/home/jetson/data/query"
            )
        return normalized

    def connect(self) -> None:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        connect_kwargs = {
            "hostname": self.host,
            "port": self.port,
            "username": self.username,
            "timeout": 30,
            "allow_agent": True,
            "look_for_keys": True,
        }
        if self.password:
            connect_kwargs["password"] = self.password
        if self.key_filename:
            connect_kwargs["key_filename"] = self.key_filename

        logger.info("Connecting to %s@%s:%s", self.username, self.host, self.port)
        client.connect(**connect_kwargs)
        self._client = client
        self._sftp = client.open_sftp()

    def close(self) -> None:
        if self._sftp is not None:
            self._sftp.close()
            self._sftp = None
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> "JetsonFolderSync":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _require_client(self) -> paramiko.SSHClient:
        if self._client is None:
            raise JetsonSyncError("Not connected. Call connect() first.")
        return self._client

    def _require_sftp(self) -> paramiko.SFTPClient:
        if self._sftp is None:
            raise JetsonSyncError("Not connected. Call connect() first.")
        return self._sftp

    def ensure_remote_dir(self) -> None:
        client = self._require_client()
        command = f"mkdir -p {shlex.quote(self.remote_dir)}"
        _, stdout, stderr = client.exec_command(command)
        exit_status = stdout.channel.recv_exit_status()
        if exit_status != 0:
            error = stderr.read().decode().strip()
            raise JetsonSyncError(f"Failed to create remote directory: {error}")

    def clear_remote_folder(self) -> None:
        """Delete all files and subfolders inside remote_dir."""
        client = self._require_client()
        command = (
            f"find {shlex.quote(self.remote_dir)} -mindepth 1 -maxdepth 1 "
            f"-exec rm -rf {{}} +"
        )
        logger.info("Clearing remote folder: %s", self.remote_dir)
        _, stdout, stderr = client.exec_command(command)
        exit_status = stdout.channel.recv_exit_status()
        if exit_status != 0:
            error = stderr.read().decode().strip()
            raise JetsonSyncError(f"Failed to clear remote folder: {error}")

    @staticmethod
    def _iter_local_files(local_dir: Path) -> Iterable[tuple[Path, Path]]:
        for path in sorted(local_dir.rglob("*")):
            if path.is_file():
                yield path, path.relative_to(local_dir)

    def upload_folder(
        self,
        local_dir: Union[str, Path],
        *,
        clear_first: bool = True,
        show_progress: bool = True,
    ) -> int:
        """Upload all files from local_dir to remote_dir.

        Returns
        -------
        int
            Number of uploaded files.
        """
        local_path = local_dir if isinstance(local_dir, Path) else Path(local_dir)
        if not local_path.exists():
            raise JetsonSyncError(f"Local folder not found: {local_path}")
        if not local_path.is_dir():
            raise JetsonSyncError(f"Local path is not a directory: {local_path}")

        sftp = self._require_sftp()
        self.ensure_remote_dir()
        if clear_first:
            self.clear_remote_folder()

        files = list(self._iter_local_files(local_path))
        if not files:
            logger.warning("No files found in %s", local_path)
            return 0

        iterator: Iterable[tuple[Path, Path]] = files
        if show_progress:
            iterator = tqdm(files, desc="Uploading", unit="file")

        uploaded = 0
        for local_file, relative_path in iterator:
            remote_file = f"{self.remote_dir}/{relative_path.as_posix()}"
            remote_parent = str(Path(remote_file).parent)
            self._mkdir_p(remote_parent)
            sftp.put(str(local_file), remote_file)
            uploaded += 1
            logger.debug("Uploaded %s -> %s", local_file, remote_file)

        logger.info("Uploaded %s files to %s", uploaded, self.remote_dir)
        return uploaded

    def _mkdir_p(self, remote_path: str) -> None:
        sftp = self._require_sftp()
        parts = remote_path.strip("/").split("/")
        current = ""
        for part in parts:
            current = f"{current}/{part}"
            try:
                sftp.stat(current)
            except FileNotFoundError:
                sftp.mkdir(current)

    def sync_folder(
        self,
        local_dir: Union[str, Path],
        *,
        clear_first: bool = True,
        show_progress: bool = True,
    ) -> int:
        """Connect, optionally clear remote folder, upload local files, disconnect."""
        with self:
            return self.upload_folder(
                local_dir,
                clear_first=clear_first,
                show_progress=show_progress,
            )
