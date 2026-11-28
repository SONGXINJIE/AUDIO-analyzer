# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

No tagged release exists yet. The first tag will be created when the implementation
reaches its first usable milestone; until then, all changes accumulate under
`Unreleased`.

## [Unreleased]

### Added

- MIT license, contribution guide, code of conduct, security policy and changelog.
- Git workflow: GitHub Flow, Conventional Commits, pre-commit configuration,
  GitHub Actions CI, Conventional Commits title check and Dependabot.
- Design specification for the plugin-based, CPU-only audio analysis platform.
- Minimal importable package skeleton exposing `audio_analyzer.__version__`.
- Contract layer: frozen data models, runtime-checkable plugin protocols, plugin
  metadata with contract-version validation, and the exception hierarchy.
- Core layer: plugin registry with capability uniqueness and dependency DAG,
  layer-parallel orchestrator with timeout/degradation, content-addressed JSON
  cache with atomic writes, shared NumPy preprocessing context, and error
  classification/degradation helpers.
- Built-in plugin layer: WAV codec with decode limits and content hashing,
  RMS / Peak / zero-crossing-rate / spectral-centroid extractors, and JSON /
  Markdown reporters, plus the `builtin_plugins` discovery source.
- Multi-format codec: `SoundFileCodec` adds FLAC / OGG Vorbis / MP3 / AIFF support
  while `WavCodec` remains as a WAV-only compatibility class.
- CLI adapter and composition root: `audio-analyzer analyze` with explicit
  preprocessing / plugin / cache options, registry-selected codecs and reporters,
  JSON / Markdown output, and exit-code mapping.
- Toolchain cleanup: removed the stale `scripts/` ruff exclusion and the
  non-existent `audio_analyzer.backend.cuda` / `_numba_kernels` mypy overrides.
- Profile config loader: Pydantic schema validation, `inherit` deep merge,
  profile / inherit whitelists, safe path resolution, and migration of the
  supported `configs/*.yaml` files to `plugins.enabled`.
- Removed all GPU support: `gpu` profile, `cupy-cuda11x` extra, `nvidia-ml-py`,
  GPU mypy overrides and GPU test marker; `uv.lock` regenerated.
- Added MP3 decoding through `SoundFileCodec` (libsndfile MPEG Layer III).
- Advanced feature extractors: crest factor, spectral rolloff, spectral bandwidth
  and spectral flatness; default profiles now enable 8 features and the golden
  baseline covers all of them.
- Golden corpus regression: baseline snapshot of 20 FLAC tracks in
  `tests/golden/golden_features.json` with `1e-9` relative tolerance; marked
  `slow` and skipped unless `AUDIO_ANALYZER_GOLDEN=1` is set.
- CLI batch analysis: `analyze` accepts multiple paths with per-file input-error
  isolation, `--output` writes UTF-8 reports, batch JSON is an array and
  Markdown sections are separated by `---`; all-failed batches create no file.
- CLI directory input: directories are scanned recursively, filtered by codec
  capabilities and deduplicated against explicit paths.
- Configurable decode limits: profile `decode.max_bytes` / `decode.max_duration_s`
  with `--max-bytes` / `--max-duration` CLI overrides.
- Band-limited resampling via `scipy.signal.resample_poly`, replacing linear
  interpolation; golden baseline regenerated.
- Contract tightening: `AnalysisContext.params` rejects nested JSON at runtime,
  matching the `Mapping[str, JsonScalar]` type contract.
- Multi-format expansion: Ogg Opus (`.opus`), `.oga`, CAF, W64, AU / SND and VOC
  in addition to WAV / FLAC / OGG Vorbis / MP3 / AIFF; decoded frame count must
  match the container metadata, so truncated files are rejected.
- Batch file-level concurrency via `--jobs N`; results stay in input order and
  input errors are isolated per file.
- Spectral aggregation now uses `sliding_window_view` and 1024-frame blocks,
  bounding peak memory for long audio.
- Spectral features share one per-context spectral summary via a thread-safe
  `AnalysisContext.memo`, collapsing 4 FFT passes into 1 (measured 4.17x on a
  9M-sample FLAC after the SciPy backend switch).
- SciPy FFT backend (`scipy.fft.rfft` / `rfftfreq` with `overwrite_x=True`) for
  the shared spectral summary; values are unchanged against the golden corpus.
- Cache pipeline version: cache keys now include `PIPELINE_VERSION`, so
  preprocessing or feature-algorithm changes invalidate stale entries even when
  plugin and contract versions are unchanged.
- Decoded-size guard: `DecodeLimits.max_decoded_bytes`, profile
  `decode.max_decoded_bytes` (default 2 GiB) and `--max-decoded-bytes` reject
  oversized float64 decodes before allocation, preventing OOM on high sample
  rate / multichannel inputs.
- Test suite with 574 cases (573 default, 1 slow golden case) covering contract,
  core, plugin, config and CLI normal, boundary and error paths; 96.91 %
  coverage. Creating `tests/` unblocks the P0 pytest configuration failure.
- M4A / AAC / MP4 support via a new `AvCodec` (PyAV, bundled FFmpeg): decodes
  the first audio stream, normalises planar/packed float and integer sample
  formats to interleaved float64, hashes the file through the same handle, and
  enforces size / duration / decoded-byte limits while streaming. Directory
  scans now include `.m4a` files instead of silently skipping them. PyAV is a
  new runtime dependency; its wheel bundles FFmpeg under LGPL/GPL terms.
- Extended spectral feature set, bringing the built-in total to 21: spectral
  entropy, slope, decrease, crest, skewness, kurtosis, irregularity, brightness
  and flux (frame means), 7-band spectral contrast, 13 MFCCs, 12-bin chroma and
  10 octave-band levels. The nine scalar features share one frame pass, and
  MFCC/chroma share one filterbank pass; the new `spectral` profile enables all
  21 features while the default profile stays at the original 8.
- Hard plugin timeouts (G-12): when `router.timeout_s` / `plugin_timeout_s` is
  set, each dependency level runs in a `spawn` child process. On timeout the
  worker is terminated and, if needed, killed, so the underlying computation
  actually stops instead of lingering in a thread. Results stream back per
  plugin, so plugins that finished before the deadline keep their results.
  Unpicklable plugin instances fail fast with `ConfigError`; plugins may not
  spawn their own child processes. Without a timeout the in-process thread path
  is unchanged.
- Result-level cache: `AnalysisResultCache` stores the full `AnalysisResult`
  under `<cache-dir>/results`, keyed by source hash, profile, flattened plugin
  parameters, plugin names/versions, decode limits, contract/pipeline/schema
  versions and `RESULT_CACHE_VERSION`. A hit skips decoding and preprocessing;
  `timings` now reports `decode`, `preprocess`, `analysis`, `wall` and
  `result_cache_hit`.
- Feature parameterisation: `plugins.params` (profile) is injected through a
  configurable plugin factory into built-in extractors. `spectral` controls
  global `n_fft` / `hop_length` / `brightness_cutoff_hz`; `rolloff`,
  `spectral_contrast`, `mfcc` and `chroma` expose their own constructor
  parameters. Unknown names/keys raise `ConfigError`, and every parameter is
  flattened into `AnalysisContext.params` and therefore into cache keys.
- Batch-aware reporters: `BatchReporter.render_many` plus `NdjsonReporter`,
  `CsvReporter` and `HtmlReporter`; CLI `--format` now accepts `json`,
  `markdown`, `ndjson`, `csv` and `html`. NDJSON output to a file streams
  through a temporary file and atomically replaces the target.
- CLI batch UX: a `summary:` line reports ok/failed/degraded/cache-hit counts
  and elapsed time; unsupported audio-like files found during directory scans
  are reported by suffix; `--fail-on-degraded` maps any degraded feature to
  exit code 1; `audio-analyzer plugins` and `audio-analyzer profiles` list
  registry capabilities and profile descriptions.
- Golden baseline expanded to all 21 features over 22 FLAC tracks (scalars as
  numbers, vectors as number arrays); Hypothesis property tests cover cache-key
  determinism/order independence, result-cache round-trips and reporter output
  invariants; AvCodec and isolation backends gained boundary/protocol tests.
  Test suite now has 754 cases (753 default, 1 slow golden case) at 96.33 %
  coverage.
- Perceptual five-dimension analysis:
  - `loudness`: ITU-R BS.1770-4 integrated LUFS, EBU R128 loudness range,
    4x-oversampled true peak, sample peak, crest factor, DC offset, momentary
    and short-term maxima, measured on the original multichannel decode.
  - `rhythm`: relative spectral-flux onsets, autocorrelation tempo with
    half-period correction, beat/onset counts, onset rate, interval median/CV,
    tempo stability and pulse clarity.
  - `tonality`: Krumhansl-Schmuckler major/minor key detection, ACF-based F0
    median/std, voiced ratio and harmonic ratio.
  - `quality`: time-domain and spectral-flatness SNR, noise floor, clipping
    ratio/count, silence ratio and peak/RMS dBFS.
  - `stereo`: width, phase correlation, negative-correlation ratio, Mid/Side
    ratio, channel balance and Mid/Side RMS; mono input reports not-applicable
    metrics with zero confidence.
  New `perceptual` and `full` profiles enable the five dimensions or all 26
  features; each dimension exposes constructor parameters through
  `plugins.params`. Golden baseline expanded to all 26 features over 22 FLAC
  tracks. Test suite now has 754 cases (753 default, 1 slow golden case) at
  96.33 % coverage.

### Changed

- Advanced spectral features now compute only the requested groups. The
  orchestrator injects `AnalysisContext.feature_names`, so enabling a single
  advanced feature no longer computes the other default groups; the nine scalar
  features, spectral contrast, MFCC and chroma share one block traversal when
  several are requested, and custom vector parameters join the same shared
  plan instead of falling back to an extra pass. Direct plugin use (empty
  `feature_names`) still computes only the plugin's own group. Values are
  unchanged against the golden corpus.
- Fixed spectral frequency-axis semantics: `AnalysisContext.sample_rate` now
  exposes the effective sample rate after preprocessing, and all spectral
  features use it instead of the original decode rate. Previously a 96 kHz FLAC
  resampled to 22050 Hz still reported Hz features on a 96 kHz axis, making
  centroid / rolloff / bandwidth / MFCC / chroma systematically too high. The
  golden baseline was regenerated and `PIPELINE_VERSION` was bumped to 2 so old
  feature / result cache entries are invalidated.
- MFCC and chroma now keep parameter-keyed filterbank caches instead of sharing
  one filterbank pass; changing `n_mels` / `n_mfcc` / `fmin_hz` / `fmax_hz` /
  `tuning_hz` no longer risks reusing an incompatible filterbank. Custom
  parameters join the shared advanced traversal rather than adding a pass.
- CSV reports follow RFC 4180 with `\r\n` line endings, so source paths or
  warnings containing `\r` / `\n` are quoted instead of corrupting row shape.
- Refactor: `SoundFileCodec` validates and reads through one `SoundFile` handle
  (about 10 % faster decode), and orchestrator levels are derived directly from
  the registry's topological order instead of re-validating the DAG.
- Version reset from the legacy `5.8.0` line to `0.1.0`, reflecting the fresh start.
- Package `__version__` aligned with `pyproject.toml` at `0.1.0`.
- README and CONTEXT rewritten to match the CPU-only plugin architecture;
  obsolete CUDA / CuPy / GPU memory guidance removed.
- Contract hardening: `PluginMeta` matches names / versions with `fullmatch`
  (trailing whitespace is rejected) and rejects plugins that require
  capabilities they themselves provide.
- Quality pass: cache corruption / I/O failure coverage, CLI exit-code mapping,
  truncated error-message and missing-reporter tests; coverage raised above 98 %.
- Design specification paths generalised from absolute local paths to repository-relative wording.
- `audio_analyzer.core` now lazily imports the `compute` API, so importing the
  core package no longer loads NumPy / SciPy. This also cuts isolated-worker
  startup time when plugins do not need the numerical stack.

### Fixed

- `PluginError` now implements `__reduce__`, preserving `plugin`, `stage` and
  the original message across pickle round trips (required for isolated
  execution and cross-process error reporting).

### Removed

- Placeholder repository URLs and the dangling console-script entry point.

### Compliance

- `audio-test/` (commercial music) and `.workbuddy/` (internal notes) excluded
  from version control. Only the two synthetic WAV fixtures are tracked.
