"""AC-5 与项目一致性：分层依赖、零第三方依赖、版本对齐。"""

from __future__ import annotations

import ast
import subprocess
import sys
import tomllib
from pathlib import Path

import audio_analyzer
from audio_analyzer.contracts import CONTRACT_VERSION, SCHEMA_VERSION

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "audio_analyzer"

LAYER_WHITELIST: dict[str, frozenset[str]] = {
    "contracts": frozenset({"contracts"}),
    "core": frozenset({"contracts", "core"}),
    "plugins": frozenset({"contracts", "plugins"}),
    "adapters": frozenset({"contracts", "core", "adapters"}),
}

THIRD_PARTY_MODULES = (
    "numpy",
    "librosa",
    "scipy",
    "pydantic",
    "click",
    "yaml",
    "soundfile",
    "numba",
    "matplotlib",
)


def _imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    result: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.extend((0, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            result.append((node.level or 0, node.module or ""))
    return result


def _layer_of(level: int, module: str) -> str | None:
    parts = module.split(".") if module else []
    if level > 0 and parts and parts[0] in LAYER_WHITELIST:
        return parts[0]
    if level == 0 and len(parts) > 1 and parts[0] == "audio_analyzer":
        return parts[1] if parts[1] in LAYER_WHITELIST else None
    return None


def test_layer_import_whitelist() -> None:
    for path in sorted(SRC.rglob("*.py")):
        relative = path.relative_to(SRC)
        current = relative.parts[0] if len(relative.parts) > 1 else "__root__"
        if current not in LAYER_WHITELIST:
            continue
        allowed = LAYER_WHITELIST[current]
        for level, module in _imports(path):
            imported = _layer_of(level, module)
            if imported is not None:
                assert imported in allowed, f"{relative} ({current}) must not import layer {imported!r}"


def test_contracts_import_only_stdlib() -> None:
    for path in sorted((SRC / "contracts").glob("*.py")):
        for level, module in _imports(path):
            if level > 0 or not module:
                continue
            top = module.split(".")[0]
            if top == "__future__":
                continue
            assert top in sys.stdlib_module_names, f"{path.name} imports non-stdlib module {top!r}"


def test_contracts_import_loads_no_third_party_modules() -> None:
    code = (
        "import sys\n"
        f"sys.path.insert(0, {str(SRC.parent)!r})\n"
        "import audio_analyzer.contracts\n"
        f"loaded = [n for n in {THIRD_PARTY_MODULES!r} if n in sys.modules]\n"
        "assert not loaded, loaded\n"
        "print(audio_analyzer.contracts.CONTRACT_VERSION)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "1"


def test_version_and_contract_constants() -> None:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        project = tomllib.load(handle)["project"]
    assert audio_analyzer.__version__ == project["version"] == "0.1.0"
    assert CONTRACT_VERSION == 1
    assert SCHEMA_VERSION == 1
