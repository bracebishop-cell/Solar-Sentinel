"""Build a reproducible manual installation archive from tracked source files."""

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path("custom_components/solar_sentinel")


def release_tag():
    manifest = json.loads((ROOT / "manifest.json").read_text())
    version = manifest["version"]
    if manifest["domain"] != ROOT.name or not re.fullmatch(
        r"[0-9]+\.[0-9]+\.[0-9]+", version
    ):
        raise ValueError("Invalid Solar Sentinel manifest or stable version")
    return "v" + version


def build(tag, output=Path(".")):
    if tag != release_tag():
        raise ValueError("Integration manifest does not match release tag")
    card = (ROOT / "www/solar-sentinel.js").read_text()
    if re.findall(r'id="ssVersion">([^<]+)<', card) != [tag]:
        raise ValueError("Dashboard version does not match release tag")
    paths = (
        subprocess.check_output(["git", "ls-files", "-z", "--", ROOT], text=True)
        .rstrip("\0")
        .split("\0")
    )
    required = {
        "manifest.json",
        "__init__.py",
        "config_flow.py",
        "sensor.py",
        "model.py",
        "learning.py",
        "monte.py",
        "mc_learning.py",
        "mc_control.py",
        "visuals.py",
        "www/solar-sentinel.js",
        "services.yaml",
        "strings.json",
        "translations/en.json",
    }
    missing = {str(ROOT / item) for item in required} - set(paths)
    if missing:
        raise ValueError(f"Missing package files: {sorted(missing)}")
    target = output / f"Solar-Sentinel-{tag}.zip"
    with zipfile.ZipFile(target, "w") as archive:
        for name in sorted(paths):
            path = Path(name)
            if (
                path.is_symlink()
                or not path.is_relative_to(ROOT)
                or path.suffix in (".pyc", ".pyo")
            ):
                raise ValueError(f"Unexpected package entry {name}")
            data = path.read_bytes()
            if path.suffix == ".py":
                compile(data, name, "exec")
            if path.suffix == ".json":
                json.loads(data)
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() or archive.namelist() != sorted(paths):
            raise ValueError("Invalid installation archive")
        for name in paths:
            if archive.read(name) != Path(name).read_bytes():
                raise ValueError(f"Archive content mismatch {name}")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    Path(f"{target}.sha256").write_text(f"{digest}  {target.name}\n")
    print(f"Verified {len(paths)} files in {target} ({digest})")


if __name__ == "__main__":
    if sys.argv[1:] == ["--tag"]:
        print(release_tag())
    elif len(sys.argv) == 2:
        # Publication uses a clean checkout of the requested commit.
        subprocess.run(["git", "diff", "--quiet", "--", str(ROOT)], check=True)
        build(sys.argv[1])
    else:
        sys.exit("Usage: python tools/build_release.py --tag | vMAJOR.MINOR.PATCH")
