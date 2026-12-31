# Daily use of the Qwen3-ASR agent skill

[简体中文](usage.md) | **English**

Tell your agent which service and files it may use. For example, “Use `$qwen3-asr-service` with my existing server. Resume the interviews folder, identify enrolled guests without saving new voices and export SRT with applause.”

## Choose an installation

- **Single file**. Import the original `SKILL.md` URL or copy **Quick help → Agent Skill → Full text**. The agent can call v2 directly, including when the Python helper is absent.
- **Full package**. Download the ZIP under **Quick help → Agent Skill** on a trusted WebUI host. Extract the `qwen3-asr-service` folder into the agent’s skills directory. It includes the instructions, both guides and `scripts/asr.py`. A source checkout contains the same files. Keep the package together when upgrading. Older servers may offer only the single file.

Run the examples from that folder, substituting your paths and IDs. The client needs Python 3.10+ with its standard library. Use `py -3` on Windows if appropriate. Set `ASR_URL` to the approved service root, for example `http://127.0.0.1:8765` (default). Provide `ASR_API_KEY` through a trusted environment. Check where a remote gateway forwards audio. Keep keys out of URLs and command arguments. Use a separate output folder per batch and keep it private.

## Batch transcription

```bash
python3 scripts/asr.py status
python3 scripts/asr.py transcribe ./meetings --recursive --preview
python3 scripts/asr.py transcribe ./meetings --recursive --diarize --words --format txt,md,srt,vtt --resume -o ./asr-output
```

Preview runs locally, reports file counts, sizes, known durations and tracks, and creates no tasks. Pass multiple files or directories. Add `--recursive` for subdirectories. WAV, MP3, FLAC, AAC and AMR can be uploaded directly. Some durations may be unknown without FFprobe. M4A, OGG, WMA and Opus require FFprobe to check tracks. Video and explicit track selection require FFprobe and FFmpeg. For multiple tracks, choose one with `--track`. If the track cannot be selected, the upload stops.

The client queues one file at a time. Omit `--language` to detect the language, or use, for example, `--language zh`. `--max-segment` accepts 1–30 seconds. Omitted alignment and speaker options use the server defaults. `--no-words` and `--no-diarize` turn off the corresponding options. The default formats are TXT and SRT. Markdown includes timestamps. Optional JSON retains the original server response, potentially including identities.

Each input has its own output folder. `report.md` lists the last run. `manifest.json` stores task IDs and progress. Keep it in place. The service, full source path, file contents, track and request parameters determine reuse. Moving an input or changing ASR settings can create a new task. Existing exports with different content are protected. Use a new output folder for a separate export.

- Repeat the same command with `--resume` to skip completed exports and poll existing IDs. `--wait` limits polling per task in seconds, default 3600. A pending task or an uncertain submission pauses the batch. Exit codes are 0 for success, 1 for incomplete work or a runtime error, 2 for invalid usage.
- On `unconfirmed`, use `tasks list` and `tasks get TASK_ID` to verify the filename, submission time and result. Extracted tracks have a `.flac` extension on the server. Stop if a matching name is the only evidence.
- Once verified, pass just that file with `--recover TASK_ID`, the original options and output folder. The client checks the ID and upload name, records the ID and polls without uploading. Resume the original batch with `--resume`.
- Use `--retry-failed` only after reviewing failed, cancelled or missing jobs. It cannot resubmit an unconfirmed upload.
- Check warnings even on success. Silence may yield empty text. A missing speaker label or timestamp can affect only part of a result.

## Voiceprints

```bash
python3 scripts/asr.py speakers list
python3 scripts/asr.py speakers get PERSON_ID
python3 scripts/asr.py speakers identify guest.wav
python3 scripts/asr.py transcribe meeting.wav --identify --format srt,txt -o ./identified
```

Use `--diarize` for anonymous labels within one recording. To match a single clear speaker without enrolling anyone, use `speakers identify`. An unmatched sample remains anonymous. All library operations require a key. For multi-speaker matching, `--identify` checks whether offline automatic enrollment is off. With unknown or enabled policy it stops. Use `--allow-enroll` only with permission to enroll **all** affected speakers.

Before saving any sample, check the service’s `speaker_store_audio` policy, the target identity and the subject’s consent. Use clear single-speaker recordings. The default minimum is three seconds of speech per file after voice activity detection. The following commands write to the shared library.

```bash
python3 scripts/asr.py speakers enroll --name Guest --consent one.wav two.wav
python3 scripts/asr.py speakers add PERSON_ID three.wav --consent
python3 scripts/asr.py speakers update PERSON_ID --name Guest --note "Interview"
```

Use the returned ID for subsequent operations. Renaming a person affects future recognition. A transcript nickname stays local. Only after verifying the target and obtaining explicit deletion authorization, use `speakers remove PERSON_ID TEMPLATE_ID --confirm` to remove a template or `speakers delete PERSON_ID --confirm` to permanently remove the person. Removing the last template leaves the last centroid active.

## Sound events

```bash
python3 scripts/asr.py events talk.wav --label Applause --label Laughter --format csv,json,srt --clips -o ./sounds
python3 scripts/asr.py transcribe talk.wav --events --scene-preset live --format srt,json -o ./talk
```

`events` runs tagging without transcription or task history. Omit `--label` for all events. Repeat `--label` for each complete name, ignoring case. Keep commas within a name, for example `--label "Narration, monologue"`. JSON includes selected events, the available scene timeline and counts with union durations in milliseconds. CSV includes confidence. SRT provides timed labels. `--clips` requires FFmpeg and makes one WAV per match. Empty events and unavailable tagging have different meanings.

For speech with events, `transcribe --events` uses events already returned by ASR. `--label` selects specific events and also enables timed event captions. Choose `balanced`, `live` or `music` for the scene preset. Overlapping sounds can coexist.

## Video subtitles

```bash
python3 scripts/asr.py transcribe interview.mkv --preview
python3 scripts/asr.py transcribe interview.mkv --track 1 --words --diarize --label Applause --label Laughter --format srt,vtt --video soft -o ./captions
```

Audio tracks start at 0. The example selects the second track. Inspect the preview first. When multiple tracks exist the client requires an explicit selection. It extracts mono FLAC locally, uploads only the audio, and applies the audio start offset relative to the container. The source remains unchanged.

SRT and WebVTT sidecars use the original sentence text. Valid word times can refine cue boundaries. A missing or invalid word range falls back to the sentence. Untimed lines stay in TXT or Markdown. Check warnings for overlaps, invalid bounds or clipping. Raw JSON and server history keep the extracted audio timeline. Retain the local batch for the video offset.

On resume, keep the track, event and video options unchanged to reuse the existing MKV when adding export formats.

Omit `--video` for sidecars only. `--video soft` copies video and audio into a new MKV with a selectable subtitle track. `--video burn` re-encodes video with subtitles and requires FFmpeg with libass, libx264 and suitable fonts.

## Task history

```bash
python3 scripts/asr.py tasks list --status completed --filename meeting --since 2026-01-01 --until 2026-01-31 --limit 0
python3 scripts/asr.py tasks get TASK_ID
python3 scripts/asr.py tasks export TASK_ID OTHER_ID --format txt,srt,vtt -o ./history
```

Listings show up to 50 matches by default. Dates include both endpoints and use the service’s recorded creation date. `--limit 0` follows all available pages. Old services expose only a limited window. History can expire. Synchronous transcription creates no task. Server history cannot be relied on to recover the original media.

Only `tasks export` accepts multiple IDs. Cancel or delete one task at a time, verifying authorization and the result of each operation. Use `tasks cancel TASK_ID --confirm` to request cancellation and check the returned status again if still active. Only use `tasks delete TASK_ID --confirm` for authorized permanent deletion of archived records marked `can_delete=true`. The client refuses both operations on legacy services that do not distinguish cancellation from deletion.
