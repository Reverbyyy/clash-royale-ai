"""Read standalone APKs and split APK sets wrapped in XAPK archives."""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath


class ApkBundle:
    """Validated view of an APK or an XAPK containing a base and split APKs."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.manifest = None
        if self.path.suffix.lower() == ".xapk":
            with zipfile.ZipFile(self.path) as archive:
                payload = json.loads(archive.read("manifest.json"))
                if not isinstance(payload, dict):
                    raise ValueError("XAPK manifest must be an object")
                splits = payload.get("split_apks")
                if not isinstance(splits, list) or not splits:
                    raise ValueError("XAPK manifest has no split_apks list")
                checked = []
                for split in splits:
                    if not isinstance(split, dict) or not isinstance(split.get("file"), str):
                        raise ValueError("Invalid XAPK split entry")
                    name = split["file"]
                    item = PurePosixPath(name)
                    if item.is_absolute() or ".." in item.parts or "\\" in name or ":" in name:
                        raise ValueError(f"Invalid XAPK split path: {name}")
                    try:
                        raw = archive.open(name)
                    except KeyError as error:
                        raise ValueError(f"XAPK split is missing: {name}") from error
                    try:
                        with raw, zipfile.ZipFile(raw):
                            pass
                    except zipfile.BadZipFile as error:
                        raise ValueError(f"XAPK split is not an APK archive: {name}") from error
                    checked.append({"file": name, "id": split.get("id", "")})
                bases = [split for split in checked if split["id"] == "base"]
                if len(bases) != 1:
                    raise ValueError("XAPK must contain exactly one base split")
                if not isinstance(payload.get("package_name"), str) or not isinstance(payload.get("version_code"), str):
                    raise ValueError("XAPK manifest lacks package_name or version_code")
                self.manifest = payload
                self.splits = checked
        else:
            self.splits = [{"file": self.path.name, "id": "base"}]

    @property
    def package_name(self) -> str | None:
        return self.manifest.get("package_name") if self.manifest else None

    @property
    def version_code(self) -> str | None:
        return self.manifest.get("version_code") if self.manifest else None

    @property
    def version_name(self) -> str | None:
        return self.manifest.get("version_name") if self.manifest else None

    @contextmanager
    def _open_split(self, name: str):
        if self.manifest is None:
            if name != self.path.name:
                raise KeyError(name)
            with zipfile.ZipFile(self.path) as archive:
                yield archive
            return
        with zipfile.ZipFile(self.path) as archive, archive.open(name) as payload:
            with zipfile.ZipFile(payload) as split:
                yield split

    def read_entry(self, member: str, split_id: str | None = None) -> bytes:
        """Read a member from the named split, or search the split set."""
        candidates = self.splits
        if split_id is not None:
            candidates = [split for split in candidates if split["id"] == split_id]
        for split in candidates:
            try:
                with self._open_split(split["file"]) as apk:
                    return apk.read(member)
            except KeyError:
                continue
        raise KeyError(member)

    def read_libg(self, abi: str) -> bytes:
        return self.read_entry(f"lib/{abi}/libg.so")

    def member_names(self):
        for split in self.splits:
            with self._open_split(split["file"]) as apk:
                yield from apk.namelist()

    def libg_sha256(self, abi: str) -> str:
        return hashlib.sha256(self.read_libg(abi)).hexdigest()

    @staticmethod
    def installed_split_name(split_id: str) -> str:
        if split_id == "base":
            return "base.apk"
        if split_id == "install_time_asset_pack":
            return "split_install_time_asset_pack.apk"
        if split_id.startswith("config."):
            return f"split_config.{split_id.removeprefix('config.')}.apk"
        return f"split_{split_id}.apk"

    def split_sha256(self, split_id: str) -> str:
        split = next(item for item in self.splits if item["id"] == split_id)
        digest = hashlib.sha256()
        if self.manifest is None:
            with self.path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                    digest.update(chunk)
        else:
            with zipfile.ZipFile(self.path) as archive, archive.open(split["file"]) as stream:
                for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                    digest.update(chunk)
        return digest.hexdigest()

    def extract_splits(self, destination: Path) -> list[Path]:
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        paths = []
        for split in self.splits:
            target = destination / Path(split["file"]).name
            if self.manifest is None:
                shutil.copy2(self.path, target)
            else:
                with (
                    zipfile.ZipFile(self.path) as archive,
                    archive.open(split["file"]) as source,
                    target.open("wb") as output,
                ):
                    shutil.copyfileobj(source, output, 8 * 1024 * 1024)
            paths.append(target)
        return paths
