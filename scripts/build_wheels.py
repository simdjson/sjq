#!/usr/bin/env python3
"""Wraps the binaries of a release in Python wheels, for PyPI (simdjson-jq).

Usage: scripts/build_wheels.py v0.4.0 ASSETS_DIR [OUT_DIR]

ASSETS_DIR holds the release assets (gh release download), SHA256SUMS
included; each archive is checked against it. OUT_DIR (default: dist/) gets
one wheel per binary found. A release can lack the macOS binary for a while
(scripts/release-macos.sh attaches it): its wheel is then built on a later
run, and PyPI accepts it as a new file of the same version.

The wheels hold no Python code: the binary goes to the scripts directory of
the environment (bin/ or Scripts\\), so `pip install simdjson-jq` (or pipx,
uv tool) puts `sjq` on the PATH.
"""
import base64
import hashlib
import io
import os
import re
import stat
import sys
import tarfile
import zipfile

NAME = "simdjson-jq"
DIST = "simdjson_jq"
SUMMARY = "A fast, jq-compatible command-line JSON processor built on simdjson (the sjq binary)"
REPO = "simdjson/sjq"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

# Release asset -> wheel platform tag. The Linux binaries are static: they
# run on any glibc or musl distribution. The macOS binary is universal.
PLATFORMS = {
    "sjq-linux-x86_64.tar.gz":
        "manylinux_2_17_x86_64.manylinux2014_x86_64.musllinux_1_1_x86_64",
    "sjq-linux-aarch64.tar.gz":
        "manylinux_2_17_aarch64.manylinux2014_aarch64.musllinux_1_1_aarch64",
    "sjq-macos-universal.tar.gz":
        "macosx_11_0_x86_64.macosx_11_0_arm64.macosx_11_0_universal2",
    "sjq-windows-x86_64.zip": "win_amd64",
    "sjq-windows-arm64.zip": "win_arm64",
}

# Fixed timestamp: the same binary gives the same wheel.
EPOCH = (2020, 1, 1, 0, 0, 0)


def checksums(assets):
    sums = {}
    with open(os.path.join(assets, "SHA256SUMS")) as f:
        for line in f:
            digest, name = line.split()
            sums[name.lstrip("*")] = digest
    return sums


def extract_binary(path):
    """Returns (file name, bytes) of the sjq binary in a release archive."""
    if path.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if os.path.basename(n) == "sjq.exe":
                    return "sjq.exe", z.read(n)
    else:
        with tarfile.open(path) as t:
            for m in t.getmembers():
                if m.isfile() and os.path.basename(m.name) == "sjq":
                    return "sjq", t.extractfile(m).read()
    raise SystemExit(f"{path}: no sjq binary")


def absolute_links(readme, tag):
    """PyPI shows the README out of the repository: relative links (the
    benchmark images under docs/) point at the files of the release tag."""
    raw = f"https://raw.githubusercontent.com/{REPO}/{tag}/"
    blob = f"https://github.com/{REPO}/blob/{tag}/"

    def relative(url):
        return not re.match(r"[a-z][a-z0-9+.-]*:|#|/", url)

    def html(m):
        url = m.group(2)
        return f'{m.group(1)}="{raw + url if relative(url) else url}"'

    def markdown(m):
        url = m.group(2)
        if not relative(url):
            return m.group(0)
        return f"{m.group(1)}({(raw if m.group(1).startswith('!') else blob) + url})"

    readme = re.sub(r'\b(src|srcset)="([^"]+)"', html, readme)
    return re.sub(r"(!?\[[^\]]*\])\(([^)\s]+)\)", markdown, readme)


def metadata(version):
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        readme = absolute_links(f.read(), f"v{version}")
    headers = [
        "Metadata-Version: 2.4",
        f"Name: {NAME}",
        f"Version: {version}",
        f"Summary: {SUMMARY}",
        "Author: The simdjson authors",
        "License-Expression: Apache-2.0 OR MIT",
        "License-File: LICENSE",
        "License-File: LICENSE-MIT",
        "Project-URL: Homepage, https://simdjson.github.io/sjq/",
        "Project-URL: Source, https://github.com/simdjson/sjq",
        "Project-URL: Issues, https://github.com/simdjson/sjq/issues",
        "Keywords: json,jq,simdjson,cli",
        "Classifier: Environment :: Console",
        "Classifier: Programming Language :: C++",
        "Classifier: Topic :: Utilities",
        "Description-Content-Type: text/markdown",
    ]
    return "\n".join(headers) + "\n\n" + readme


def record_hash(data):
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
    return "sha256=" + digest.decode()


def build_wheel(version, platform, exe_name, exe, out):
    info = f"{DIST}-{version}.dist-info"
    files = [(f"{DIST}-{version}.data/scripts/{exe_name}", exe, True)]
    files.append((f"{info}/METADATA", metadata(version).encode(), False))
    wheel = ["Wheel-Version: 1.0", "Generator: sjq scripts/build_wheels.py",
             "Root-Is-Purelib: false"]
    wheel += [f"Tag: py3-none-{p}" for p in platform.split(".")]
    files.append((f"{info}/WHEEL", ("\n".join(wheel) + "\n").encode(), False))
    for lic in ("LICENSE", "LICENSE-MIT"):
        with open(os.path.join(ROOT, lic), "rb") as f:
            files.append((f"{info}/licenses/{lic}", f.read(), False))
    record = "".join(f"{n},{record_hash(d)},{len(d)}\n" for n, d, _ in files)
    record += f"{info}/RECORD,,\n"
    files.append((f"{info}/RECORD", record.encode(), False))

    path = os.path.join(out, f"{DIST}-{version}-py3-none-{platform}.whl")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data, executable in files:
            zi = zipfile.ZipInfo(name, EPOCH)
            mode = 0o755 if executable else 0o644
            zi.external_attr = (stat.S_IFREG | mode) << 16
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    return path


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    tag, assets = sys.argv[1], sys.argv[2]
    out = sys.argv[3] if len(sys.argv) > 3 else os.path.join(ROOT, "dist")
    version = tag.lstrip("v")
    os.makedirs(out, exist_ok=True)
    sums = checksums(assets)
    built = 0
    for asset, platform in PLATFORMS.items():
        path = os.path.join(assets, asset)
        if not os.path.exists(path):
            print(f"{asset}: not in the release yet, skipped")
            continue
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        if sums.get(asset) != digest:
            raise SystemExit(f"{asset}: SHA-256 does not match SHA256SUMS")
        exe_name, exe = extract_binary(path)
        print(build_wheel(version, platform, exe_name, exe, out))
        built += 1
    if not built:
        raise SystemExit("no binary found")


if __name__ == "__main__":
    main()
