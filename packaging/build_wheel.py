"""Zero-dependency, offline-reproducible PEP 427 wheel builder using Python 3.12 stdlib only."""

from __future__ import annotations

import base64
import hashlib
import sys
import tomllib
import zipfile
from pathlib import Path


def _record_line(arcname: str, data: bytes) -> str:
    digest = hashlib.sha256(data).digest()
    b64 = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return f"{arcname},sha256={b64},{len(data)}"


def build_wheel(repo_root: Path, output_dir: Path) -> Path:
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    proj = pyproject["project"]
    dist_name = str(proj["name"]).replace("-", "_")
    version = str(proj["version"])
    requires_python = str(proj.get("requires-python", ">=3.12"))
    summary = str(proj.get("description", ""))
    dependencies = [str(d) for d in proj.get("dependencies", [])]
    scripts = dict(proj.get("scripts", {}))

    output_dir.mkdir(parents=True, exist_ok=True)
    wheel_name = f"{dist_name}-{version}-py3-none-any.whl"
    wheel_path = output_dir / wheel_name
    dist_info = f"{dist_name}-{version}.dist-info"

    src_pkg = repo_root / "src" / "sports_shorts"
    if not src_pkg.is_dir():
        raise FileNotFoundError(f"Package directory not found: {src_pkg}")

    records: list[str] = []
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Add all source .py files and bundled preset JSON assets deterministically
        for file_path in sorted(src_pkg.rglob("*")):
            if not file_path.is_file():
                continue
            if "__pycache__" in file_path.parts or file_path.suffix in {".pyc", ".pyo"}:
                continue
            if file_path.suffix not in {".py", ".json"}:
                continue
            arcname = file_path.relative_to(repo_root / "src").as_posix()
            data = file_path.read_bytes()
            zf.writestr(arcname, data)
            records.append(_record_line(arcname, data))

        # 2. METADATA
        meta_lines = [
            "Metadata-Version: 2.1",
            f"Name: {proj['name']}",
            f"Version: {version}",
            f"Summary: {summary}",
            f"Requires-Python: {requires_python}",
        ]
        for dep in dependencies:
            meta_lines.append(f"Requires-Dist: {dep}")
        meta_bytes = ("\n".join(meta_lines) + "\n").encode("utf-8")
        meta_arc = f"{dist_info}/METADATA"
        zf.writestr(meta_arc, meta_bytes)
        records.append(_record_line(meta_arc, meta_bytes))

        # 3. WHEEL
        wheel_meta = (
            "Wheel-Version: 1.0\n"
            "Generator: sports-shorts-stdlib-builder 1.0\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ).encode("utf-8")
        wheel_arc = f"{dist_info}/WHEEL"
        zf.writestr(wheel_arc, wheel_meta)
        records.append(_record_line(wheel_arc, wheel_meta))

        # 4. entry_points.txt
        if scripts:
            ep_lines = ["[console_scripts]"] + [f"{k} = {v}" for k, v in scripts.items()]
            ep_bytes = ("\n".join(ep_lines) + "\n").encode("utf-8")
            ep_arc = f"{dist_info}/entry_points.txt"
            zf.writestr(ep_arc, ep_bytes)
            records.append(_record_line(ep_arc, ep_bytes))

        # 5. RECORD (PEP 427 requires empty hash for RECORD itself)
        rec_arc = f"{dist_info}/RECORD"
        records.append(f"{rec_arc},,")
        zf.writestr(rec_arc, ("\n".join(records) + "\n").encode("utf-8"))

    return wheel_path


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    out_dir = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (repo_root / "dist" / "wheelhouse")
    built = build_wheel(repo_root, out_dir)
    print(built)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
