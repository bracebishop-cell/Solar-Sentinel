"""Validate and build a deterministic manual installation ZIP from tracked files."""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import zipfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def build():
    root, = Path("custom_components").glob("*/manifest.json")
    root = root.parent
    manifest = json.loads((root / "manifest.json").read_text())
    hacs = json.loads(Path("hacs.json").read_text())
    version = manifest["version"]
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version), "Invalid stable version")
    require(manifest["domain"] == root.name and manifest["name"] == hacs["name"], "Project identity mismatch")
    require(hacs["render_readme"] and not hacs["content_in_root"] and hacs["homeassistant"], "Check hacs.json")
    require("@bracebishop-cell" in manifest["codeowners"], "Check code owners")
    notes = Path(f"releases/v{version}.md")
    require(notes.read_text().strip(), "Missing release notes")
    require(Path("LICENSE").read_text().startswith("MIT License"), "Check MIT licence")
    readme = Path("README.md").read_text()
    for link in re.findall(r'\]\(([^) #]+)', readme):
        if "://" not in link:
            require(Path(link).exists(), f"Missing README link {link}")
    for name in ("config_flow.py", "__init__.py", "translations/en.json"):
        require((root / name).is_file(), f"Missing {name}")
    for theme in ("", "dark_"):
        for kind in ("icon", "logo"):
            if theme and kind == "icon":
                continue  # The same square symbol works on both backgrounds.
            for scale in (1, 2):
                path = root / "brand" / (theme + kind + ("@2x" if scale == 2 else "") + ".png")
                png = path.read_bytes()
                require(png.startswith(b"\x89PNG\r\n\x1a\n") and png[-8:] == b"IEND\xaeB\x60\x82", path)
                w, h = struct.unpack(">II", png[16:24])
                if kind == "icon":
                    require(w == h == 256 * scale, path)
                else:
                    require(w > h and h == 128 * scale, path)
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", root], text=True)
    files = [Path(s) for s in tracked.split("\0") if s]
    for p in root.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
            require(p in files, f"Untracked runtime file {p}")
    files.extend(map(Path, ["LICENSE", "README.md", "docs/setup.md", "docs/troubleshooting.md", "docs/updates.md"]))
    files.append(notes)
    out = Path("dist")
    out.mkdir(exist_ok=True)
    target = out / (manifest["name"].replace(" ", "-") + f"-v{version}.zip")
    with zipfile.ZipFile(target, "w") as z:
        for p in sorted(files):
            require(p.is_file() and not p.is_symlink() and not any(x.startswith(".") for x in p.parts), p)
            require(p.suffix in {".py", ".json", ".yaml", ".js", ".css", ".html", ".png", ".svg", ".md"} or p.name == "LICENSE", p)
            data = p.read_bytes()
            if p.suffix == ".py":
                compile(data, str(p), "exec")
            if p.suffix == ".json":
                json.loads(data)
            info = zipfile.ZipInfo(p.as_posix())
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(target) as z:
        require(z.testzip() is None, "Corrupt ZIP")
        for p in files:
            require(z.read(p.as_posix()) == p.read_bytes(), p)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    Path(str(target) + ".sha256").write_text(f"{digest}  {target.name}\n")
    print(f"Verified {target} ({len(files)} files)")


if __name__ == "__main__":
    build()
