# Qwen3-ASR Service Configuration Reference

[中文](configuration.md) | **English**

Configuration is layered in four levels, lowest to highest priority:

```
built-in defaults  <  environment variables  <  config file (config.yaml)  <  explicit CLI arguments
```

Higher layers override lower ones for the same parameter; **explicitly passed** CLI values always win (including explicitly passing a default, e.g. `--device auto`).

## Table of Contents

- [Startup Parameters (full table)](#startup-parameters-full-table)
- [Config File (config.yaml)](#config-file-configyaml)
- [Environment Variables](#environment-variables)
- [Offline Task Persistence (tasks.db)](#offline-task-persistence-tasksdb)
- [Speaker Diarization & Voiceprint Database (speakers.db)](#speaker-diarization--voiceprint-database-speakersdb)
- [vLLM Native Streaming Mode](#vllm-native-streaming-mode)
- [Built-in Constants (app/config.py)](#built-in-constants-appconfigpy)

---

## Startup Parameters (full table)

All parameters are passed through `bash start.sh <args>`. Config-file key = long CLI flag with dashes converted to underscores (e.g. `--model-size` → `model_size`; the only exception: `--use-punc` → `use_punc`).

### Basics

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `--serve-mode` | `standard` / `vllm` / `remote` | `standard` | Serving mode; `vllm` = vLLM native streaming (GPU-only, partial→final realtime + offline `/v2/asr`) |
| `--remote-base-url` | API URL | Unset | Required in remote mode. Set the offline base URL, e.g. `http://offline:8001/v1`, here or through `ASR_REMOTE_BASE_URL`. |
| `--remote-model` | Alias | `qwen3-asr` | `/models` confirms the alias only. Check language support, timestamps and streaming separately. |
| `--remote-word-timestamps` / `--no-remote-word-timestamps` | Boolean | Disabled | YAML `remote_word_timestamps`. Enable only for a verified `verbose_json` upstream with word granularity and chunk-relative seconds. `with_words=false` skips the request for timestamps and local alignment. |
| `--remote-enable-align` / `--no-remote-align` | Boolean | Disabled | YAML `remote_enable_align`. Locally align offline chunks with missing or invalid words when a supported language is available. This does not add words to remote realtime sessions. |
| `--remote-stream-url` | HTTP(S) origin | Unset | YAML key `remote_stream_url`. With `--enable-stream`, select a separate qwen-asr-demo-streaming server, e.g. `http://demo:8000`. Omit for whole-utterance VAD. |
| `--device` | `auto` / `cuda` / `cpu` | `auto` | Device; `auto` detects (≥6GB VRAM → 1.7B, 4–6GB → 0.6B, <4GB disables alignment, no GPU falls back to CPU/OpenVINO) |
| `--model-size` | `0.6b` / `1.7b` | Auto by VRAM | ASR model size |
| `--enable-align` / `--no-align` | - | Enabled | Disabled for local CPU inference in standard mode. For a remote CPU gateway use `remote_enable_align`. Standard and vLLM load ASR first. Missing or unusable aligner weights leave transcription available with `word_timestamps=false`. Explicit word requests on speech return a `with_words` warning |
| `--use-punc` / `--no-punc` | - | Disabled | Load CT-Transformer for missing punctuation in standard or remote whole-utterance processing. Disabling restoration preserves model punctuation. |
| `--model-source` | `modelscope` / `huggingface` | `modelscope` | Model download source |

### Service

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `--host` | IP address | `127.0.0.1` | Listen address, `0.0.0.0` for LAN access |
| `--port` | Port number | `8765` | Listen port |
| `--web` / `--no-web` | - | Disabled | Mount the [UI](webui_EN.md#deployment) on the main service. Standard example `web: true`, remote example `web: false`. CLI flags override these settings independently of realtime and the standalone host |
| `--api-key` | String | None | API key; enables Bearer Token auth (overrides the `ASR_API_KEY` env var) |
| `--max-segment` | Seconds | `5` | Max VAD segment merge duration |
| `--asr-batch-size` | Number | `32` | Chunks per offline inference batch (Qwen3 `max_inference_batch_size`); also affects CPU/OpenVINO batching, must be a positive integer, lower it if VRAM is tight |
| `--max-queue-size` | Number | `100` | Max offline task queue length |
| `--sync-timeout` | Positive integer seconds | `300` | YAML key `sync_timeout`. Limits only the wait for inference after upload on [`POST /v2/asr/sync`](api/v2/transcription_EN.md#synchronous-transcription). A busy slot returns 503 immediately. A timeout returns 504. |

`remote_timeout` limits network waits for each upstream HTTP request. `TASK_TIMEOUT` limits processing time for a queued task. `--openai-sync-timeout` controls how long the OpenAI-compatible endpoint waits for a task. Native synchronous requests bypass the task queue and leave no record in `tasks.db`.

### Real-time Transcription

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `--enable-stream` / `--no-stream` | - | Disabled (enabled in configs generated from the example) | Mount the real-time endpoint `WS /v2/asr/stream` (standard and remote modes) |
| `--max-stream-sessions` | Number | `16` | Max concurrent real-time sessions (excess connections closed with 1013). The remote demo backend always admits one session |
| `--stream-asr-concurrency` | Number | `1` | Real-time ASR decoding concurrency cap (the model layer holds an inference lock; >1 brings no gain) |

### Far-field Noise Filtering

Reduces false triggers from far-field sounds and ambient noise. `--vad-speech-noise-thres` tunes VAD sensitivity (offline + real-time unified); `--stream-noise-filter` enables real-time segment-level energy/SNR gating (real-time only, off by default).

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `--vad-speech-noise-thres` | Float | `0.6` | FSMN-VAD speech/noise decision threshold (offline + real-time unified); higher = more aggressive filtering of far-field/weak frames, recommended `0.6`–`0.8` |
| `--stream-noise-filter` / `--no-stream-noise-filter` | - | Disabled | Master switch for real-time segment-level energy/SNR gating (opt-in) |
| `--stream-energy-floor-dbfs` | Float | `-50.0` | Absolute energy gate (dBFS, full-scale referenced): segments quieter than this are dropped |
| `--stream-snr-min-db` | Float | `6.0` | Adaptive SNR gate (dB): segments not exceeding the session noise floor by this margin are dropped; `<=0` disables this gate |

### Task Persistence

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `--enable-task-store` / `--no-task-store` | - | Disabled (enabled in configs generated from the example) | Offline task persistence (results queryable across restarts) |
| `--task-db-path` | Path | `data/tasks.db` | Task database path (relative to the service root) |
| `--task-retention-days` | Days | `7` | Retention window for expired tasks, cleaned at startup; `0` = never clean |

### Speaker Diarization

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `--enable-speaker` / `--no-speaker` | - | Disabled | Speaker diarization: offline `segments[].speaker` / real-time `final.speaker` (anonymous A/B/C…); the CAM++ model (28MB) is auto-downloaded on first use and runs on CPU without consuming VRAM |
| `--speaker-threshold` | 0–1 | `0.5` | Online clustering cosine threshold for real-time (recommended range 0.35–0.65; higher splits speakers more aggressively, lower merges them more aggressively) |
| `--speaker-max` | Number | `8` | Upper bound on speaker count (hard cap in real-time; upper bound of the cluster-count search in offline spectral clustering) |
| `--speaker-min-seg-ms` | Milliseconds | `1500` | Real-time short-segment gate: segments shorter than this neither create a new cluster nor update a centroid (voiceprint features only stabilize at ≥1.5s) |
| `--speaker-max-windows` | Number | `4000` | Upper bound on offline sliding windows; the excess is uniformly subsampled (memory guard for clustering very long audio) |

### Voiceprint Database

| Parameter | Values | Default | Description |
|-----------|--------|---------|-------------|
| `--enable-speaker-db` / `--no-speaker-db` | - | Disabled | Voiceprint database (enrollment + real-name identification): requires `enable_speaker` and **must have `api_key` configured** (voiceprints are biometric data, no unauthenticated access allowed, otherwise the module automatically degrades and disables itself) |
| `--speaker-db-path` | Path | `data/speakers.db` | Voiceprint database path (relative to the service root); **data is never auto-cleaned** |
| `--speaker-id-threshold` | 0–1 | `0.45` | 1:N open-set identification threshold; if the highest similarity is below this, the result is `unknown` |
| `--speaker-id-margin` | 0–1 | `0.10` | top1-top2 margin; if the gap is smaller than this, the result is `unknown` (when neighbors compete, prefer omission over error) |
| `--speaker-enroll-min-sec` | Seconds | `3.0` | Minimum effective speech per sample for manual enrollment (after VAD) |
| `--speaker-auto-enroll` / `--no-speaker-auto-enroll` | - | Enabled | Auto-enroll unmatched speakers from offline identification as `Speaker_NN` (**enabling auto-enroll = the deployer declares data-subject consent has been obtained**) |
| `--speaker-auto-enroll-min-sec` | Seconds | `10.0` | Minimum total speech duration of a cluster for auto-enrollment (stricter than manual enrollment, to reduce noisy records); shared by offline and real-time auto-enrollment |
| `--stream-speaker-auto-enroll` / `--no-stream-speaker-auto-enroll` | - | Disabled | Auto-enroll unmatched speakers from real-time identification (off by default; **enabling = the deployer declares consent has been obtained**). Regardless of this switch, clients can always enroll explicitly via the WS `enroll` message, see [Transcription API](api/v2/transcription_EN.md#client--server) |
| `--speaker-store-audio` / `--no-speaker-store-audio` | - | Disabled | Retain enrollment sample audio in `data/speaker_audio/` (widens the compliance surface, off by default) |

> **Returning the voiceprint uuid**: per-request switches (no server config needed) — real-time `start` with `return_speaker_id:true` → `final.speaker_id`; offline form `return_speaker_id=true` → `segments[].speaker_id`. Lets clients remember voiceprints across sessions.

### Audio Tagging (general audio event tagging + derived scene)

When enabled, the service reuses the same audio to additionally output general AudioSet event tags (PANNs 527 classes / YAMNet 521 classes) and a derived scene (silence/speech/singing/music/other). Offline results gain an `audio_events` list (onset/offset event segments), a dominant `segments[].scene`, and a per-bucket distribution `segments[].scene_scores`; the realtime stream pushes `scene` messages and attaches `scene`/`scene_scores` to each `final`; and `POST /v2/audio/tag` does tagging only (no transcription). Fully opt-in with lazy loading and graceful degradation; zero impact when disabled.

| Parameter | Value | Default | Description |
|------|------|--------|------|
| `--enable-audio-tagging` / `--no-audio-tagging` | - | Off | Master switch |
| `--audio-tagging-engine` | `panns` / `yamnet` | `panns` | Engine: panns (recommended, ~320MB weights auto-downloaded on first use) / yamnet (lightweight fallback, needs `pip install -r requirements-yamnet.txt`, standard mode CPU only) |
| `--audio-tagging-panns-variant` | `16k` / `32k` | `16k` | PANNs variant: 16k native (Zenodo direct download) / 32k (HF `nicofarr` + resample) |
| `--audio-tagging-topk` | Number | `5` | Number of top-K labels returned |
| `--audio-tagging-interval-ms` | ms | `960` | Inference window step (lower frequency saves compute) |
| `--scene-enable` / `--no-scene` | - | On | Output derived scene; off = raw `audio_events` labels only |
| `--scene-preset` | `balanced` / `live` / `music` | `balanced` | Scene preset (bundled weights): **balanced** vocal-priority / **live** (vocal-priority + a-cappella bias) / **music** music-first. Overridable per request/session via the WebUI dropdown, offline `/v2/asr`·`/v2/audio/tag` form field `scene_preset`, or the realtime `start` message |
| `--scene-map-file` | Path | (built-in 5 buckets) | Custom scene-map yaml/json `{bucket: [AudioSet labels, ...]}`; falls back to built-in default on load error |
| `--scene-enter-sec` | Seconds | `2.0` | Hysteresis (streaming continuous `scene` message): N seconds of agreement to enter a scene |
| `--scene-exit-sec` | Seconds | `2.0` | Hysteresis (streaming continuous `scene` message): M seconds of agreement to exit a scene |
| `--scene-silence-dbfs` | dBFS | `-50.0` | Silence energy floor; judged `silence` only when there is **no clear speech/singing signal** |
| `--scene-singing-min` | Number | follow preset | Singing threshold (overrides preset; empty = follow preset) |
| `--scene-singing-bias` | Number | follow preset | A-cappella bias added to singing when it competes with speech (overrides preset) |
| `--scene-lyrics-aware` / `--no-scene-lyrics-aware` | - | On | Offline/per-sentence: use transcript text as vocal evidence to recover singing (PANNs often labels accompanied singing as `music`) |
| `--scene-speech-min` | Number | `0.30` | Lyrics-aware threshold: for segments with text, `speech` ≥ this → speech, else (with accompaniment) → singing |
| `scene_weights` (config-file dict only) | `{bucket: multiplier}` | (all 1.0) | Per-bucket weight multipliers, e.g. `{music: 0.8, speech: 1.1}`; applied to both scene decision and `scene_scores` |

> **Scene decision model**: `scene` is a sustained dominant-content state (mutually exclusive); transient events (applause/laughter/dog bark) do NOT enter `scene` and go to `audio_events`. Decision is **vocal-priority** — speech/singing override background music once above threshold; only pure instrumental → `music` (the `music` preset falls back to per-bucket argmax). Per-segment scores are aggregated with **time-overlap weighting** of windows vs the segment, avoiding contamination by a window straddling "speech ends, BGM resumes". `scene_scores` are **independent confidences** (not normalized to 1; reflect "speech + background music" coexisting).
>
> **Singing limitation**: PANNs often emits only `Music` (not `Singing`, singing-bucket score near zero) for **accompanied singing**, which threshold/weight tuning cannot recover; so offline and per-sentence realtime use the fact that **ASR already transcribed lyrics = vocals present**, splitting speech/singing by `--scene-speech-min` (disable via `--no-scene-lyrics-aware`). The realtime **continuous `scene` message** has no per-segment text and still decides by model scores, so accompanied singing may still read as `music` there — use `final.scene` for per-sentence scenes.
>
> YAMNet is a non-recommended lightweight fallback (lower accuracy than PANNs, unavailable in vLLM mode).

### vLLM Native Streaming (only `--serve-mode vllm`)

Effective only in vllm mode; requires a CUDA GPU and an isolated environment/image (see [vLLM Native Streaming Mode](#vllm-native-streaming-mode) below).

| Parameter | Value | Default | Description |
|------|------|--------|------|
| `--gpu-memory-utilization` | 0–1 | `0.6` | vLLM GPU memory utilization (×total VRAM as budget; single-stream ASR needs no 0.8) |
| `--vllm-max-model-len` | number | `32768` | Max context length; too large raises the KV cache floor and prevents low-utilization startup |
| `--vllm-chunk-size-sec` | float | `1.0` | Streaming decode chunk size (sec); smaller = finer partials (range 0.5–5) |
| `--vllm-max-utterance-sec` | number | `20` | Per-utterance hard cut (sec); bounds context/memory growth |
| `--vllm-concurrency` | number | `1` | Concurrent decoding sessions (generate is serial; >1 yields no throughput) |
| `--vllm-end-silence-ms` | ms | `800` | Energy endpointer end-silence threshold |
| `--vllm-enable-align` / `--no-vllm-align` | - | on | Offline `/v2/asr` word timestamps: load the aligner (off saves VRAM, no words) |
| `--vllm-align-device` | `cuda` / `cpu` | `cuda` | Aligner device; its VRAM is **outside the `gpu_memory_utilization` budget** — switch to `cpu` (float32, slower, no GPU contention) if the aligner OOMs on long audio |
| `--vllm-infer-batch-size` | number | `4` | Audio chunks per alignment/ASR batch (chunks ≤180s); `-1`=all at once (long-audio aligner OOM from stacked activations), lower to save VRAM, drop to `1` if long audio still OOMs |
| `--vllm-segment-gap-ms` | ms | `500` | Offline segmentation: split when the inter-word gap exceeds this (no FSMN; word-gap proxy) |

**Config-file only (no CLI; set in `config.yaml`):**

| Config key | Default | Description |
|------------|---------|-------------|
| `vllm_unfixed_chunk_num` | `2` | Number of leading streaming chunks that don't take history as prefix (cold-start stability) |
| `vllm_unfixed_token_num` | `5` | After the leading chunks, roll back the last K tokens as prefix (reduces jitter) |
| `vllm_energy_floor_dbfs` | `-45.0` | Streaming energy threshold (dBFS) for starting a candidate utterance. Silero then checks for speech. |
| `vllm_offline_chunk_sec` | `180` | Offline chunk-by-chunk transcription chunk length (sec); lower = finer progress, lower peak VRAM (see [Long audio & progress](#vllm-native-streaming-mode) below) |

### Config-file Meta Parameters

| Parameter | Description |
|-----------|-------------|
| `--config <PATH>` | Explicitly specify a YAML config file (startup fails if missing) |
| `--no-config` | Skip config-file loading and bootstrap generation (pure defaults + env vars + CLI; for troubleshooting) |
| `--update-config` | **Update the local config and exit without starting the service**: append **recommended** keys missing from `config.yaml` from `config.example.yaml` (only add, never overwrite; keep existing values) |
| `--all` | With `--update-config`: also add **advanced/optional** keys, written commented out (`# key: default`, ready to uncomment); by default only recommended keys are added |

## Config File (config.yaml)

Startup parameters can be managed in a single YAML file instead of long command lines.

### Auto-discovery and Bootstrap Generation

```bash
# Default behavior: auto-loads asr-service/config.yaml (config.yml alias supported);
# on first startup, an editable config.yaml is generated from config.example.yaml
bash start.sh

# Explicitly specify a config file
bash start.sh --config /path/to/my-config.yaml

# CLI arguments temporarily override the config file (this launch only, file unchanged)
bash start.sh --device cpu

# Skip the config file
bash start.sh --no-config
```

- The scan directory is the service root (`asr-service/`); `config.yaml` takes precedence over `config.yml` (a warning is logged when both exist).
- **Deleting `config.yaml` and restarting = resetting the configuration** (regenerated from the example).
- The bootstrap-generated `config.yaml` has permission `600` (it may contain `api_key`).
- **Sync missing keys (`--update-config`)**: `--update-config` is a **standalone maintenance command** — it only updates the config file, then **exits without starting the service**. It appends keys **missing** from the target config, **only adding, never overwriting**: existing values and keys you've commented/declared stay untouched. Appended lines have **inline comments stripped and no extra marker**, keeping `config.yaml` concise.
  - **Default adds recommended keys only**: the **active (uncommented)** keys in the example, written as `key: default`.
  - **`--all` also adds advanced keys**: the **commented** advanced/optional keys in the example are added too, but kept commented out (`# key: default`, a disabled default reference, ready to uncomment) — this avoids mistaking an "enabled recommended value" for the default and writing it active.
  - The updater leaves omitted environment settings inactive, even when run outside the service environment. This applies to `api_key`, `model_source`, `remote_base_url` and `remote_api_key`. Explicit YAML values still override the environment.
  - Target precedence: the file given via `--config` > the auto-discovered `config.yaml`/`config.yml`; if neither exists locally it is bootstrapped from the example. `--update-config` is mutually exclusive with `--no-config`.

  ```bash
  # Fill in new config keys after an upgrade (updates then exits, no service start)
  bash start.sh --update-config           # recommended keys only
  bash start.sh --update-config --all     # also advanced/optional keys (commented out)
  ```

### Format and Validation

- YAML only, flat key-value mapping at the top level; all available keys are listed in [`asr-service/config.example.yaml`](../asr-service/config.example.yaml).
- **Hard validation at startup**: unknown keys (with did-you-mean hints), null values, type errors, out-of-range values and duplicate keys all abort startup with readable errors — typos never take effect silently; all errors are reported at once.
- Boolean switches set to `true` in the file can be overridden from the CLI with negative flags (`--no-punc` / `--no-web` / `--no-stream` / `--no-align` / `--no-task-store` / `--no-speaker` / `--no-speaker-db` / `--no-speaker-auto-enroll` / `--no-stream-speaker-auto-enroll` / `--no-speaker-store-audio`).

### Security

- `config.yaml` / `config.yml` are in `.gitignore` — do not commit them (they may contain `api_key`).
- The `config_file` field of `GET /health` echoes the name of the active config file, so you can verify which configuration is in effect (anti "ghost config").

## Environment Variables

| Variable | Config Key | Description |
|----------|------------|-------------|
| `ASR_API_KEY` | `api_key` | API key; lower priority than the config file and CLI (`api_key: ""` in the config file also overrides it — remove that line to use the env var) |
| `ASR_REMOTE_BASE_URL` | `remote_base_url` | File transcription base URL including `/v1`. Use an address reachable inside the container |
| `ASR_REMOTE_API_KEY` | `remote_api_key` | Upstream Bearer key. Keep it separate from inbound authentication |
| `MODEL_SOURCE` | `model_source` | Model download source. Set the environment variable to `manual` and omit the config key to use only local weights |

Empty environment variables are treated as unset. The gateway sample `asr-service/config.remote.example.yaml` omits the base URL and keys so environment values take effect. CPU Compose also reads `ASR_CPU_IMAGE` (default `lancelrq/qwen3-asr-service:latest-cpu`) and `ASR_CPU_BIND` (default `8765`, e.g. `127.0.0.1:8765`). See [build, mounts and rollback](deployment_EN.md).

## Offline Task Persistence (tasks.db)

By default (built-in defaults) tasks live in memory only: terminal results are kept for 1 hour and lost on restart. With task persistence enabled, task metadata and final results are written to `asr-service/data/tasks.db` (SQLite) and remain queryable across restarts.

```yaml
# config.yaml (already enabled in configs generated from config.example.yaml)
enable_task_store: true
# task_db_path: data/tasks.db
# task_retention_days: 7    # retention window in days; 0 = never clean
```

### Behavior

- **Queryable results, no resume**: tasks left unfinished (`pending` / `processing`) at the previous shutdown are marked `failed` (`error: "service restarted"`) on restart; they are not re-run automatically.
- **Retention cleanup runs at startup only**: terminal records older than `task_retention_days` are deleted and space is reclaimed.
- The UI reads effective retention from [deployment policy](api/v2/basics_EN.md#deployment-policy). For history, see [pagination and search](api/v2/tasks_EN.md#pagination-and-search) and [cancellation and deletion](api/v2/tasks_EN.md#cancel--delete-task).
- Only text results and metadata are stored — **no original audio is retained**; persistence write failures are logged as warnings and never affect task execution.
- Deleting `data/tasks.db` = clearing history without affecting functionality. For stricter content-retention requirements, lower `task_retention_days` or turn the switch off.

## Speaker Diarization & Voiceprint Database (speakers.db)

```yaml
# config.yaml: enable diarization (anonymous labels)
enable_speaker: true

# further enable the voiceprint database (real-name identification) — api_key must also be configured
enable_speaker_db: true
api_key: "sk-your-key"
```

### Behavior

- **Diarization**: anonymous labels `A`/`B`/`C`… scoped to a single file/session; the same person is not guaranteed the same label across tasks; any failure along the way only drops the label, transcription is unaffected.
- **Voiceprint-database degradation matrix**: if any of the following conditions is not met, the module automatically degrades and disables itself (ERROR log + `/v2/speakers*` returns 503, while the service still starts normally): ① `enable_speaker` is on and the engine loads successfully; ② `api_key` is non-empty; ③ the database is created successfully. When stored templates do not match the current engine's `model_tag`, only enrollment/identification is disabled while viewing and deletion are retained (right to be forgotten).
- **Data is never auto-cleaned**: `speakers.db` has no TTL (unlike tasks.db's 7-day cleanup) — voiceprints are a long-term accumulating asset, and identification gets more accurate the more they are used; the only way to delete is `DELETE /v2/speakers/{id}` (hard delete + physical reclamation) or deleting the database file.
- **Auto-enrollment**. With `identify_speakers` and `speaker_auto_enroll` enabled for files, an unmatched speaker with sufficient speech (default ≥10s) is registered as `说话人_NN`. Realtime uses a separate `stream_speaker_auto_enroll` switch, off by default. Check the [deployment policy](api/v2/basics_EN.md#deployment-policy) before matching. Renaming in `/web-ui/speakers` or via `PATCH /v2/speakers/{id}` affects future transcriptions. To add samples to a matched speaker, use the management page or `POST /v2/speakers/{id}/templates`.
- **Compliance**: the enrollment endpoint enforces `consent=true` as double-insurance (endpoint + database constraint); enabling auto-enrollment means the deployer declares data-subject consent has been obtained; audio is not retained by default; the audit log is persisted alongside the database.
- **Backup and restore**. Stop the service and back up the entire data directory, including SQLite sidecar files and any saved template audio. Include custom storage paths. Copying only `speakers.db` while the service runs may omit committed records still in the WAL. Restore the complete snapshot with the service stopped and verify the speaker and template counts before resuming traffic.

## vLLM Native Streaming Mode

`--serve-mode vllm` enables the vLLM native streaming engine, providing **incremental (partial→final)** real-time transcription, plus an **offline `/v2/asr`** with the same contract as `standard`; it is **mutually exclusive** with the default `standard` mode (online VAD + offline decode, per-segment final).

**Capability differences**

| Aspect | standard (default) | vllm |
|------|-----------------|------|
| Endpoints | offline v1/v2 + realtime WS (`--enable-stream`) | **offline v1/v2 + realtime WS `/v2/asr/stream` (always on)** + `/health` `/capabilities` |
| Incremental results (realtime) | none (per-segment final) | **partial→final** |
| Word timestamps | supported | **offline supported** (ForcedAligner, on by default); not in realtime |
| Speaker diarization/ID | supported | **offline only** (CAM++, requires `--enable-speaker`, uses Silero and energy detection for windowing) |
| Punctuation | Native with optional CT-Transformer fallback | Native only |
| Offline segment boundaries | FSMN-VAD | punctuation-first / whole-text fallback (coarser) |
| Device | GPU / CPU | **CUDA GPU only** (CPU disabled by design, no CPU image) |
| Throughput | concurrent sessions | single-stream serial (generate is serial; ≈ standard) |
| Deps / image | funasr + OpenVINO… | isolated vLLM env (no funasr/OpenVINO), separate image |

**Why an isolated environment**: vLLM pins a specific torch/CUDA (incompatible with standard's torch), so it requires an isolated `venv-vllm` or a separate image (`docker/Dockerfile.vllm`, derived from the official vLLM image). See the [deployment guide](deployment_EN.md).

vLLM uses **Silero VAD** to check for speech. To upgrade, run `venv-vllm/bin/python -m pip install -r requirements-vllm.txt` from `asr-service` or rebuild the vLLM image. The `silero-vad` package includes the CPU model and requires no download at startup. Offline transcription returns empty text and segments when it detects no speech. For multiple chunks it skips chunks without speech and keeps the original time offsets. Streaming waits for speech before emitting partial or final text and includes up to half a second of preceding audio. The detector can miss very short utterances or speech masked by noise.

**Offline transcription (`/v2/asr`)**: vllm mode reuses the **exact same async task contract** as standard (`POST /v2/asr` → `task_id` → poll `GET /v2/tasks/{id}`, persistence, cancel), with ASR via vLLM batched `transcribe`. All differences from standard are **quality differences that do not break the result structure**, and are flagged in `result.warnings`:
- **Segmentation** uses native punctuation when word timing is available. Setting `max_segment` explicitly also splits long sentences at commas. Without sentence punctuation, the service uses word gaps (`--vllm-segment-gap-ms`, default 500 ms).
- **Diarization** uses Silero to locate speech. The service merges adjacent spans when one continuous energy interval covers a brief pause. When the speakers differ, the service keeps the midpoint of the low-energy interval if it falls inside the speech gap. Otherwise it splits at the midpoint of the speech gap. Words are aligned within each chunk and reported relative to the start of the recording. Clear speaker changes within a sentence trigger a split at a word boundary. Without word timing, segment times cover the input chunks and may include silence. Untimed segments spanning multiple speakers have no label and trigger a `diarize` warning. Disabling both options yields one segment.
- **Punctuation** comes from Qwen3-ASR. It may be absent on individual chunks. `with_punc=false` preserves existing punctuation and adds `with_punc` to `warnings` for speech.
- **Word timestamps**: `--vllm-enable-align` (on by default) via ForcedAligner, same as standard; `--no-vllm-align` disables it to save VRAM.
  - ⚠️ **Long-audio alignment OOM**: the aligner is a standalone transformers model in the main process and its VRAM is **not counted in `gpu_memory_utilization`** (which only bounds the vLLM EngineCore subprocess). `transcribe` chunks internally at ≤180s, but by default (`max_inference_batch_size=-1`) it feeds **all** of a file's chunks into the aligner forward at once — long audio (e.g. 30 min ≈ 10 chunks) stacks activations and hits `CUDA out of memory` (short audio is a single chunk and is unaffected). Remedies (recommended order): ① **`--vllm-infer-batch-size`** (now defaults to `4`) aligns batch-by-batch, peak VRAM drops linearly with batch size, stays on GPU and is fastest — drop to `1` if long audio still OOMs; ② `--vllm-align-device cpu` to run the aligner on CPU (no GPU contention, slower but safe); ③ lower `--gpu-memory-utilization` to leave more GPU headroom; ④ `--no-vllm-align` to drop word timestamps.
- **Long recordings** and speaker turns exceeding `vllm_offline_chunk_sec` (default 180 seconds) are split at low-energy boundaries. The chunks preserve all samples but may change recognition context. Progress updates per chunk and cancellation takes effect between chunks.
- **Speaker diarization/ID**: with `--enable-speaker` (plus `--enable-speaker-db` for the voiceprint DB), offline `segments[].speaker` / `speaker_name` / `speakers` match standard. CAM++ extracts voiceprints on the CPU. If speech is too brief to yield any speaker windows, the service keeps the transcript, reports a `diarize` warning, and skips enrollment. When disabled, `diarize`/`identify_speakers` are recorded in `warnings`. Requires extra deps `scipy`/`scikit-learn`/`modelscope` (or a pre-mounted CAM++ model dir); see [requirements-vllm.txt](../asr-service/requirements-vllm.txt). Realtime streaming still has no speaker labels.
> For high-fidelity with FSMN segmentation / CT-Transformer punctuation / realtime speakers, use `standard` mode.

**Compatibility APIs (`/compat/*`)**: vllm mode also supports the OpenAI / DashScope compatibility APIs, with the same switches as standard (`--enable-openai-api` / `--enable-dashscope-api`); endpoint docs are in the [development guide](development_EN.md). Differences from standard:
- **Offline compat** (OpenAI `audio/transcriptions`·`models`, DashScope file transcription) reuses the vLLM offline pipeline, so segmentation/punctuation/speaker quality is as described above; `audio/translations` stays 501 (ASR-only, naturally aligned with standard).
- **Realtime compatibility** is enabled by the corresponding API flags. OpenAI `/realtime` emits append-only deltas. Paraformer `/inference` emits cumulative `result-generated` events. Qwen `/realtime` sends `text + stash` for preview. OpenAI and Qwen manual turns return the final transcript at commit.
- DashScope server-side `file_urls` download needs `httpx` (bundled in requirements-vllm); the SSRF guard and `--compat-fetch-*` options are inherited from standard.
- The `compat` section of `/capabilities` reflects the mounted endpoints: `{openai, dashscope, realtime, realtime_partial, realtime_protocols}`.

**Start**

```bash
# Local: first install the isolated venv-vllm (requirements-vllm.txt brings vllm/torch), then start
bash asr-service/setup.sh --vllm                                          # create venv-vllm + install deps
QWEN_VENV=venv-vllm bash asr-service/start.sh --serve-mode vllm --model-size 0.6b --web
# Or call the venv-vllm interpreter directly:
asr-service/venv-vllm/bin/python -m app.main --serve-mode vllm --model-size 0.6b --web

# Docker (separate image, separate port 8766)
docker compose -f docker/docker-compose.vllm.yml up -d

# Interactive: bash manage.sh → venv mode (pick serve-mode vllm) / compose mode (switch to vLLM)
```

**Notes**

- **Process model**: the vLLM engine holds the GPU in a separate EngineCore subprocess; the service runs a **single worker** (uvicorn default workers=1; multiple workers would each load the model and exhaust VRAM).
- **Graceful stop**: on exit the EngineCore subprocess may not be reaped immediately with the parent; in Docker the container stop reaps it. For manual runs, `pkill -f "serve-mode vllm"` then verify VRAM is freed via `nvidia-smi`.
- **Model**: loads HF full-precision `models/asr/0.6b` or `1.7b` (not the OpenVINO quantized variants); the web demo (`--web` → `/web-ui/stream`) already renders partial→final live.

## Built-in Constants (app/config.py)

Built-in limits not exposed as startup parameters / config-file keys (edit `app/config.py` directly to change):

| Constant | Default | Description |
|----------|---------|-------------|
| MAX_AUDIO_DURATION | 14400s | Max audio duration (4 hours) |
| MAX_AUDIO_FILE_SIZE | 1024MB | Max upload file size |
| MIN_AUDIO_DURATION | 1.0s | Min audio duration |
| TASK_TIMEOUT | 1800s | Per-task timeout (30 minutes) |
| TASK_RESULT_TTL | 3600s | In-memory retention of terminal tasks (persisted history is unaffected) |
| STREAM_MAX_SESSION_SECONDS | 3600s | Max real-time session duration |
| STREAM_MAX_FRAME_BYTES | 2MB | Max binary frame size (real-time) |
| STREAM_MAX_BACKLOG_BYTES | 8MB | Max processing backlog (real-time, disconnects when exceeded) |
