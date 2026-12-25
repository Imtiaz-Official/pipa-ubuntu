#!/usr/bin/env python3
"""Generate ota-manifest.json for pipa-ota-update from staged .deb release assets."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
from pathlib import Path


DEB_RE = re.compile(r"^([^_]+)_([^_]+)_([^_]+)\.deb$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def query_deb_meta(deb_path: Path) -> dict[str, object] | None:
    try:
        out = subprocess.check_output(
            ["dpkg-deb", "-f", str(deb_path), "Package", "Version", "Architecture"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        fields: dict[str, str] = {}
        for line in out.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                fields[k.strip()] = v.strip()
        name = fields.get("Package", "")
        version = fields.get("Version", "")
        arch = fields.get("Architecture", "")
        if not (name and version and arch):
            raise ValueError("incomplete dpkg-deb metadata")
        return {
            "filename": deb_path.name,
            "name": name,
            "version": version,
            "arch": arch,
            "sha256": sha256_file(deb_path),
            "size": deb_path.stat().st_size,
        }
    except Exception:
        m = DEB_RE.match(deb_path.name)
        if not m:
            return None
        name, version, arch = m.groups()
        return {
            "filename": deb_path.name,
            "name": name,
            "version": version,
            "arch": arch,
            "sha256": sha256_file(deb_path),
            "size": deb_path.stat().st_size,
        }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--ubuntu-version", default="26.04")
    ap.add_argument("--builder-sha", default="")
    ap.add_argument("--pkg-sha", default="")
    ap.add_argument("--libcamera-sha", default="")
    ap.add_argument("--kernel-evr", default="")
    ap.add_argument("--libcamera-evr", default="")
    args = ap.parse_args()

    dist = Path(args.dist_dir)
    debs: list[dict[str, object]] = []
    for p in sorted(dist.glob("*.deb")):
        meta = query_deb_meta(p)
        if not meta:
            continue
        if meta.get("arch") not in ("arm64", "all"):
            continue
        if str(meta.get("name") or "") in ("pipa-dual-boot-studio", "pipa-dualboot-studio"):
            continue
        debs.append(meta)

    overlay_path = dist / "pipa-ota-overlay.tar.gz"
    overlay = None
    if overlay_path.is_file():
        overlay = {
            "filename": overlay_path.name,
            "sha256": sha256_file(overlay_path),
            "size": overlay_path.stat().st_size,
        }

    manifest = {
        "schema": 1,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tag": args.tag,
        "ubuntu_version": args.ubuntu_version,
        "builder_sha": args.builder_sha,
        "pkg_sha": args.pkg_sha,
        "libcamera_sha": args.libcamera_sha,
        "kernel_evr": args.kernel_evr,
        "libcamera_evr": args.libcamera_evr,
        "overlay": overlay,
        "debs": debs,
    }

    out_path = Path(args.out)
    out_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
