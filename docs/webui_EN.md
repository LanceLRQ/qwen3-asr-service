# Web UI guide

[中文](webui.md) | **English**

Open `/web-ui` on the service your administrator provided, or [choose a deployment](#deployment). The UI, realtime transcription and voiceprint database have separate switches. Available controls depend on the service capabilities.

## Workspace tour

![File import, the bundled example and the settings panel](images/start-en.webp)

| Page | What to do | What to keep |
| --- | --- | --- |
| `/web-ui` | Import files, adjust settings, compare upload speed with server progress, review sentences and export | Download edits before reloading |
| `/web-ui/tasks` | Search by filename or status, page through results and reopen a task | Save the task ID. Check retention before deleting shared history |
| `/web-ui/stream` | Choose a microphone or file simulation, check final sentences and review each session | Wait for the last sentence and export before leaving |
| `/web-ui/speakers` | Manage authorized voiceprints with a verified key | A transcript nickname stays in that transcript |
| `/web-ui/docs` | Read the bilingual guides, diagrams and API reference | The OpenAPI playground at `/docs` belongs to the API service |

**Upload and processing are separate.** The browser measures transferred bytes and speed during upload. The service reports queue state and processing progress after submission. A complete upload can still be waiting for inference.

## Use an agent

Open **Quick help** and copy the prompt or URL under **Agent Skill**. For offline use, select **Full text** to copy the bundled `SKILL.md`. Tell your agent which host or service to use. Supply credentials through a trusted environment.

Select **Prompt** to choose setup, batch transcription, voiceprints, sound events, video subtitles or task history. Copy the request and supply the approved files or task IDs. Copying a prompt does not upload files.

**Download skill (ZIP)** gets `SKILL.md`, `scripts/asr.py` and the [bilingual guide](../skills/qwen3-asr-service/references/usage_EN.md) from this WebUI host. Extract the folder into your agent’s skills directory. A host with only `SKILL.md` still supports **Full text**. Use `--preview` for a local inventory and `--resume` to reuse tasks. Check the target and obtain consent before enrolling, adding samples or deleting shared records.

## First transcription

1. Play the bundled 10-second synthetic dialogue under **Sample recording**. Drag the waveform to seek and click **Preview transcript** to practice editing. This opens a fixed transcript without creating a task. **Test with example** uploads the sample and creates a shared task after confirmation.
2. If authentication is enabled, enter your key under **API Key**. By default the key stays in this tab. Remembering it on the device stores it in plain text. Avoid this on shared devices. On upgrade, move a legacy key into the current tab or clear it.
3. Set the purpose, language and segment length in **Settings** before or after you click **Choose audio**. Choosing **Service default** omits the corresponding field. Listen, review the upload and retention policy, then click **Transcribe**. A batch shares one set of options and uploads sequentially. Confirm permission to send the recording to this service and any upstream provider. Pausing further uploads leaves submitted tasks running.
4. Drag the segment timeline to seek when audio and timing data are available. Click a sentence to play it. Use the edit button, double-click or press F2 to edit. Download the original or edited version as TXT, SRT or VTT. Batch export excludes local edits. Raw JSON may include filenames and identities. **Edits and local speaker names stay on this page. Download them before reloading or leaving.**

**Transcription enhancements (experimental)** shows only the options your service supports. The section is hidden for audio tagging alone or when none of the three options is available. The OpenVINO CPU quick start has no context or hotword fields. For normalized Chinese text, [enable ITN on the server](deployment_EN.md#optional-chinese-itn-experimental) first. Check [service capabilities](api/v2/basics_EN.md#choosing-capabilities-by-mode) to confirm availability.

**Context and hotwords.** Use a short description, a few terms the model may mishear, or both. Enter one term per line. For “差动保护动作”, try just “差动保护”. Splitting a whole command into hotwords can trigger a retry without hints. Files in a batch share the same context and hotwords. Removing the last draft in a batch clears both fields.

**Normalized Chinese text.** Select Chinese, check **Chinese ITN** and start transcription. **Normalized** appears as the default view only when the [rules](api/v2/transcription_EN.md#chinese-itn-rules) change at least one segment. Rewritten segments play by sentence. Switch to **Original** for word timing. Switching views keeps the effects of recognition hints. To compare results without hotwords, clear them and transcribe the same recording again.

Search, copy, text and subtitle exports use the selected reading version. Edits start from the original and take precedence. Raw JSON always contains the service response.

Use **Filter** to show one speaker or hide events and scenes. You can reverse the time order. Exports keep all segments in their original order. Speaker counts are in **Details**. On mobile, open **Details & export** first.

Switch between text and tree views in **Raw JSON**. **Copy JSON** copies the complete original response without local edits. Check filenames and identity data before sharing.

On desktop, hover over the waveform logo and click to collapse or expand the sidebar. Files and settings scroll independently. On a phone, tap **Settings** to jump to the controls. Stop recording from the header.

Use **Choose** beside **Language** to search 30 languages by Chinese or English name or by code. Select the default to clear a hint. The top menu changes the interface language only. Hover over, focus or tap **?** to see what a setting does, its range and limitations. Press Escape to dismiss.

When you save a key, revisit the page or sync a device key, the UI checks `GET /v2/policy` on the same origin. It sends the key only after an anonymous request returns 401. A failed check leaves the previous key intact. Public services show **Key not required**. Older services without this endpoint show **Unverified**. Use **Verify key** under **API Key** to check again.

If another tab changes or clears a remembered key while an upload is in progress or you have unsaved edits, the file page pauses new uploads. It keeps the original credentials for pending results. Wait for the upload to finish, note the task ID and download your edits before clicking **Apply key change**. Confirm any remaining uploads again after switching.

Open **Task queue** (`/web-ui/tasks`) to see shared records available with your credentials. If submission returned no ID, check the list before resubmitting. With an ID, query the existing task. Leaving the page keeps submitted tasks running. Reloading `/web-ui?task=TASK_ID` queries the same task. A missing or expired task displays a notice. To play back the recording, use **Import and reuse** to link the local audio again. Deletion removes the archived record for everyone with access.

Manage voiceprints at `/web-ui/speakers`. Before enrollment or sample addition, check consent, the target speaker and the audio retention policy. Renaming a speaker in a transcript leaves the voiceprint database unchanged. Voiceprint deletion is permanent. See [Speaker management](api/v2/speakers_EN.md).

![Review a synthetic reference transcript on the timeline and filter segments by speaker](images/offline-en.webp)

## On a phone

| Import a recording | Review the transcript |
| --- | --- |
| ![Mobile file import and sample preview](images/mobile-en.webp) | ![Mobile playback, speaker labels and export controls](images/mobile-review-en.webp) |

Tap **Settings** to adjust the next job. In the transcript, use **Filter** to narrow the list and **Details & export** to inspect the original or save a copy. Both screens show the bundled [synthetic sample](../asr-service/app/web/assets/example/README.md). Its A/B/A sequence comes from the reference script.

## Why are word timestamps missing

`with_words` requests a start and end time for each word. If it appears in `result.warnings`, the service could not fully honor the request. Check coverage under **Details** and use **?** next to the warning for an explanation.

Check `word_timestamps` in [capabilities](api/v2/basics_EN.md#capabilities) for files or `stream.word_timestamps` for realtime. Check the request options, `warnings` and each segment’s `words`. Even with alignment available, individual segments may lack word times. You can still seek by sentence and export subtitles. Edited sentences use segment timing.

A word can be present but have identical start and end times. It remains visible in the transcript. Use the sentence to play that part of the recording.

## Why does text appear after a pause

Use **Session settings** to adjust noise filtering, segmentation and speaker options when available. Settings lock at the start of each session. File and session options apply to that request or session only. The WebUI cannot switch the loaded model.

On `/web-ui/stream`, `stream.partial_results=false` means the service returns whole utterances after a pause or another segment boundary. An incremental service can show tentative text first. Wait for the last result after stopping. Force closing can lose the last utterance. Exports include confirmed text only.

During streaming, select **Time** to reverse the order. **Filter** lets you search, select a speaker within a session, or hide speakers, events and scenes, and word counts. Hiding events also hides scene-only rows. **All originals TXT** keeps every confirmed line in the original order across sessions. Review and recognition details use the same event colors. Select the arrow to see category scores. Sounds can overlap, so their scores need not total 100%. In review, the percentage on the badge is the event confidence reported by the service.

Recording requires HTTPS or a loopback address and microphone permission. Alternatively, stream a short file with browser decoding. Enhanced decoding downloads ffmpeg-wasm from a public CDN only when selected and falls back to native decoding on failure. Use the file page for long recordings. If realtime is unavailable, ask the administrator to check `stream.enabled` and WebSocket upgrades.

![Live file simulation showing confirmed text and expanded event scores](images/online-en.webp)

This recording repeats the bundled dialogue twice to show the live view in progress. Here the service labeled both utterances A. Compare with the reference transcript above. Short utterances can be grouped together. Anonymous labels describe this session and cannot establish a person's identity.

## API integration

Open the integration examples from a successful result. Set `ASR_URL` to the service or proxy origin without `/v2`, `ASR_AUDIO` to the file path and `ASR_API_KEY` if authentication is required. The cURL example uses Bash and jq. The Python HTTP example uses httpx. A historical task without its submission options offers a generic example. Running an example sends a new request.

For offline tasks submitted on this page with ITN enabled, the examples include `with_itn=true`. They omit context and hotwords to keep business details private. To repeat the request, add `context` and one `hotwords` field per term.

- For [asynchronous transcription](api/v2/transcription_EN.md#submit-asr-task), submit once to `POST /v2/asr` and [poll by task ID](api/v2/tasks_EN.md#get-task-detail) until a terminal state. Synchronous `POST /v2/asr/sync` and tagging-only `POST /v2/audio/tag` return results directly without creating tasks.
- The [realtime example](api/v2/transcription_EN.md#real-time-transcription) uses Python 3.11+, websockets 16 and a mono 16 kHz PCM16 WAV. Send audio over `/v2/asr/stream`. After `stop`, continue reading through the last `final` and `session.closed`. Check `compat` before using [compatibility APIs](api/compat_EN.md), which have different paths and result fields.
- A Python HTTP client reuses an existing service. [In-process callers](development_EN.md#call-the-offline-pipeline-from-python) use `open_offline` to load the speech pipeline in the calling process without starting HTTP or the UI.

For connection issues, click the service status at the top of the current page. Select **Check again** or review recent failures on that page and choose **Copy diagnostics**. Check the same-origin `/v2/health` first. Update the key on 401. If the service is ready but its upstream is unavailable, ask the administrator to check [remote deployment](deployment_EN.md). During an ASR outage a standalone UI still offers help, previews and loaded transcripts. Recheck when the backend recovers.

## Deployment

Run each Bash example from the repository root. The first two alternatives use CPU containers, bind only to loopback and use separate named volumes. First startup may download models. Configure HTTPS and [authentication](configuration_EN.md#security) before exposing a service. See [Deployment](deployment_EN.md) for GPU, vLLM, Windows and remote gateways.

### API only

Pass `--no-web` to disable the UI on a full installation. Use the CPU image’s `api` target to omit the UI and Markdown from the image.

```bash
docker build -f docker/Dockerfile.cpu --target api -t qwen3-asr-api:local .
docker run -d --name qwen-api -p 127.0.0.1:8765:8765 \
  -v qwen-api-models:/app/models -v qwen-api-data:/app/data \
  qwen3-asr-api:local --no-config --no-web --enable-stream --enable-task-store
```

The build checks that `/app/app/web` and Python `markdown` are absent. Once ready, `GET /` should return JSON and `/web-ui`, UI assets and help media should return 404. FastAPI’s own `/docs` remains available.

```bash
base=http://127.0.0.1:8765
curl -fsS "$base/v2/health"
curl -fsS "$base/"
for path in web-ui web-ui/assets/common.js web-ui/docs-media/offline.webp docs; do
  curl -sS -o /dev/null -w "$path %{http_code}\n" "$base/$path"
done
```

For a source install under `asr-service/`, choose `requirements-api.txt`, `requirements-api-cpu.txt` or `requirements-api-vllm.txt` and start `python -m app.main --no-web` with the corresponding engine options.

### Bundled UI

```bash
docker build -f docker/Dockerfile.cpu -t qwen3-asr:local .
docker run -d --name qwen-bundled -p 127.0.0.1:8765:8765 \
  -v qwen-bundled-models:/app/models -v qwen-bundled-data:/app/data \
  qwen3-asr:local --no-config --web --enable-stream --enable-task-store
```

The standard, CPU and vLLM default images include the UI, Markdown and public help. The standard example sets `web: true` and the remote example sets `web: false`. CLI flags take precedence. Use `--no-config` to skip the file. Once `curl -fsS http://127.0.0.1:8765/v2/health` reports `ready`, open `http://127.0.0.1:8765/web-ui`. The root redirects with 307 when the file page mounts successfully. The UI shares the API process and port.

### Standalone UI

Keep the existing ASR process running unchanged. The host serves `/web-ui` and its subpaths. A direct request to its root `/` redirects to `/web-ui` with 307 when the file page is ready or returns 503 if entry resources are missing. Choose one installation method.

```bash
docker build -f docker/Dockerfile.web -t qwen3-asr-web:1.0.0-rc.1 .
docker run -d --name qwen-web -p 127.0.0.1:8767:8766 qwen3-asr-web:1.0.0-rc.1
```

Alternatively, use an isolated Python 3.10+ environment. The host needs no inference packages, models, ASR configuration, databases or Node.js.

```bash
cd asr-service
venv="$HOME/.venvs/qwen-asr-web"
python3 -m venv "$venv"
"$venv/bin/python" -m pip install -r requirements-web.txt
"$venv/bin/python" -m uvicorn app.web.standalone:create_app --factory --host 127.0.0.1 --port 8767
```

The image places `app/__init__.py` and all of `app/web/` under `/app`. Help reads both READMEs one level above it, Markdown files directly inside `docs/`, `docs/api/`, `docs/api/v2/`, `docs/api/compat/` and the WebP screenshots and SVG diagrams in `docs/images/`. Preserve this layout, the bundled sample and the instructions, script and both guides under `skills/qwen3-asr-service/` at the repository root. Host port 8767 alone supports help and preview. Add the following proxy for transcription.

### Same-origin proxy

On the same machine as both services, install the [proxy example](../docker/web-ui.nginx.conf.example) in a directory included by the Nginx `http` block. This assumes Nginx is running and the destination filename is unused. Check both upstream host ports before the first reload. The last command uses jq to identify the service behind the proxy.

- `qwen_web_ui` points to the UI on host port 8767. The Docker example maps this to port 8766 inside the UI container.
- `qwen_asr` handles `/v2/` and defaults to port 8765. For the repository’s `docker-compose.vllm.yml`, change this upstream to `server 127.0.0.1:8766;`, the ASR host port published by Compose.

```bash
sudo install -m 0644 docker/web-ui.nginx.conf.example /etc/nginx/conf.d/qwen-web.conf
sudoedit /etc/nginx/conf.d/qwen-web.conf
sudo nginx -t && sudo nginx -s reload
curl -fsS http://127.0.0.1:8080/v2/health | jq '{status, mode}'
```

Verify that `status` is `ready` and `mode` matches the intended service (`standard`, `remote` or `vllm`) before opening `http://127.0.0.1:8080/web-ui`. Correct any mismatch in `qwen_asr` before entering credentials or uploading audio.

Nginx preserves the Bearer header and query parameters. For `/v2/asr/stream`, HTTP/1.1 `Upgrade` and `Connection` headers should produce a 101 handshake when streaming starts. To include legacy and compatibility endpoints, follow the example comment to add `/v1/` and `/compat/`. Size the proxy limit for the entire request including multipart overhead.

The browser authenticates with a `token` query parameter. Nginx error logs can include the full request line when the upstream connection fails. The example disables access logging and discards error logs only for the native WebSocket path. Ordinary HTTP requests remain available for troubleshooting. Configure and verify redaction separately on other gateways and the ASR service.

On an isolated test proxy, temporarily point `qwen_asr` at an unused port and reload. Use the placeholder below to trigger two 502 responses. Check the proxy access and error logs for this run. You should see the upstream failure for `/v2/health` and no occurrence of `WS_LOG_PROBE` in either log. Restore the test upstream and reload. Never use a real key for this check.

```bash
curl --http1.1 -i -H 'Connection: Upgrade' -H 'Upgrade: websocket' \
  'http://127.0.0.1:8080/v2/asr/stream?token=WS_LOG_PROBE'
curl -i http://127.0.0.1:8080/v2/health
```

## Upgrade and rollback

Web UI version `1.0.0-rc.1` is independent of the ASR version. HTML uses `Cache-Control: no-store`. Scripts and styles use `/web-ui/assets/v/<16-character digest>/...`. Existing unversioned paths remain available. Preserve response headers and versioned paths at the proxy and keep HTML out of caches.

1. Keep the old image, proxy configuration and UI process. Record the original host port of `qwen_web_ui` (8767 here), the ASR process ID, an existing task ID and the current asset digest. Start the candidate UI on another port, for example `docker run -d --name qwen-web-next -p 127.0.0.1:8768:8766 qwen3-asr-web:1.0.0-rc.1`. Check the file page, example and help on the new port.
2. Change only the port in `qwen_web_ui` to 8768. Keep `qwen_asr` unchanged. Keep a dedicated route for the previous digest as shown below. Run `sudo nginx -t && sudo nginx -s reload`. Leave the ASR process, configuration, models and databases untouched.
3. Refresh through the proxy. Check that assets share one digest, scripts load without 404s, the old task opens and the ASR process ID is unchanged. Verify a new task and final realtime utterance with authorized audio. If loading fails, retry the module, save edits and hard refresh. If necessary, restore the original host port of `qwen_web_ui` (8767 here), check and reload Nginx. Retire the old route and process once old tabs have closed.

Add the temporary location inside `server`, replacing the example digest and port 8767 with the previous UI’s actual values. On rollback, keep an equivalent route for the newer digest pointing to its UI port (8768 here) for tabs still using it.

```nginx
location ^~ /web-ui/assets/v/0123456789abcdef/ {
    proxy_pass http://127.0.0.1:8767;
}
```

**Legacy compatibility**. With API revision `711fe15`, the new UI uses the original history endpoint, searches only loaded filenames and omits pagination. Retention and voiceprint policies are unknown. You can check progress, but cancellation and deletion are disabled because this API cannot distinguish intents. With an old UI and the new API, DELETE without `intent` may still delete a stored-only record. Revision `711fe15` shipped a bundled UI only. Keep that deployment if you need to restore it. For a standalone rollback use the previous standalone image.

An API-only or bundled upgrade replaces the ASR process. Drain tasks, stop the service, back up configuration and data volumes, and retain the models and previous image. Reuse the mounts and startup flags. Save post-upgrade data separately before rollback to avoid overwriting new records with a pre-upgrade snapshot.
