from __future__ import annotations

import argparse
import contextlib
import sys
import tempfile
import urllib.parse
import urllib.request
from importlib.resources import as_file, files as pkg_files
from pathlib import Path
from typing import Any

import toml
from platformdirs import user_config_dir, user_data_dir


def _download_atomic(url: str, dest_path: Path) -> None:
    """Download a URL to dest_path atomically (temp file + move)."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(delete=False, dir=str(dest_path.parent)) as tmp:
        tmp_path = Path(tmp.name)

    try:
        with urllib.request.urlopen(url) as resp, tmp_path.open("wb") as out:
            while True:
                data = resp.read(2**20)  # 1 MiB
                if not data:
                    break
                out.write(data)

        tmp_path.replace(dest_path)  # atomic on same filesystem
    except Exception:
        with contextlib.suppress(Exception):
            if tmp_path.exists():
                tmp_path.unlink()
        raise


def _load_packaged_config() -> dict[str, Any]:
    """Load packaged default config shipped with the package."""
    cfg: dict[str, Any] = {}
    try:
        traversable = pkg_files("digidat_db_interface") / "config.toml"
        with as_file(traversable) as cfg_path:
            if cfg_path.exists():
                # Use text mode for toml.load (expects str stream or path)
                with cfg_path.open("r", encoding="utf-8") as f:
                    cfg = toml.load(f)
                # Alternatively: cfg = toml.load(str(cfg_path))
    except FileNotFoundError:
        pass
    return cfg


def _write_user_config(db_abs_path: Path) -> Path:
    """Write/update user override config with the resolved DB path."""
    cfg_dir = Path(user_config_dir("digidat_db_interface"))
    cfg_dir.mkdir(parents=True, exist_ok=True)
    user_cfg_path = cfg_dir / "config.toml"

    cfg = _load_packaged_config()
    cfg.setdefault("database", {})
    cfg["database"]["default_path"] = str(db_abs_path)

    with user_cfg_path.open("w", encoding="utf-8") as f:
        toml.dump(cfg, f)

    return user_cfg_path


def install_database(url: str, dest: str | None = None) -> bool:
    """Download the DB, place it into a user data directory, and update user config."""
    try:
        if dest:
            dest_path = Path(dest).expanduser().resolve()
            dest_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            data_root = Path(user_data_dir("digidat_db_interface")) / "db"
            data_root.mkdir(parents=True, exist_ok=True)
            name = (
                Path(urllib.parse.urlparse(url).path).name
                or "DIGIdat_MetadataAndMeasurements.db"
            )
            if not name.endswith(".db"):
                name += ".db"
            dest_path = (data_root / name).resolve()

        if not dest_path.exists():
            print(f"Downloading database to: {dest_path}")
            _download_atomic(url, dest_path)
        else:
            print(f"Database already present at: {dest_path}")

        user_cfg_path = _write_user_config(dest_path)
        print(f"Updated user config: {user_cfg_path}")
        print("Setup complete.")
        return True
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return False


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `digidat-db-install`."""
    parser = argparse.ArgumentParser(
        description="Download DIGIdat DB and update config."
    )
    parser.add_argument(
        "--url", required=True, help="HTTPS URL to the SQLite database file."
    )
    parser.add_argument(
        "--dest", default=None, help="Optional absolute path to save the DB."
    )
    args = parser.parse_args(argv)

    ok = install_database(url=args.url, dest=args.dest)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
