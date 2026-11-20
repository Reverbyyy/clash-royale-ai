"""Install a locally built probe APK while retaining existing data on the device."""

import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import uuid
import zipfile
import hashlib
import os

from native_runner.apk_bundle import ApkBundle
from native_runner.offline_build import PACKAGE, apk_matches_release, sha256, supported_engine

APP = os.environ.get("CR_APP_PACKAGE", supported_engine()["package"])
DATA = f"/data/user/0/{APP}"
BACKUP_PREFIX = "/data/local/tmp/firstlight-install-"
LOCATIONS = {
    "ce": DATA,
    "de": f"/data/user_de/0/{APP}",
    "external": f"/sdcard/Android/data/{APP}",
    "obb": f"/sdcard/Android/obb/{APP}",
}


class Device:
    def __init__(self, adb, serial):
        self.command = [adb, "-s", serial]

    def run(self, *args, allow_failure=False):
        result = subprocess.run(self.command + list(args), capture_output=True, timeout=300)
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
        if result.returncode and not allow_failure:
            raise RuntimeError(output)
        return output

    def shell(self, script):
        return self.run("shell", script)

    def require_offline(self):
        if self.shell("id -u") != "0" or self.shell("am get-current-user") != "0":
            raise ValueError("Installation requires root ADB and Android user 0 on the dedicated offline VM")
        for family, reject in (("iptables", "icmp-port-unreachable"), ("ip6tables", "icmp6-port-unreachable")):
            self.shell(f"{family} -C OUTPUT -j CR_NATIVE_OFFLINE")
            self.shell(f"{family} -C CR_NATIVE_OFFLINE -j REJECT --reject-with {reject}")

    def install_apk(self, path):
        return self.run("shell", f"pm install --user 0 -r {shlex.quote(path)}", allow_failure=True)

    def install_apks(self, paths):
        paths = list(paths)
        if len(paths) == 1:
            return self.install_apk(paths[0])
        command = "pm install-multiple --user 0 -r " + " ".join(shlex.quote(path) for path in paths)
        return self.run("shell", command, allow_failure=True)


def require_success(output):
    if output.strip() != "Success":
        raise RuntimeError(output or "Android package operation did not report success")


def target_engine(build=None):
    if not build:
        return supported_engine()
    if build == supported_engine().get("apk_version"):
        return supported_engine()
    path = PACKAGE.parent / "docs" / "native" / build / "build.json"
    return json.loads(path.read_text(encoding="utf-8"))


def resource_hashes(device, directory=DATA + "/update"):
    text = device.shell(f"cd {shlex.quote(directory)} && find . -type f -exec sha256sum {{}} +")
    hashes = {}
    for line in text.splitlines():
        digest, name = line.split(None, 1)
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or not name.startswith("./"):
            raise ValueError("Invalid device resource checksum output")
        hashes[name[2:]] = digest
    return hashes


def baseline_content(apk):
    """Return the content version, manifest digest and asset pack in ``apk``."""
    try:
        bundle = ApkBundle(apk)
        payload = bundle.read_entry("assets/fingerprint.json")
        try:
            assets = hashlib.sha256(bundle.read_entry("assets/assets.scdb")).hexdigest()
        except KeyError:
            assets = ""
    except (KeyError, OSError, ValueError, zipfile.BadZipFile):
        return None
    try:
        manifest = json.loads(payload)
    except (UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, dict):
        return None
    version, digest = manifest.get("version"), manifest.get("sha")
    if not isinstance(version, str) or not isinstance(digest, str) or not version or not digest:
        return None
    return {"version": version, "sha": digest, "assets_sha256": assets}


def device_content_identity(device):
    """Read the content identity the client wrote into its own update folder."""
    try:
        manifest = json.loads(device.shell(f"cat {DATA}/update/fingerprint.json"))
    except json.JSONDecodeError as error:
        raise ValueError("Device update/fingerprint.json is not valid JSON") from error
    if not isinstance(manifest, dict):
        raise ValueError("Device update/fingerprint.json is not an object")
    return {"version": manifest.get("version"), "sha": manifest.get("sha")}


def validate_resources(device, hashes, baseline=None, release=None):
    """Accept the pinned 15.535.86 update, or the base pack the APK carries.

    The pinned update is no longer served, so a device may instead run on the
    content bundled in the input APK.  That mode still fails closed: the
    client-written fingerprint must match the supplied APK exactly, and any
    pinned file the device does carry must match its pinned hash.  The runner
    attestation remains the authority on whether that content is pinned enough
    for ``production_ready``.
    """
    release = release or supported_engine()
    fingerprint = hashes.get("fingerprint.json")
    if fingerprint is None:
        raise ValueError("First open the unmodified game yourself and finish the supported resource update")
    manifest = json.loads((PACKAGE / "data/competitive/manifest.json").read_text(encoding="utf-8"))
    pinned = {
        name.removeprefix("runtime-update/"): digest
        for name, digest in manifest["source_files"].items()
        if name.startswith("runtime-update/")
    }
    if fingerprint == release["runtime_fingerprint_sha256"]:
        for name, digest in pinned.items():
            if hashes.get(name) != digest:
                raise ValueError(f"Device update is incomplete or unsupported: {name}")
        return {"content_mode": "pinned", "content_version": release["runtime_content_version"]}
    if baseline is not None:
        identity = device_content_identity(device)
        if identity["version"] == baseline["version"] and identity["sha"] == baseline["sha"]:
            for name, digest in pinned.items():
                present = hashes.get(name)
                if name != "fingerprint.json" and present is not None and present != digest:
                    raise ValueError(f"Device update is incomplete or unsupported: {name}")
            return {
                "content_mode": "apk-base",
                "content_version": baseline["version"],
                "content_assets_sha256": baseline.get("assets_sha256", ""),
            }
    raise ValueError(
        "Device update is incomplete or unsupported: content is neither the pinned "
        "15.535.86 update nor the base pack bundled in the supplied APK"
    )


def check_apk(apk, release=None):
    release = release or supported_engine()
    receipt = json.loads(apk.with_suffix(".build.json").read_text(encoding="utf-8"))
    if receipt["apk_sha256"] != sha256(apk) or receipt.get("resources") != "existing-device-update":
        raise ValueError("Build the APK with build_offline_engine.ps1 before installing")
    bundle = ApkBundle(apk)
    abi = release["abi"]
    if bundle.libg_sha256(abi) != release["libg_sha256"]:
        raise ValueError("Unsupported APK engine")
    if hashlib.sha256(bundle.read_entry(f"lib/{abi}/libcrprobe.so")).hexdigest() != receipt["probe_sha256"]:
        raise ValueError("APK probe differs from its build receipt")
    if any(name.startswith("assets/firstlight/") for name in bundle.member_names()):
        raise ValueError("APK must not bundle downloaded resources")


def check_prepared_device(device, baseline=None, expected_bundle=None, release=None):
    """Check the stock installation and its downloaded content before replacement."""
    info = device.shell(f"dumpsys package {APP}")
    release = release or supported_engine()
    version_name = release.get("apk_version_name", release["apk_version"])
    if not re.search(r"\bversionName=" + re.escape(version_name) + r"(?:\s|$)", info):
        raise ValueError("Install and update the supported original APK yourself first")
    version_code = release.get("apk_version_code")
    if version_code is not None and not re.search(r"\bversionCode=" + re.escape(str(version_code)) + r"(?:\s|$)", info):
        raise ValueError("Installed game version code differs from the supported original bundle")
    users = re.findall(r"User (\d+):[^\n]*installed=true", info)
    if users != ["0"]:
        raise ValueError("Use a dedicated VM with this game installed only for Android user 0")
    paths = device.shell(f"pm path {APP}").splitlines()
    if not paths or any(not path.startswith("package:/data/app/") for path in paths):
        raise ValueError("Expected the supported APK or split-APK installation")
    if expected_bundle is not None:
        expected = {
            expected_bundle.installed_split_name(split["id"]): expected_bundle.split_sha256(split["id"])
            for split in expected_bundle.splits
        }
        actual = {Path(path.removeprefix("package:")).name: path.removeprefix("package:") for path in paths}
        if actual.keys() != expected.keys():
            raise ValueError("Installed split set differs from the supplied original XAPK")
        for name, installed_path in actual.items():
            digest = device.shell(f"sha256sum {shlex.quote(installed_path)}").split()[0]
            if digest != expected[name]:
                raise ValueError(f"Installed split differs from supplied original XAPK: {name}")
    hashes = resource_hashes(device)
    content = validate_resources(device, hashes, baseline, release)
    installed = [path.removeprefix("package:") for path in paths]
    return (installed[0] if len(installed) == 1 else installed), hashes, content


def check_original_game(device, apk, release=None):
    """Verify the original APK and updated VM before building the probe APK."""
    release = release or supported_engine()
    bundle = ApkBundle(apk)
    if bundle.package_name and bundle.package_name != release["package"]:
        raise ValueError("Input bundle package differs from supported_engine.json")
    if bundle.version_code and str(bundle.version_code) != str(release["apk_version_code"]):
        raise ValueError("Input bundle version code differs from supported_engine.json")
    if not apk_matches_release(apk, release["libg_sha256"]):
        raise ValueError("Input APK does not carry the supported engine; supply the unmodified supported APK")
    if release.get("hook_port_status") not in (None, "verified"):
        raise ValueError(
            f"Native hook port is not verified for {release.get('apk_version', 'this build')}; "
            "check cannot pass yet"
        )
    installed_paths, hashes, content = check_prepared_device(device, baseline_content(apk), bundle, release)
    if isinstance(installed_paths, str):
        installed_paths = [installed_paths]
    return {
        "original_apk_verified": True,
        "apk_version": release["apk_version"],
        "runtime_content_version": release["runtime_content_version"],
        "content_mode": content["content_mode"],
        "installed_content_version": content["content_version"],
        "installed_splits": len(installed_paths),
        "resource_files_verified": len(hashes),
    }


def restore_data(device, backup, locations):
    uid = device.shell(f"stat -c %u {DATA}")
    if not uid.isdecimal() or int(uid) < 10000:
        raise ValueError("Invalid installed app UID")
    for name in locations:
        target = LOCATIONS[name]
        device.shell(f"mkdir -p {target} && cp -a {backup}/{name}/. {target}/")
        if name in {"ce", "de"}:
            device.shell(f"chown -R {uid}:{uid} {target} && restorecon -RF {target}")


def restore(device, backup):
    """Restore the prior APK and data from a retained device-local transaction."""
    if not re.fullmatch(re.escape(BACKUP_PREFIX) + r"[0-9a-f]{32}", backup):
        raise ValueError("Invalid Firstlight backup path")
    state = json.loads(device.shell(f"cat {backup}/state.json"))
    if state["package"] != APP or any(name not in LOCATIONS for name in state["locations"]):
        raise ValueError("Invalid backup state")
    previous = state.get("previous_splits")
    if previous:
        for item in previous:
            if device.shell(f"sha256sum {backup}/{item['file']}").split()[0] != item["sha256"]:
                raise ValueError(f"Previous APK split backup checksum mismatch: {item['file']}")
    elif device.shell(f"sha256sum {backup}/previous.apk").split()[0] != state["previous_apk_sha256"]:
        raise ValueError("Previous APK backup checksum mismatch")
    if resource_hashes(device, backup + "/ce/update") != state["resource_hashes"]:
        raise ValueError("Device resource backup checksum mismatch")
    device.shell(f"am force-stop {APP}")
    if device.shell(f"pm path {APP}").startswith("package:"):
        require_success(device.shell(f"pm uninstall {APP}"))
    if previous:
        require_success(device.install_apks([backup + "/" + item["file"] for item in previous]))
    else:
        require_success(device.install_apk(backup + "/previous.apk"))
    restore_data(device, backup, state["locations"])
    if resource_hashes(device) != state["resource_hashes"]:
        raise ValueError("Restored resources differ from the backup")
    return {"restored": True, "backup": backup}


def seed_base_assets(device, apk):
    """Copy the APK's bundled ``assets.scdb`` into the device update folder.

    The probe only hashes and maps ``update/assets.scdb``.  A client that never
    finishes an update leaves that file absent, which keeps
    ``content_assets_mapped`` and ``production_ready`` false even though the
    game is reading the identical pack from inside the APK.  Seeding it makes
    the runner report the content it is actually using.
    """
    payload = ApkBundle(apk).read_entry("assets/assets.scdb")
    digest = hashlib.sha256(payload).hexdigest()
    uid = device.shell(f"stat -c %u {DATA}")
    if not uid.isdecimal() or int(uid) < 10000:
        raise ValueError("Invalid installed app UID")
    staged = f"/data/local/tmp/firstlight-assets-{uuid.uuid4().hex}.scdb"
    with tempfile.NamedTemporaryFile(suffix=".scdb", delete=False) as handle:
        handle.write(payload)
        local = handle.name
    try:
        device.run("push", local, staged)
        if device.shell(f"sha256sum {staged}").split()[0] != digest:
            raise ValueError("Uploaded base content checksum mismatch")
        device.shell(f"mkdir -p {DATA}/update && cp {staged} {DATA}/update/assets.scdb")
        device.shell(f"chown {uid}:{uid} {DATA}/update/assets.scdb && chmod 600 {DATA}/update/assets.scdb")
        device.shell(f"restorecon -RF {DATA}/update")
    finally:
        Path(local).unlink(missing_ok=True)
        device.shell(f"rm -f {staged}")
    return digest


def install(device, apk, receipt_path, release=None):
    release = release or supported_engine()
    check_apk(apk, release)
    old_paths, before, content = check_prepared_device(device, baseline_content(apk), release=release)
    if isinstance(old_paths, str):
        old_paths = [old_paths]
    if content["content_mode"] == "apk-base" and "assets.scdb" not in before:
        # The runner can only hash and map update/assets.scdb, so give it the
        # byte-identical pack the APK already serves the game.
        content["content_assets_sha256"] = seed_base_assets(device, apk)
        before = resource_hashes(device)
    device.shell(f"am force-stop {APP}")
    backup = BACKUP_PREFIX + uuid.uuid4().hex
    print(f"Preserving existing app data on the device: {backup}", file=sys.stderr, flush=True)
    device.shell(f"mkdir -m 700 {backup}")
    previous_splits = []
    for index, old_path in enumerate(old_paths):
        name = f"previous-{index}.apk"
        target = f"{backup}/{name}"
        device.shell(f"cp {shlex.quote(old_path)} {target}")
        previous_splits.append({"file": name, "sha256": device.shell(f"sha256sum {target}").split()[0]})
    locations = []
    for name, path in LOCATIONS.items():
        if device.shell(f"if [ -d {path} ]; then echo present; fi") == "present":
            device.shell(f"cp -a {path} {backup}/{name}")
            locations.append(name)
    if "ce" not in locations or resource_hashes(device, backup + "/ce/update") != before:
        raise ValueError("Device backup failed resource verification; original installation retained")
    state = {
        "package": APP,
        "backup": backup,
        "locations": locations,
        "resource_hashes": before,
        "previous_splits": previous_splits,
        "apk_sha256": sha256(apk),
        "installed": False,
        "content_mode": content["content_mode"],
        "installed_content_version": content["content_version"],
        "content_assets_sha256": content.get("content_assets_sha256", ""),
    }
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    device.run("push", str(receipt_path), backup + "/state.json")
    candidate_bundle = ApkBundle(apk)
    local_candidates = candidate_bundle.extract_splits(Path(tempfile.mkdtemp(prefix="firstlight-install-")))
    candidates = []
    try:
        for index, local in enumerate(local_candidates):
            candidate = f"{backup}/candidate-{index}.apk"
            device.run("push", str(local), candidate)
            if device.shell(f"sha256sum {candidate}").split()[0] != sha256(local):
                raise ValueError("Uploaded APK split checksum mismatch; original installation retained")
            candidates.append(candidate)
    finally:
        for local in local_candidates:
            local.unlink(missing_ok=True)
        if local_candidates:
            local_candidates[0].parent.rmdir()
    changed = False
    try:
        output = device.install_apks(candidates)
        if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in output:
            print("Replacing the differently signed APK; resources stay on this device", file=sys.stderr, flush=True)
            changed = True
            require_success(device.shell(f"pm uninstall {APP}"))
            require_success(device.install_apks(candidates))
            restore_data(device, backup, locations)
        else:
            require_success(output)
            changed = True
        if resource_hashes(device) != before:
            raise ValueError("Installed app resources differ from the preserved update")
    except (Exception, KeyboardInterrupt):
        if changed:
            restore(device, backup)
        raise
    state.update(installed=True, resource_files_verified=len(before))
    receipt_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    return {
        "installed": True,
        "backup": backup,
        "resource_files_verified": len(before),
        "content_mode": content["content_mode"],
        "installed_content_version": content["content_version"],
        "content_assets_sha256": content.get("content_assets_sha256", ""),
        "receipt": str(receipt_path),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--serial", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--apk", type=Path)
    group.add_argument("--check-original", type=Path)
    group.add_argument("--restore")
    parser.add_argument("--target-build", default="")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args(argv)
    device = Device(args.adb, args.serial)
    device.require_offline()
    release = target_engine(args.target_build)
    if args.check_original:
        result = check_original_game(device, args.check_original, release)
    elif args.restore:
        result = restore(device, args.restore)
        if args.receipt:
            state = json.loads(args.receipt.read_text(encoding="utf-8"))
            state.update(installed=False, restored=True)
            args.receipt.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    else:
        result = install(device, args.apk, args.receipt or args.apk.with_suffix(".install.json"), release)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
