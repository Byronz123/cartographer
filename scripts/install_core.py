#!/usr/bin/env python3
"""Install the optional Rust engine (cartographer-core) for Cartographer.

The skill works fully without it; the engine only makes large repositories
map 10x+ faster with identical output. Nothing is ever downloaded unless you
run this script yourself.

    python3 scripts/install_core.py                 # download prebuilt binary (SHA-256 verified)
    python3 scripts/install_core.py --from-source   # build with cargo from core/
    python3 scripts/install_core.py --check         # show what is installed
    python3 scripts/install_core.py --uninstall     # remove it

Standard library only. Works on Windows, macOS and Linux.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
from map_workspace import SCHEMA_VERSION, __version__  # noqa: E402

# Set this to your GitHub "owner/repo" before publishing, or pass --repo / $CARTOGRAPHER_REPO.
DEFAULT_REPO = "Byronz123/cartographer"
EXE = "cartographer-core" + (".exe" if os.name == "nt" else "")
BIN_DIR = SKILL_DIR / "bin"
MAX_DOWNLOAD = 64 * 1024 * 1024
TIMEOUT = 60

TARGETS = {
    ("windows", "x86_64"): "x86_64-pc-windows-msvc",
    ("linux", "x86_64"): "x86_64-unknown-linux-musl",
    ("linux", "aarch64"): "aarch64-unknown-linux-musl",
    ("darwin", "x86_64"): "x86_64-apple-darwin",
    ("darwin", "aarch64"): "aarch64-apple-darwin",
}
MACHINE_ALIASES = {"amd64": "x86_64", "x64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}


def say(msg):
    print(msg, flush=True)


def detect_target(system=None, machine=None):
    system = (system or platform.system()).lower()
    machine = MACHINE_ALIASES.get((machine or platform.machine()).lower())
    return TARGETS.get((system, machine))


def asset_name(version, target):
    return f"cartographer-core-{version}-{target}" + (".exe" if "windows" in target else "")


def parse_sums(text):
    """Parse `sha256sum` output into {filename: hexdigest}."""
    sums = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(\S+)\s*$", line.strip())
        if m:
            sums[m.group(2)] = m.group(1).lower()
    return sums


def fetch(url, limit=MAX_DOWNLOAD):
    if not url.startswith("https://"):
        raise RuntimeError(f"refusing non-HTTPS URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "cartographer-install-core"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError(f"download larger than {limit} bytes: {url}")
    return data


def probe(binary):
    """Return (version, schema) reported by a binary, or raise RuntimeError."""
    try:
        out = subprocess.run([str(binary), "constants"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=30, check=True).stdout
        schema = json.loads(out.decode("utf-8"))["schema_version"]
        ver = subprocess.run([str(binary), "--version"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=30, check=True).stdout.decode("utf-8")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise RuntimeError(f"binary does not run correctly: {exc}")
    m = re.search(r"cartographer-core (\S+)", ver)
    return (m.group(1) if m else "?"), schema


def place(src_path):
    """Validate a candidate binary and atomically move it into bin/."""
    if os.name != "nt":
        os.chmod(src_path, 0o755)
    version, schema = probe(src_path)
    if schema != SCHEMA_VERSION:
        raise RuntimeError(f"schema {schema} does not match this skill (needs {SCHEMA_VERSION})")
    if version != __version__:
        raise RuntimeError(f"engine version {version} does not match skill version {__version__}")
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    dest = BIN_DIR / EXE
    os.replace(src_path, dest)
    return dest, version


def install_download(repo, version):
    if "<" in repo or not re.match(r"^[\w.-]+/[\w.-]+$", repo):
        raise RuntimeError("repository is not configured; pass --repo owner/name or set $CARTOGRAPHER_REPO")
    target = detect_target()
    if target is None:
        raise RuntimeError(
            f"no prebuilt binary for {platform.system()} {platform.machine()}; use --from-source "
            "(needs Rust) or keep using the built-in Python engine"
        )
    base = f"https://github.com/{repo}/releases/download/v{version}"
    name = asset_name(version, target)
    say(f"Downloading {name} from {base} ...")
    try:
        sums = parse_sums(fetch(f"{base}/SHA256SUMS", 1024 * 1024).decode("utf-8", errors="replace"))
        payload = fetch(f"{base}/{name}")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"download failed ({exc.code}); is release v{version} published for {repo}?")
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"download failed: {exc}")
    expected = sums.get(name)
    if not expected:
        raise RuntimeError(f"{name} is not listed in SHA256SUMS; refusing to install")
    actual = hashlib.sha256(payload).hexdigest()
    if actual != expected:
        raise RuntimeError(f"checksum mismatch for {name}: expected {expected}, got {actual}")
    say(f"SHA-256 verified: {actual}")
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".core-", dir=str(BIN_DIR))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        return place(tmp)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def install_from_source():
    cargo = shutil.which("cargo")
    if not cargo:
        raise RuntimeError("cargo not found; install Rust from https://rustup.rs or use the download mode")
    manifest = SKILL_DIR / "core" / "Cargo.toml"
    if not manifest.is_file():
        raise RuntimeError(f"{manifest} not found")
    say("Building cartographer-core with cargo (release) ...")
    res = subprocess.run([cargo, "build", "--release", "--locked", "--manifest-path", str(manifest)])
    if res.returncode != 0:
        res = subprocess.run([cargo, "build", "--release", "--manifest-path", str(manifest)])
    if res.returncode != 0:
        raise RuntimeError("cargo build failed (see output above)")
    built = SKILL_DIR / "core" / "target" / "release" / EXE
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".core-", dir=str(BIN_DIR))
    os.close(fd)
    try:
        shutil.copyfile(built, tmp)
        return place(tmp)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def check():
    from map_workspace import find_core

    core = find_core()
    say(f"Skill version: {__version__} (schema {SCHEMA_VERSION})")
    say(f"Platform target: {detect_target() or 'unsupported for prebuilt binaries'}")
    if core is None:
        say("Rust engine: not installed — the Python engine is used (fully functional).")
        return 1
    try:
        version, schema = probe(core)
    except RuntimeError as exc:
        say(f"Rust engine: {core} is broken ({exc}); Python engine will be used automatically.")
        return 1
    ok = schema == SCHEMA_VERSION
    say(f"Rust engine: {core} — version {version}, schema {schema} "
        f"({'compatible' if ok else 'INCOMPATIBLE, Python engine will be used'})")
    return 0 if ok else 1


def uninstall():
    removed = False
    for p in (BIN_DIR / "cartographer-core", BIN_DIR / "cartographer-core.exe"):
        if p.exists():
            p.unlink()
            say(f"Removed {p}")
            removed = True
    if not removed:
        say("Nothing to remove.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Install the optional Cartographer Rust engine.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--from-source", action="store_true", help="Build with cargo instead of downloading")
    mode.add_argument("--check", action="store_true", help="Show installation status")
    mode.add_argument("--uninstall", action="store_true", help="Remove the installed binary")
    parser.add_argument("--repo", default=os.environ.get("CARTOGRAPHER_REPO", DEFAULT_REPO),
                        help="GitHub owner/name hosting the releases")
    parser.add_argument("--version", default=__version__, help="Release version to download")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    if args.uninstall:
        return uninstall()
    try:
        dest, version = install_from_source() if args.from_source else install_download(args.repo, args.version)
    except RuntimeError as exc:
        say(f"error: {exc}")
        say("The skill keeps working with the built-in Python engine.")
        return 1
    say(f"✔ Installed cartographer-core {version} at {dest}")
    say("map_workspace.py now uses it automatically (--engine auto).")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass
    sys.exit(main())
