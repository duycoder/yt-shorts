"""OS-protected secret storage using Windows DPAPI (never stores API keys in plaintext project files)."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import tempfile
from ctypes import wintypes
from pathlib import Path

from sports_shorts.core.errors import SportsShortsError

CRYPTPROTECT_UI_FORBIDDEN = 0x01


class SecretStoreError(SportsShortsError):
    """Raised when OS secret storage fails or is unsupported."""


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(plaintext: bytes) -> bytes:
    if os.name != "nt":
        raise SecretStoreError("Windows DPAPI secret storage is only available on Windows.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    blob_in = _DATA_BLOB(len(plaintext), in_buf)
    blob_out = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "AI Sports Shorts Generator Secret",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    ):
        raise SecretStoreError("Windows DPAPI failed to encrypt the secret.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if os.name != "nt":
        raise SecretStoreError("Windows DPAPI secret storage is only available on Windows.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    blob_in = _DATA_BLOB(len(ciphertext), in_buf)
    blob_out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    ):
        raise SecretStoreError("Windows DPAPI could not decrypt the stored secret for this user.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def default_secret_store_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return root / "AISportsShorts" / "secrets.dpapi.json"


class OsSecretStore:
    """Per-user OS-encrypted secret store backed by Windows DPAPI (never plaintext on disk)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_secret_store_path()

    def set_secret(self, name: str, value: str) -> None:
        key = _validate_secret_name(name)
        if not value or not value.strip():
            raise SecretStoreError("Secret value cannot be empty. Use delete_secret to remove a key.")
        encrypted = _dpapi_protect(value.strip().encode("utf-8"))
        records = self._load_raw()
        records[key] = base64.b64encode(encrypted).decode("ascii")
        self._save_raw(records)

    def get_secret(self, name: str) -> str | None:
        key = _validate_secret_name(name)
        records = self._load_raw()
        encoded = records.get(key)
        if not encoded:
            return None
        try:
            raw = base64.b64decode(encoded.encode("ascii"))
            return _dpapi_unprotect(raw).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise SecretStoreError("Stored secret payload is corrupt.") from exc

    def has_secret(self, name: str) -> bool:
        key = _validate_secret_name(name)
        return key in self._load_raw()

    def delete_secret(self, name: str) -> bool:
        key = _validate_secret_name(name)
        records = self._load_raw()
        if key not in records:
            return False
        del records[key]
        self._save_raw(records)
        return True

    def list_secret_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._load_raw().keys()))

    def _load_raw(self) -> dict[str, str]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SecretStoreError(f"Could not read encrypted secret store: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
            return {}
        return {str(k): str(v) for k, v in data["entries"].items()}

    def _save_raw(self, entries: dict[str, str]) -> None:
        payload = {"scheme": "windows_dpapi_current_user", "entries": entries}
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".sec_", suffix=".tmp", dir=self.path.parent)
            temp_path = Path(temp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                os.replace(temp_path, self.path)
            finally:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)
        except OSError as exc:
            raise SecretStoreError(f"Could not save encrypted secret store: {exc}") from exc


def _validate_secret_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 64 or any(ch in cleaned for ch in "/\\: \t\r\n"):
        raise SecretStoreError("Secret name must be a non-empty identifier without spaces or path separators.")
    return cleaned
