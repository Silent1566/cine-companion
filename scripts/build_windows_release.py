"""Build a new local Windows release without syncing or reusing generated assets."""

import argparse
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# Review new runtime modules here before shipping them. No recursive app copy.
MODULES = {
    "": "auth config diagnostics main",
    "api/": "rest_cine rest_film rest_config rest_local_ai rest_mcp rest_memories rest_personas rest_plugins rest_watch ws_session",
    "avatar/": "assets director",
    "chat/": "orchestrator",
    "cine/": "adapters film_types film_store film_sources film_intent recommender",
    "db/": "backup database",
    "llm/": "capabilities openai_client router",
    "local_ai/": "catalog film hardware manager voice_runtime trials",
    "mcp/": "client manager models store",
    "memory/": "consolidator growth store tokenizer",
    "plugins/": "manager models",
    "schemas/": "common",
    "voice/": "base providers",
    "watch/": "models proactive session spoiler_guard vision local_ocr buddy film",
}
MIGRATIONS = ("001_initial", "002_media_source_ref", "003_builtin_companions",
              "004_mcp_servers", "005_watch_rooms", "006_plugins_and_local_models", "007_film_notes")
RUNTIME_FILES = [
    "scripts/windows.ps1", "docs/windows-operations.md", "backend/pyproject.toml", "backend/uv.lock",
    "docs/integration/film-starter.json", "docs/integration/film-knowledge.md",
    *(f"backend/app/{package}{name}.py" for package, names in MODULES.items()
      for name in ["__init__", *names.split()]),
    *(f"backend/app/db/migrations/{name}.sql" for name in MIGRATIONS),
]


def _local(path: Path) -> Path:
    if path.resolve(strict=True) != path:
        raise ValueError(f"Links cannot be packaged: {path}")
    return path


def _copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_local(source), destination)


def _vite(root: Path, output: Path) -> None:
    frontend = _local(root / "frontend")
    vite = frontend / "node_modules/vite/bin/vite.js"
    if not vite.is_file():
        raise FileNotFoundError("Prepare frontend/node_modules first")
    # Node resolves packages from the ancestor frontend/node_modules. Vite gets
    # its own root, config runner and output, with no .env, public or old assets.
    with tempfile.TemporaryDirectory(prefix=".windows-stage-", dir=frontend) as folder:
        work = Path(folder) / "frontend"
        for name in ("index.html", "package.json", "tsconfig.json", "vite.config.ts"):
            _copy(frontend / name, work / name)
        for subdir in ("", "api", "avatar", "avatar/portraits", "components", "pages", "stores", "voice", "watch"):
            for path in _local(frontend / "src" / subdir).iterdir():
                if re.fullmatch(r"[a-zA-Z0-9_-]+[.](?:tsx?|css)", path.name) and path.is_file():
                    _copy(path, work / path.relative_to(frontend))
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if key in os.environ}
        subprocess.run(["node", vite, "build", "--configLoader", "runner", "--outDir", output],
                       cwd=work, env=env, check=True)


def build(root: Path, name: str, frontend_builder=_vite) -> Path:
    if not re.fullmatch(r"Release(?:-[A-Za-z0-9_-]+)?", name):
        raise ValueError("Use Release or Release-<label>, not a path")
    releases = root / ".windows-release"
    releases.mkdir(exist_ok=True)
    result = _local(releases) / name
    if os.path.lexists(result):
        raise FileExistsError(f"Release already exists: {result}")
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=releases) as folder:
        stage = Path(folder)
        package = stage / "package"
        for filename in RUNTIME_FILES:
            _copy(root / filename, package / filename)
        assets = stage / "dist"
        frontend_builder(root, assets)
        for path in _local(assets).rglob("*"):
            relative = path.relative_to(assets)
            if _local(path).is_dir() and relative.as_posix() == "assets":
                continue
            if not re.fullmatch(r"index[.]html|assets/[A-Za-z0-9_-]+-[A-Za-z0-9_-]+[.](js|css)", relative.as_posix()):
                raise ValueError(f"Unexpected asset: {relative}")
            _copy(path, package / "backend/static" / relative)
        static = package / "backend/static"
        if not (static / "index.html").is_file() or not any(static.glob("assets/*.js")):
            raise ValueError("Incomplete frontend build")
        package.rename(result)  # Windows rename refuses an existing destination
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="Release")
    print(build(Path(__file__).resolve().parents[1], parser.parse_args().name))
