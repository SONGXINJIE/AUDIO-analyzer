"""CLI 适配器集成测试。"""

from __future__ import annotations

import csv
import importlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import av
import click
import numpy as np
import pytest
import soundfile as sf
from click.testing import CliRunner, Result
from pytest_mock import MockerFixture

from audio_analyzer.adapters.cli.main import create_cli
from audio_analyzer.composition import cli
from audio_analyzer.plugins import RmsExtractor, WavCodec

ROOT = Path(__file__).resolve().parents[2]
TEST_AUDIO = ROOT / "test_audio.wav"


def _write_m4a(path: Path, *, sample_rate: int = 8000) -> None:
    times = np.arange(sample_rate, dtype=np.float32) / sample_rate
    samples = (0.5 * np.sin(2.0 * np.pi * 440.0 * times)).reshape(1, -1)
    with av.open(str(path), mode="w", format="mp4") as container:
        stream = container.add_stream("aac", rate=sample_rate)
        stream.layout = "mono"
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(samples), format="fltp", layout="mono")
        frame.sample_rate = sample_rate
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _invoke(runner: CliRunner, *args: str) -> Result:
    return runner.invoke(cli, ["analyze", *args])


def _output(result: Result) -> str:
    return f"{result.output}{result.stderr or ''}"


def test_cli_json_output() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--format",
        "json",
        "--plugin",
        "rms",
        "--plugin",
        "peak",
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["source"] == str(TEST_AUDIO)
    assert set(payload["features"]) == {"peak", "rms"}
    assert payload["features"]["peak"]["value"] == pytest.approx(1.0)
    assert payload["warnings"] == []


def test_cli_timeout_uses_isolated_execution() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--plugin",
        "rms",
        "--timeout",
        "60",
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["features"]["rms"]["status"] == "ok"
    assert payload["warnings"] == []


def test_cli_markdown_output() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--format", "markdown")
    assert result.exit_code == 0, _output(result)
    assert "# Analysis:" in result.output
    assert "| spectral_centroid |" in result.output


def test_cli_runs_all_features_by_default() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO))
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert set(payload["features"]) == {
        "bandwidth",
        "crest_factor",
        "flatness",
        "peak",
        "rms",
        "rolloff",
        "spectral_centroid",
        "zcr",
    }


def test_cli_no_normalize_changes_peak() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--no-normalize", "--plugin", "peak")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["features"]["peak"]["value"] == pytest.approx(0.5, abs=1e-3)


def test_cli_target_sr() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--target-sr", "8000", "--plugin", "spectral_centroid")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert 0.0 < payload["features"]["spectral_centroid"]["value"] < 4000.0


def test_cli_cache_writes_and_reuses_entries(tmp_path: Path) -> None:
    runner = CliRunner()
    args = ("--cache", "--cache-dir", str(tmp_path), "--plugin", "rms", "--plugin", "peak")
    first = _invoke(runner, str(TEST_AUDIO), *args)
    second = _invoke(runner, str(TEST_AUDIO), *args)
    assert first.exit_code == 0, _output(first)
    assert second.exit_code == 0, _output(second)
    assert len(list(tmp_path.glob("*.json"))) == 2


def test_cli_result_cache_skips_decode(tmp_path: Path, mocker: MockerFixture) -> None:
    spy = mocker.spy(WavCodec, "decode")
    runner = CliRunner()
    args = ("--cache", "--cache-dir", str(tmp_path), "--plugin", "rms")
    first = _invoke(runner, str(TEST_AUDIO), *args)
    assert first.exit_code == 0, _output(first)
    assert spy.call_count == 1

    second = _invoke(runner, str(TEST_AUDIO), *args)
    assert second.exit_code == 0, _output(second)
    assert spy.call_count == 1
    payload = json.loads(second.output)
    assert payload["source"] == str(TEST_AUDIO)
    assert payload["timings"]["result_cache_hit"] == 1.0
    assert payload["timings"]["decode"] == 0.0
    assert payload["timings"]["preprocess"] == 0.0
    assert payload["features"] == json.loads(first.output)["features"]
    assert len(list((tmp_path / "results").glob("*.json"))) == 1


def test_cli_result_cache_misses_when_plugins_change(tmp_path: Path, mocker: MockerFixture) -> None:
    spy = mocker.spy(WavCodec, "decode")
    runner = CliRunner()
    base = ("--cache", "--cache-dir", str(tmp_path))
    assert _invoke(runner, str(TEST_AUDIO), *base, "--plugin", "rms").exit_code == 0
    assert _invoke(runner, str(TEST_AUDIO), *base, "--plugin", "rms", "--plugin", "peak").exit_code == 0
    assert spy.call_count == 2


def test_cli_reports_stage_timings() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    timings = json.loads(result.output)["timings"]
    for name in ("decode", "preprocess", "analysis", "wall"):
        assert timings[name] >= 0.0


def test_cli_profile_feature_params(tmp_path: Path) -> None:
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    (config_dir / "default.yaml").write_text("profile: default\n", encoding="utf-8")
    (config_dir / "custom.yaml").write_text(
        "\n".join(
            [
                "inherit: default.yaml",
                "profile: custom",
                "plugins:",
                "  enabled: [mfcc, chroma, spectral_contrast]",
                "  params:",
                "    spectral:",
                "      n_fft: 1024",
                "      hop_length: 256",
                "    mfcc:",
                "      n_mels: 20",
                "      n_mfcc: 5",
                "    chroma:",
                "      fmin_hz: 100",
                "      fmax_hz: 2000",
                "      tuning_hz: 432",
                "    spectral_contrast:",
                "      bands: 4",
                "      fmin_hz: 100",
                "      quantile: 0.05",
                "",
            ]
        ),
        encoding="utf-8",
    )
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "custom",
        "--config-dir",
        str(config_dir),
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert len(payload["features"]["mfcc"]["value"]) == 5
    assert payload["features"]["mfcc"]["diagnostics"]["n_mels"] == "20"
    assert payload["features"]["mfcc"]["diagnostics"]["n_fft"] == "1024"
    assert len(payload["features"]["spectral_contrast"]["value"]) == 4
    assert payload["features"]["chroma"]["diagnostics"]["tuning_hz"] == "432"


def test_cli_profile_invalid_feature_params_exits_2(tmp_path: Path) -> None:
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    (config_dir / "default.yaml").write_text("profile: default\n", encoding="utf-8")
    (config_dir / "bad.yaml").write_text(
        "\n".join(
            [
                "inherit: default.yaml",
                "profile: bad",
                "plugins:",
                "  enabled: [mfcc]",
                "  params:",
                "    mfcc:",
                "      n_mels: 10",
                "      n_mfcc: 50",
                "",
            ]
        ),
        encoding="utf-8",
    )
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "bad",
        "--config-dir",
        str(config_dir),
    )
    assert result.exit_code == 2
    assert "invalid plugin params" in _output(result)


def test_cli_profile_params_change_result_cache_key(tmp_path: Path, mocker: MockerFixture) -> None:
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    (config_dir / "default.yaml").write_text("profile: default\n", encoding="utf-8")
    for name, n_mfcc in (("five", 5), ("seven", 7)):
        (config_dir / f"{name}.yaml").write_text(
            "\n".join(
                [
                    "inherit: default.yaml",
                    f"profile: {name}",
                    "plugins:",
                    "  enabled: [mfcc]",
                    "  params:",
                    "    mfcc:",
                    f"      n_mfcc: {n_mfcc}",
                    "",
                ]
            ),
            encoding="utf-8",
        )
    spy = mocker.spy(WavCodec, "decode")
    runner = CliRunner()
    cache = ("--cache", "--cache-dir", str(tmp_path / "cache"))
    assert _invoke(runner, str(TEST_AUDIO), *cache, "--profile", "five", "--config-dir", str(config_dir)).exit_code == 0
    assert (
        _invoke(runner, str(TEST_AUDIO), *cache, "--profile", "seven", "--config-dir", str(config_dir)).exit_code == 0
    )
    assert spy.call_count == 2


def test_cli_spectral_profile_outputs_vector_features() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "spectral",
        "--config-dir",
        str(ROOT / "configs"),
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert len(payload["features"]) == 21
    assert len(payload["features"]["spectral_contrast"]["value"]) == 7
    assert len(payload["features"]["mfcc"]["value"]) == 13
    assert len(payload["features"]["chroma"]["value"]) == 12
    assert len(payload["features"]["octave_bands"]["value"]) == 10
    assert payload["warnings"] == []


def test_cli_decodes_m4a_via_av_codec(tmp_path: Path) -> None:
    path = tmp_path / "tone.m4a"
    _write_m4a(path)
    result = _invoke(CliRunner(), str(path), "--plugin", "rms", "--format", "json")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["source"] == str(path)
    assert payload["features"]["rms"]["status"] == "ok"
    assert payload["warnings"] == []


def test_cli_directory_scan_includes_m4a(tmp_path: Path) -> None:
    _write_m4a(tmp_path / "tone.m4a")
    result = _invoke(CliRunner(), str(tmp_path), "--plugin", "rms", "--format", "json")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["source"].endswith(".m4a")
    assert payload["features"]["rms"]["status"] == "ok"


def test_cli_profile_default() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "default",
        "--config-dir",
        str(ROOT / "configs"),
        "--plugin",
        "rms",
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["profile"] == "default"
    assert set(payload["features"]) == {"rms"}


def test_cli_profile_fast_disables_resampling_and_uses_cache(tmp_path: Path) -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "fast",
        "--config-dir",
        str(ROOT / "configs"),
        "--cache-dir",
        str(tmp_path),
        "--plugin",
        "rms",
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["profile"] == "fast"
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_cli_no_cache_overrides_profile(tmp_path: Path) -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "fast",
        "--config-dir",
        str(ROOT / "configs"),
        "--cache-dir",
        str(tmp_path),
        "--no-cache",
        "--plugin",
        "rms",
    )
    assert result.exit_code == 0, _output(result)
    assert len(list(tmp_path.glob("*.json"))) == 0


def test_cli_profile_test_is_deterministic() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "test",
        "--config-dir",
        str(ROOT / "configs"),
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["profile"] == "test"
    assert set(payload["features"]) == {
        "bandwidth",
        "crest_factor",
        "flatness",
        "peak",
        "rms",
        "rolloff",
        "spectral_centroid",
        "zcr",
    }


def test_cli_profile_missing_exits_2() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "missing",
        "--config-dir",
        str(ROOT / "configs"),
    )
    assert result.exit_code == 2
    assert "profile not found" in _output(result)


def test_cli_custom_profile(tmp_path: Path) -> None:
    (tmp_path / "custom.yaml").write_text(
        """
profile: custom
audio:
  target_sr: 8000
  mono: true
preprocess:
  steps: [mono, resample, normalize]
plugins:
  enabled: [rms]
cache:
  enabled: false
router:
  max_workers: 1
""",
        encoding="utf-8",
    )
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "custom",
        "--config-dir",
        str(tmp_path),
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["profile"] == "custom"
    assert set(payload["features"]) == {"rms"}


def test_cli_profile_override_target_sr_and_normalize() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "default",
        "--config-dir",
        str(ROOT / "configs"),
        "--target-sr",
        "8000",
        "--no-normalize",
        "--plugin",
        "peak",
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["profile"] == "default"
    assert payload["features"]["peak"]["value"] == pytest.approx(0.5, abs=1e-3)


def test_cli_invalid_profile_name_exits_2() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "../evil",
        "--config-dir",
        str(ROOT / "configs"),
    )
    assert result.exit_code == 2
    assert "invalid profile name" in _output(result)


def test_cli_flac_input(tmp_path: Path) -> None:
    data, sample_rate = sf.read(TEST_AUDIO, dtype="float64")
    flac_path = tmp_path / "audio.flac"
    sf.write(flac_path, data, sample_rate, format="FLAC", subtype="PCM_16")
    result = _invoke(CliRunner(), str(flac_path), "--plugin", "rms", "--plugin", "peak")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["source"] == str(flac_path)
    assert set(payload["features"]) == {"peak", "rms"}
    assert np.isfinite(payload["features"]["rms"]["value"])


def test_cli_mp3_input(tmp_path: Path) -> None:
    data, sample_rate = sf.read(TEST_AUDIO, dtype="float64")
    mp3_path = tmp_path / "audio.mp3"
    sf.write(mp3_path, data, sample_rate, format="MP3", subtype="MPEG_LAYER_III")
    result = _invoke(CliRunner(), str(mp3_path), "--plugin", "rms", "--plugin", "peak")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.output)
    assert payload["source"] == str(mp3_path)
    assert set(payload["features"]) == {"peak", "rms"}
    assert np.isfinite(payload["features"]["rms"]["value"])


def test_cli_missing_file_exits_2(tmp_path: Path) -> None:
    result = _invoke(CliRunner(), str(tmp_path / "missing.wav"))
    assert result.exit_code == 2
    assert "cannot read" in _output(result)


def test_cli_unknown_plugin_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "missing")
    assert result.exit_code == 2
    assert "unknown plugin" in _output(result)


def test_cli_non_feature_plugin_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "json_reporter")
    assert result.exit_code == 2
    assert "not a feature extractor" in _output(result)


def test_cli_corrupt_file_exits_2(tmp_path: Path) -> None:
    path = tmp_path / "broken.wav"
    path.write_bytes(b"not a wav file")
    result = _invoke(CliRunner(), str(path))
    assert result.exit_code == 2
    assert "cannot inspect" in _output(result)


def test_cli_unsupported_suffix_exits_2(tmp_path: Path) -> None:
    path = tmp_path / "audio.wma"
    path.write_bytes(b"not audio")
    result = _invoke(CliRunner(), str(path))
    assert result.exit_code == 2
    assert "no codec supports suffix" in _output(result)


def test_cli_invalid_format_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--format", "xml")
    assert result.exit_code == 2


def test_cli_invalid_max_workers_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--max-workers", "0")
    assert result.exit_code == 2


def test_cli_invalid_cache_ttl_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--cache-ttl", "0")
    assert result.exit_code == 2


def test_cli_max_bytes_override_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms", "--max-bytes", "1")
    assert result.exit_code == 2
    assert "max_bytes" in _output(result)


def test_cli_max_duration_override_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms", "--max-duration", "0.0001")
    assert result.exit_code == 2
    assert "max_duration_s" in _output(result)


def test_cli_max_decoded_bytes_override_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms", "--max-decoded-bytes", "1")
    assert result.exit_code == 2
    assert "max_decoded_bytes" in _output(result)


def test_cli_profile_decode_limits_are_applied(tmp_path: Path) -> None:
    (tmp_path / "tiny.yaml").write_text("profile: tiny\ndecode:\n  max_bytes: 1\n", encoding="utf-8")
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "tiny",
        "--config-dir",
        str(tmp_path),
        "--plugin",
        "rms",
    )
    assert result.exit_code == 2
    assert "max_bytes" in _output(result)


def test_cli_max_bytes_overrides_profile(tmp_path: Path) -> None:
    (tmp_path / "tiny.yaml").write_text("profile: tiny\ndecode:\n  max_bytes: 1\n", encoding="utf-8")
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "tiny",
        "--config-dir",
        str(tmp_path),
        "--plugin",
        "rms",
        "--max-bytes",
        str(1024 * 1024),
    )
    assert result.exit_code == 0, _output(result)
    assert set(json.loads(result.stdout)["features"]) == {"rms"}


def test_cli_help() -> None:
    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "analyze" in result.output


def test_cli_missing_reporter_exits_2() -> None:
    partial_cli = create_cli(lambda: (WavCodec(), RmsExtractor()))
    result = CliRunner().invoke(partial_cli, ["analyze", str(TEST_AUDIO), "--plugin", "rms"])
    assert result.exit_code == 2
    assert "no reporter registered" in _output(result)


@pytest.mark.parametrize(
    ("error", "expected_code", "expected_message"),
    [
        (KeyboardInterrupt(), 130, "interrupted"),
        (MemoryError(), 1, "out of memory"),
        (RuntimeError("boom"), 1, "boom"),
    ],
)
def test_cli_maps_execution_failures(
    mocker: MockerFixture,
    error: BaseException,
    expected_code: int,
    expected_message: str,
) -> None:
    mocker.patch("audio_analyzer.adapters.cli.main._run_analysis", side_effect=error)
    result = _invoke(CliRunner(), str(TEST_AUDIO))
    assert result.exit_code == expected_code
    assert expected_message in _output(result)


def test_cli_propagates_click_exit(mocker: MockerFixture) -> None:
    mocker.patch("audio_analyzer.adapters.cli.main._run_analysis", side_effect=click.exceptions.Exit(7))
    result = _invoke(CliRunner(), str(TEST_AUDIO))
    assert result.exit_code == 7


def test_cli_truncates_long_error_messages(mocker: MockerFixture) -> None:
    mocker.patch("audio_analyzer.adapters.cli.main._run_analysis", side_effect=RuntimeError("x" * 500))
    result = _invoke(CliRunner(), str(TEST_AUDIO))
    assert result.exit_code == 1
    assert "x" * 200 in _output(result)
    assert "x" * 201 not in _output(result)


def test_cli_version() -> None:
    result = CliRunner().invoke(cli, ["--version"])
    assert result.exit_code == 0
    assert "0.1.0" in result.output


def test_module_entrypoint_version() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "audio_analyzer", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
    assert "0.1.0" in completed.stdout


def test_cli_package_exports_create_cli() -> None:
    module = importlib.import_module("audio_analyzer.adapters.cli")
    assert callable(module.create_cli)
    composition = importlib.import_module("audio_analyzer.composition")
    assert callable(composition.main)


def test_composition_main_invokes_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    composition = importlib.import_module("audio_analyzer.composition")
    calls: list[str] = []

    def _fake_cli() -> None:
        calls.append("called")

    monkeypatch.setattr(composition, "cli", _fake_cli)
    composition.main()
    assert calls == ["called"]


def test_cli_keyboard_interrupt_exits_130(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_main = importlib.import_module("audio_analyzer.adapters.cli.main")

    def _interrupt(options: object, plugin_source: object, plugin_factory: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_main, "_run_analysis", _interrupt)
    result = CliRunner().invoke(cli, ["analyze", str(TEST_AUDIO)])
    assert result.exit_code == 130


def test_cli_memory_error_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_main = importlib.import_module("audio_analyzer.adapters.cli.main")

    def _memory_error(options: object, plugin_source: object, plugin_factory: object) -> None:
        raise MemoryError

    monkeypatch.setattr(cli_main, "_run_analysis", _memory_error)
    result = CliRunner().invoke(cli, ["analyze", str(TEST_AUDIO)])
    assert result.exit_code == 1


def test_cli_unexpected_error_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_main = importlib.import_module("audio_analyzer.adapters.cli.main")

    def _unexpected(options: object, plugin_source: object, plugin_factory: object) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(cli_main, "_run_analysis", _unexpected)
    result = CliRunner().invoke(cli, ["analyze", str(TEST_AUDIO)])
    assert result.exit_code == 1
    assert "boom" in _output(result)


def test_cli_batch_json_outputs_array(tmp_path: Path) -> None:
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert isinstance(payload, list)
    assert [item["source"] for item in payload] == [str(TEST_AUDIO), str(second)]
    assert all(set(item["features"]) == {"rms"} for item in payload)


def test_cli_batch_markdown_is_separated(tmp_path: Path) -> None:
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--format", "markdown", "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    assert result.stdout.count("# Analysis:") == 2
    assert "---" in result.stdout


def test_cli_single_output_file(tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms", "--output", str(target))
    assert result.exit_code == 0, _output(result)
    assert result.stdout == ""
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert set(payload["features"]) == {"rms"}


def test_cli_batch_output_file_is_array(tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--plugin", "rms", "--output", str(target))
    assert result.exit_code == 0, _output(result)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert isinstance(payload, list)
    assert len(payload) == 2


def test_cli_batch_parallel_preserves_order(tmp_path: Path) -> None:
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--plugin", "rms", "--jobs", "2")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert [item["source"] for item in payload] == [str(TEST_AUDIO), str(second)]


def test_cli_batch_parallel_isolates_input_errors(tmp_path: Path) -> None:
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not audio")
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(broken), str(second), "--plugin", "rms", "--jobs", "2")
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert [item["source"] for item in payload] == [str(second)]
    assert "cannot inspect" in _output(result)


def test_cli_invalid_jobs_exits_2() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--jobs", "0")
    assert result.exit_code == 2


def test_cli_batch_continues_after_decode_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not audio")
    result = _invoke(CliRunner(), str(broken), str(TEST_AUDIO), "--plugin", "rms")
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert isinstance(payload, list)
    assert [item["source"] for item in payload] == [str(TEST_AUDIO)]
    assert "cannot inspect" in _output(result)


def test_cli_batch_continues_after_unsupported_suffix(tmp_path: Path) -> None:
    unsupported = tmp_path / "audio.wma"
    unsupported.write_bytes(b"not audio")
    result = _invoke(CliRunner(), str(unsupported), str(TEST_AUDIO), "--plugin", "rms")
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert isinstance(payload, list)
    assert [item["source"] for item in payload] == [str(TEST_AUDIO)]
    assert "no codec supports suffix" in _output(result)


def test_cli_batch_all_failed_does_not_write_output(tmp_path: Path) -> None:
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not audio")
    target = tmp_path / "report.json"
    result = _invoke(CliRunner(), str(broken), "--plugin", "rms", "--output", str(target))
    assert result.exit_code == 2
    assert not target.exists()
    assert "cannot inspect" in _output(result)


def test_cli_output_write_failure_exits_2(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "report.json"
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms", "--output", str(target))
    assert result.exit_code == 2
    assert "cannot write output file" in _output(result)


def test_cli_requires_at_least_one_path() -> None:
    result = _invoke(CliRunner())
    assert result.exit_code == 2


def test_cli_directory_scan_failure_exits_2(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch.object(Path, "rglob", side_effect=OSError("denied"))
    result = _invoke(CliRunner(), str(tmp_path), "--plugin", "rms")
    assert result.exit_code == 2
    assert "cannot scan directory" in _output(result)


def test_cli_empty_directory_exits_2(tmp_path: Path) -> None:
    result = _invoke(CliRunner(), str(tmp_path), "--plugin", "rms")
    assert result.exit_code == 2
    assert "no supported audio files" in _output(result)


def test_cli_directory_input_is_recursive(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    nested = corpus / "nested"
    nested.mkdir(parents=True)
    shutil.copyfile(TEST_AUDIO, corpus / "a.wav")
    shutil.copyfile(TEST_AUDIO, nested / "b.wav")
    (corpus / "notes.txt").write_text("ignored", encoding="utf-8")

    result = _invoke(CliRunner(), str(corpus), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert isinstance(payload, list)
    assert [Path(item["source"]).name for item in payload] == ["a.wav", "b.wav"]


def test_cli_directory_with_single_file_outputs_object(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    shutil.copyfile(TEST_AUDIO, corpus / "only.wav")

    result = _invoke(CliRunner(), str(corpus), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert isinstance(payload, dict)
    assert Path(payload["source"]).name == "only.wav"


def test_cli_directory_and_explicit_file_are_deduplicated(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    audio = corpus / "a.wav"
    shutil.copyfile(TEST_AUDIO, audio)

    result = _invoke(CliRunner(), str(corpus), str(audio), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert isinstance(payload, dict)
    assert Path(payload["source"]).name == "a.wav"


def test_cli_ndjson_stdout_one_line_per_result(tmp_path: Path) -> None:
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--format", "ndjson", "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    assert [json.loads(line)["source"] for line in lines] == [str(TEST_AUDIO), str(second)]


def test_cli_ndjson_streams_to_output_file(tmp_path: Path) -> None:
    target = tmp_path / "report.ndjson"
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        str(second),
        "--format",
        "ndjson",
        "--plugin",
        "rms",
        "--output",
        str(target),
    )
    assert result.exit_code == 0, _output(result)
    assert result.stdout == ""
    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["features"]["rms"]["status"] == "ok" for line in lines)
    assert list(tmp_path.glob(".report.ndjson.*")) == []


def test_cli_ndjson_output_write_failure_exits_2(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "report.ndjson"
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--format", "ndjson", "--output", str(target))
    assert result.exit_code == 2
    assert "cannot write output file" in _output(result)


def test_cli_ndjson_all_failed_does_not_write_output(tmp_path: Path) -> None:
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not audio")
    target = tmp_path / "report.ndjson"
    result = _invoke(CliRunner(), str(broken), "--format", "ndjson", "--output", str(target))
    assert result.exit_code == 2
    assert not target.exists()
    assert list(tmp_path.glob(".report.ndjson.*")) == []


def test_cli_csv_batch_output(tmp_path: Path) -> None:
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--format", "csv", "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    rows = list(csv.reader(io.StringIO(result.stdout)))
    assert rows[0][:2] == ["source", "profile"]
    assert "rms" in rows[0]
    assert len(rows) == 3
    assert [row[0] for row in rows[1:]] == [str(TEST_AUDIO), str(second)]


def test_cli_html_output(tmp_path: Path) -> None:
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--format", "html", "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    assert result.stdout.startswith("<!doctype html>")
    assert "2 result(s)" in result.stdout
    assert result.stdout.count('<section class="result">') == 2


def test_cli_degraded_result_without_flag_succeeds(mocker: MockerFixture) -> None:
    mocker.patch.object(RmsExtractor, "compute", side_effect=RuntimeError("boom"))
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert payload["features"]["rms"]["status"] == "degraded"
    assert payload["warnings"]


def test_cli_fail_on_degraded_exits_1(mocker: MockerFixture) -> None:
    mocker.patch.object(RmsExtractor, "compute", side_effect=RuntimeError("boom"))
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms", "--fail-on-degraded")
    assert result.exit_code == 1, _output(result)
    payload = json.loads(result.stdout)
    assert payload["features"]["rms"]["status"] == "degraded"


def test_cli_fail_on_degraded_passes_when_all_ok() -> None:
    result = _invoke(CliRunner(), str(TEST_AUDIO), "--plugin", "rms", "--fail-on-degraded")
    assert result.exit_code == 0, _output(result)


def test_cli_input_failure_takes_precedence_over_degraded(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch.object(RmsExtractor, "compute", side_effect=RuntimeError("boom"))
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not audio")
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(broken), "--plugin", "rms", "--fail-on-degraded")
    assert result.exit_code == 2


def test_cli_plugins_command_lists_capabilities() -> None:
    result = CliRunner().invoke(cli, ["plugins"])
    assert result.exit_code == 0, _output(result)
    assert "ndjson_reporter\treporter\t1.0.0\treporter.ndjson" in result.output
    assert "rms\tfeature" in result.output
    assert "wav_codec\tcodec" in result.output


def test_cli_profiles_command_lists_profiles() -> None:
    result = CliRunner().invoke(cli, ["profiles", "--config-dir", str(ROOT / "configs")])
    assert result.exit_code == 0, _output(result)
    assert "default\t" in result.output
    assert "spectral\t" in result.output
    assert "perceptual\t" in result.output
    assert "full\t" in result.output


def test_cli_profiles_command_reports_invalid_profile(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text(
        "profile: broken\ncache:\n  ttl_seconds: -1\n",
        encoding="utf-8",
    )
    result = CliRunner().invoke(cli, ["profiles", "--config-dir", str(tmp_path)])
    assert result.exit_code == 2
    assert "broken\tinvalid" in result.output


def test_cli_profiles_command_without_config_dir_exits_2(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["profiles", "--config-dir", str(tmp_path)])
    assert result.exit_code == 2
    assert "no profiles found" in _output(result)


def test_cli_directory_reports_skipped_audio_files(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    shutil.copyfile(TEST_AUDIO, corpus / "a.wav")
    (corpus / "b.wma").write_bytes(b"not audio")
    (corpus / "notes.txt").write_text("ignored", encoding="utf-8")

    result = _invoke(CliRunner(), str(corpus), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    assert "warning: skipped 1 unsupported audio file(s): .wma (1)" in result.stderr
    assert "summary: 1 file(s), 1 ok, 0 failed" in result.stderr


def test_cli_directory_with_only_skipped_audio_exits_2(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "b.wma").write_bytes(b"not audio")

    result = _invoke(CliRunner(), str(corpus), "--plugin", "rms")
    assert result.exit_code == 2
    assert "no supported audio files found" in _output(result)
    assert "skipped 1 unsupported audio file(s)" in _output(result)


def test_cli_batch_summary_reports_counts(tmp_path: Path) -> None:
    second = tmp_path / "copy.wav"
    shutil.copyfile(TEST_AUDIO, second)
    result = _invoke(CliRunner(), str(TEST_AUDIO), str(second), "--plugin", "rms")
    assert result.exit_code == 0, _output(result)
    assert "summary: 2 file(s), 2 ok, 0 failed, 0 degraded, 0 cache hit(s)" in result.stderr


def test_cli_perceptual_profile_outputs_five_dimensions() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "perceptual",
        "--config-dir",
        str(ROOT / "configs"),
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert set(payload["features"]) == {"loudness", "rhythm", "tonality", "quality", "stereo"}
    loudness = payload["features"]["loudness"]["value"]
    assert isinstance(loudness, dict)
    assert "integrated_lufs" in loudness
    assert payload["features"]["stereo"]["value"]["channels"] == 1
    assert payload["warnings"] == []


def test_cli_full_profile_outputs_all_features() -> None:
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "full",
        "--config-dir",
        str(ROOT / "configs"),
    )
    assert result.exit_code == 0, _output(result)
    payload = json.loads(result.stdout)
    assert len(payload["features"]) == 26
    assert {"loudness", "rhythm", "tonality", "quality", "stereo"} <= set(payload["features"])
    assert payload["warnings"] == []


def test_cli_perceptual_profile_params_reach_diagnostics(tmp_path: Path) -> None:
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    (config_dir / "default.yaml").write_text("profile: default\n", encoding="utf-8")
    (config_dir / "perceptual_params.yaml").write_text(
        "\n".join(
            [
                "inherit: default.yaml",
                "profile: perceptual_params",
                "plugins:",
                "  enabled: [loudness, rhythm, tonality, quality, stereo]",
                "  params:",
                "    loudness:",
                "      block_ms: 800",
                "      true_peak_oversample: 2",
                "    rhythm:",
                "      min_bpm: 60",
                "      max_bpm: 200",
                "    tonality:",
                "      tuning_hz: 432",
                "    quality:",
                "      frame_ms: 25",
                "    stereo:",
                "      frame_ms: 25",
                "",
            ]
        ),
        encoding="utf-8",
    )
    result = _invoke(
        CliRunner(),
        str(TEST_AUDIO),
        "--profile",
        "perceptual_params",
        "--config-dir",
        str(config_dir),
    )
    assert result.exit_code == 0, _output(result)
    features = json.loads(result.stdout)["features"]
    assert features["loudness"]["diagnostics"]["block_ms"] == "800"
    assert features["loudness"]["diagnostics"]["true_peak_oversample"] == "2"
    assert features["rhythm"]["diagnostics"]["min_bpm"] == "60"
    assert features["rhythm"]["diagnostics"]["max_bpm"] == "200"
    assert features["tonality"]["diagnostics"]["tuning_hz"] == "432"
    assert features["quality"]["diagnostics"]["frame_ms"] == "25"
    assert features["stereo"]["diagnostics"]["frame_ms"] == "25"


def test_cli_stereo_plugin_on_stereo_wav(tmp_path: Path) -> None:
    data, sample_rate = sf.read(TEST_AUDIO, dtype="float64")
    stereo_path = tmp_path / "stereo.wav"
    sf.write(stereo_path, np.column_stack([data, data]), sample_rate, subtype="PCM_16")
    result = _invoke(CliRunner(), str(stereo_path), "--plugin", "stereo")
    assert result.exit_code == 0, _output(result)
    value = json.loads(result.stdout)["features"]["stereo"]["value"]
    assert value["channels"] == 2
    assert value["phase_correlation"] == pytest.approx(1.0, abs=1e-6)
    assert value["stereo_width"] == pytest.approx(0.0, abs=1e-6)
