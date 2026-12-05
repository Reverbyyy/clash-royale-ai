"""Local APK/resource preparation. Never launches a game or downloads game content."""

import argparse
import hashlib
import json
import os
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath

from native_runner.apk_bundle import ApkBundle

PACKAGE = Path(__file__).resolve().parent


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def supported_engine():
    return json.loads((PACKAGE / "supported_engine.json").read_text(encoding="utf-8"))


def apk_matches_libg(apk, libg_sha256):
    """Return whether an APK or XAPK split set carries the exact engine hash."""
    try:
        bundle = ApkBundle(Path(apk))
        for abi in ("arm64-v8a", "x86_64", "armeabi-v7a", "x86"):
            try:
                if bundle.libg_sha256(abi) == libg_sha256:
                    return True
            except KeyError:
                pass
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, json.JSONDecodeError):
        return False
    return False


def bundle_info(path):
    """Return package/version/split metadata for a local APK or XAPK."""
    bundle = ApkBundle(Path(path))
    return {
        "package": bundle.package_name,
        "version_code": bundle.version_code,
        "version_name": bundle.version_name,
        "splits": bundle.splits,
        "manifest": bundle.manifest,
    }


def package_signed_splits(manifest_source: Path, split_paths: list[Path], output: Path):
    """Wrap a matching set of signed split APKs in the XAPK transport format."""
    source = ApkBundle(manifest_source)
    if source.manifest is None:
        raise ValueError("Split APK packaging requires an XAPK input manifest")
    by_id = {split["id"]: Path(path) for split, path in zip(source.splits, split_paths, strict=True)}
    manifest = dict(source.manifest)
    manifest["split_apks"] = [{**split, "file": Path(split["file"]).name} for split in source.splits]
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(output.suffix + ".tmp")
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, separators=(",", ":")))
        for split in source.splits:
            archive.write(by_id[split["id"]], Path(split["file"]).name, compress_type=zipfile.ZIP_STORED)
    os.replace(temp, output)


def extract_splits(input_path: Path, destination: Path):
    bundle = ApkBundle(input_path)
    extracted = bundle.extract_splits(destination)
    print(
        json.dumps(
            {
                "splits": [
                    {"id": split["id"], "file": path.name, "sha256": sha256(path)}
                    for split, path in zip(bundle.splits, extracted, strict=True)
                ]
            }
        ),
        flush=True,
    )


def apk_matches_release(apk, libg_sha256=None):
    """Accept the pinned download or any re-signed/watermarked copy of the same engine.

    Null's rewrites a custom APK Signing Block entry on every download, so no two official
    downloads share a whole-file hash.  The probe, hooks, and attestation depend on the
    ``libg.so`` payload, which is byte-identical across those copies.  A file that matches
    neither the pinned whole-file hash nor the pinned engine payload is rejected.

    ``libg_sha256`` overrides the supported-engine pin for a target build that is not yet
    promoted to ``supported_engine.json`` (for example the 16.635.1 port).
    """
    release = supported_engine()
    expected_libg = libg_sha256 or release["libg_sha256"]
    try:
        if libg_sha256 is None and sha256(apk) == release["apk_sha256"]:
            return True
    except OSError:
        return False
    return apk_matches_libg(apk, expected_libg)


def relative_file(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
        raise ValueError(f"Invalid resource path: {name}")
    return path


def validate_update(update: Path):
    release = supported_engine()
    if sha256(update / "fingerprint.json") != release["runtime_fingerprint_sha256"]:
        raise ValueError("Runtime update fingerprint differs from supported_engine.json")
    manifest = json.loads((PACKAGE / "data/competitive/manifest.json").read_text(encoding="utf-8"))
    # Check all required update facts before producing a build tree.
    for name, expected in manifest["source_files"].items():
        if name.startswith("runtime-update/") and sha256(update / name.removeprefix("runtime-update/")) != expected:
            raise ValueError(f"Runtime source hash mismatch: {name}")
    return manifest


def prepare(input_apk: Path, update: Path | None, workspace: Path):
    release = supported_engine()
    if not apk_matches_release(input_apk):
        raise ValueError("Input APK does not carry the supported engine; supply the unmodified supported APK")
    if update is None:
        raise ValueError("Local resource compilation requires --runtime-update.")
    manifest = validate_update(update)
    workspace.mkdir(parents=True, exist_ok=True)
    base = workspace / release["resource_directory"]
    bundle = ApkBundle(input_apk)
    with zipfile.ZipFile(input_apk) as outer:
        if bundle.manifest is None:
            for item in outer.infolist():
                if item.is_dir() or not (
                    item.filename.startswith("assets/") or item.filename == f"lib/{release['abi']}/libg.so"
                ):
                    continue
                destination = base / relative_file(item.filename)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with outer.open(item) as source, destination.open("wb") as target:
                    shutil.copyfileobj(source, target)
        else:
            # Game assets and native code are carried by different APK splits.
            for split in bundle.splits:
                with bundle._open_split(split["file"]) as apk:
                    for item in apk.infolist():
                        if item.is_dir() or not (
                            item.filename.startswith("assets/") or item.filename == f"lib/{release['abi']}/libg.so"
                        ):
                            continue
                        destination = base / relative_file(item.filename)
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        with apk.open(item) as source, destination.open("wb") as target:
                            shutil.copyfileobj(source, target)
    shutil.copytree(update, workspace / "runtime-update")
    for name, expected in manifest["source_files"].items():
        if sha256(workspace / name) != expected:
            raise ValueError(f"Prepared resource hash mismatch: {name}")
    print(f"Verified APK and all {len(manifest['source_files'])} pinned resource files", flush=True)


def patch(source: Path):
    game = source / "smali/com/supercell/clashroyale/GameApp.smali"
    text = game.read_text(encoding="utf-8")
    if '"crprobe"' in text:
        raise ValueError("Decoded APK is already patched; use a pristine decode of the supported input APK")
    anchor = ".method public final a()Z\n    .locals 3\n"
    if text.count(anchor) != 1:
        raise ValueError("Unsupported GameApp.a() layout")
    bootstrap = '\n    const-string v0, "crprobe"\n    invoke-static {v0}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V\n'
    # Return false from the online-loader gate so Titan initializes libg and its renderer directly.
    bootstrap += "    const/4 v0, 0x0\n    return v0\n"
    game.write_text(text.replace(anchor, anchor + bootstrap), encoding="utf-8")
    titan = source / "smali/com/supercell/titan/GameApp.smali"
    text = titan.read_text(encoding="utf-8")
    pattern = r'(    const-string v3, "g"\s+(?:\.line \d+\s+)*invoke-static \{v3\}, Ljava/lang/System;->loadLibrary\(Ljava/lang/String;\)V)'
    text, count = re.subn(
        pattern,
        lambda m: (
            '    const-string v3, "scid_sdk"\n'
            "    invoke-static {v3}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V\n\n"
            + m[0]
            + '\n\n    const-string v3, "crprobe"\n    invoke-static {v3}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V\n    invoke-static {}, Lcom/supercell/titan/GameApp;->nativeBootstrapProbe()V'
        ),
        text,
    )
    if count != 1 or text.count("# direct methods") != 1:
        raise ValueError("Unsupported Titan native-library bootstrap layout")
    text = text.replace(
        "# direct methods", "# direct methods\n.method private static native nativeBootstrapProbe()V\n.end method\n"
    )
    titan.write_text(text, encoding="utf-8")


def verify(apk: Path, probe: Path, libg_sha256=None):
    release = supported_engine()
    expected_libg = libg_sha256 or release["libg_sha256"]
    bundle = ApkBundle(apk)
    abi = release["abi"]
    if bundle.libg_sha256(abi) != expected_libg:
        raise ValueError(f"Output APK payload mismatch: lib/{abi}/libg.so")
    if hashlib.sha256(bundle.read_entry(f"lib/{abi}/libcrprobe.so")).hexdigest() != sha256(probe):
        raise ValueError(f"Output APK payload mismatch: lib/{abi}/libcrprobe.so")
    if any(name.startswith("assets/firstlight/") for name in bundle.member_names()):
        raise ValueError("Offline APK must reuse device resources, not bundle an update")
    report = {
        "schema": "firstlight-offline-build.v1",
        "apk_sha256": sha256(apk),
        "probe_sha256": sha256(probe),
        "libg_sha256": expected_libg,
        "resources": "existing-device-update",
    }
    if expected_libg == release.get("libg_sha256"):
        report["supported_engine"] = release
    apk.with_suffix(".build.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Verified output payload and wrote build receipt", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check-input")
    p.add_argument("--input-apk", type=Path, required=True)
    p.add_argument("--libg-sha256", default="")
    p = sub.add_parser("prepare")
    p.add_argument("--input-apk", type=Path, required=True)
    p.add_argument("--runtime-update", type=Path)
    p.add_argument("--workspace", type=Path, required=True)
    p = sub.add_parser("patch")
    p.add_argument("--source", type=Path, required=True)
    p = sub.add_parser("verify")
    p.add_argument("--apk", type=Path, required=True)
    p.add_argument("--probe", type=Path, required=True)
    p.add_argument("--libg-sha256", default="")
    p = sub.add_parser("extract-splits")
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--destination", type=Path, required=True)
    p = sub.add_parser("package-splits")
    p.add_argument("--manifest-source", type=Path, required=True)
    p.add_argument("--split", action="append", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "check-input":
        expected_libg = args.libg_sha256 or None
        if not apk_matches_release(args.input_apk, expected_libg):
            raise ValueError("Input APK does not carry the supported engine; supply the unmodified supported APK")
        info = bundle_info(args.input_apk)
        print(
            json.dumps(
                {"verified": True, **{k: info[k] for k in ("package", "version_code", "version_name", "splits")}}
            ),
            flush=True,
        )
    elif args.command == "extract-splits":
        extract_splits(args.input, args.destination)
    elif args.command == "package-splits":
        package_signed_splits(args.manifest_source, args.split, args.output)
    elif args.command == "prepare":
        prepare(args.input_apk, args.runtime_update, args.workspace)
    elif args.command == "patch":
        patch(args.source)
    else:
        verify(args.apk, args.probe, args.libg_sha256 or None)


if __name__ == "__main__":
    main()
