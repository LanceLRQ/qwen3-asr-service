# 用 Agent 处理日常音视频

**简体中文** | [English](usage_EN.md)

先告诉 Agent 可以访问哪个服务、哪些文件，以及你需要的结果。例如「用 `$qwen3-asr-service` 连接已有服务，继续处理访谈目录。只匹配已登记的嘉宾，不新增声纹。生成带掌声的 SRT 字幕。」

## 选择安装方式

- **单文件**。沿用 `SKILL.md` 地址导入，或在**快速帮助 → Agent Skill → 全文**复制。即使没有脚本，Agent 也可以按文件里的 v2 接口说明操作。
- **完整包**。从受信任的 WebUI 的**快速帮助 → Agent Skill** 下载 ZIP，把解压出的 `qwen3-asr-service` 文件夹放到 Agent 技能目录。包含指令、中英文手册和 `scripts/asr.py`。也可直接用仓库里的同名目录。升级时整套替换并保留旧副本。旧版服务可能只提供单文件。

以下命令从 Skill 目录运行，示例路径和编号请替换为实际值。客户端仅需 Python 3.10 及以上版本的标准库，Windows 可将 `python3` 换成 `py -3`。将 `ASR_URL` 设为获准访问的服务根地址，默认 `http://127.0.0.1:8765`。通过受信任环境提供 `ASR_API_KEY`，不要把密钥写进 URL 或命令参数。使用远端网关前先核实音频去向。每个批次使用独立的非公开输出目录。

## 批量转写

```bash
python3 scripts/asr.py status
python3 scripts/asr.py transcribe ./meetings --recursive --preview
python3 scripts/asr.py transcribe ./meetings --recursive --diarize --words --format txt,md,srt,vtt --resume -o ./asr-output
```

预览只在本地统计数量、大小、已知时长和音轨，不产生任务。可传入多个文件和目录，`--recursive` 包含子目录。WAV、MP3、FLAC、AAC 和 AMR 可直接上传，没有 FFprobe 时部分时长未知。M4A、OGG、WMA 和 Opus 需要 FFprobe 检查音轨。视频和显式选轨需要 FFprobe 和 FFmpeg。多音轨必须用 `--track` 选定一条，无法选轨时停止上传。

客户端逐个提交文件。省略 `--language` 由服务识别语言，或用 `--language zh` 提示中文。`--max-segment` 可设为 1 到 30 秒。未指定词时间和分人时沿用服务设置，`--no-words` 和 `--no-diarize` 可显式关闭。默认输出 TXT 和 SRT。Markdown 含时间，选用 JSON 会保存服务原始结果，可能包含身份信息。

每份文件有独立输出目录。`report.md` 汇总最近一次执行情况，`manifest.json` 保存任务号和进度，请保留。服务地址、源文件完整路径、文件内容、音轨和请求参数共同决定能否复用。移动源文件或更改识别参数可能产生新任务。已有导出内容不同时不会覆盖，另行导出可选择新目录。

- 同一条命令带 `--resume` 会跳过已导出的文件，已有任务号优先续查。`--wait` 设置每个任务的轮询等待秒数，默认 3600。任务仍在处理或提交结果不明时暂停后续上传。退出码 0 表示成功，1 表示未全部完成或运行失败，2 表示参数错误。
- 遇到 `unconfirmed` 时，用 `tasks list` 和 `tasks get TASK_ID` 核对文件名、提交时间和结果。提取的音轨在服务端以 `.flac` 结尾。仅凭同名无法确认时停止。
- 确认对应关系后，保留原参数和输出目录，单独指定该文件并加 `--recover TASK_ID`。客户端核对任务号和上传文件名，保存编号并续查，不上传文件。再用原批次命令加 `--resume` 继续。
- 确认需要重跑时，`--retry-failed` 只重提失败、取消或找不到的任务，无法重传回执不明的文件。
- 完成后检查服务提示。正常静音可能没有正文，声纹、分人或对齐失败也可能只影响部分片段。

## 声纹管理

```bash
python3 scripts/asr.py speakers list
python3 scripts/asr.py speakers get PERSON_ID
python3 scripts/asr.py speakers identify guest.wav
python3 scripts/asr.py transcribe meeting.wav --identify --format srt,txt -o ./identified
```

同一份录音内区分说话人只需 `--diarize`。单人清晰录音用 `speakers identify` 做独立匹配，不写库。未匹配时保留匿名。声纹库操作均需密钥。多人匹配 `--identify` 会先检查离线自动登记策略。开启或未知时默认停止，只有获准登记所有相关人员时才可加 `--allow-enroll`。

保存样本前核对 `speaker_store_audio` 音频留存策略、目标人员和本人同意情况。每个文件只包含一个人，默认要求去除静音后至少有 3 秒有效语音。以下操作会写入共享声纹库。

```bash
python3 scripts/asr.py speakers enroll --name Guest --consent one.wav two.wav
python3 scripts/asr.py speakers add PERSON_ID three.wav --consent
python3 scripts/asr.py speakers update PERSON_ID --name Guest --note "Interview"
```

后续操作使用返回的 ID。改名影响以后的识别结果，单份稿件的临时称呼不应写入声纹库。核实对象并获得明确删除授权后，`speakers remove PERSON_ID TEMPLATE_ID --confirm` 移除指定模板，`speakers delete PERSON_ID --confirm` 永久删除该人员。仅移除最后一个模板仍会保留上一次的声纹质心。

## 声音事件

```bash
python3 scripts/asr.py events talk.wav --label Applause --label Laughter --format csv,json,srt --clips -o ./sounds
python3 scripts/asr.py transcribe talk.wav --events --scene-preset live --format srt,json -o ./talk
```

`events` 只做声音标注，不转写、不生成历史任务。不传 `--label` 时保留全部事件。每个标签用一次 `--label`，忽略大小写，按完整名称匹配。标签内的逗号要保留，例如 `--label "Narration, monologue"`。JSON 包含筛选出的事件、可用的场景时间线、出现次数及合并重叠区间后的持续毫秒数。CSV 含置信度，SRT 可作事件字幕。`--clips` 需要 FFmpeg，每个匹配区间截取一份 WAV。空事件列表表示未检出，未启用标注会单独报错。

需要同时转写时，`transcribe --events` 使用转写结果自带的事件。`--label` 可限定事件并同时启用事件字幕。场景预设可选 `balanced`、`live` 或 `music`。多个声音可同时出现。

## 视频字幕

```bash
python3 scripts/asr.py transcribe interview.mkv --preview
python3 scripts/asr.py transcribe interview.mkv --track 1 --words --diarize --label Applause --label Laughter --format srt,vtt --video soft -o ./captions
```

音轨从 0 编号。示例使用第二条音轨。先预览，多音轨必须明确指定。工具在本地提取单声道 FLAC，只上传音频。字幕按音轨相对容器起点的偏移校准，保留原视频。

外挂 SRT、VTT 保留原句文本，可靠的词时间用于细化字幕边界。词时间无效或缺失时用句时间。无有效区间的文字保留在 TXT 或 Markdown，检查报告中的重叠、时间异常和越界截断提示。原始 JSON 和服务端历史使用提取后音频的时间轴，视频偏移保存在本地批次。

续跑时保留相同的选轨、事件和视频参数，仅增加导出格式会复用已生成的 MKV。

不传 `--video` 只生成外挂文件。`--video soft` 将原视频、音轨和可开关字幕封装到新的 MKV。`--video burn` 生成带硬字幕的新 MKV，需要支持 libass、libx264 的 FFmpeg 和适合字幕语言的字体。

## 历史任务

```bash
python3 scripts/asr.py tasks list --status completed --filename meeting --since 2026-01-01 --until 2026-01-31 --limit 0
python3 scripts/asr.py tasks get TASK_ID
python3 scripts/asr.py tasks export TASK_ID OTHER_ID --format txt,srt,vtt -o ./history
```

默认最多返回 50 条匹配记录，按服务记录的创建日期筛选，包含起止两天。`--limit 0` 遍历所有可用页。旧服务只能搜索可见窗口。历史可能过期，同步转写没有任务号，服务端也不保证留存源文件。

`tasks export` 可传多个编号。取消和删除每次只接受一个任务号，逐项核对授权和执行结果。`tasks cancel TASK_ID --confirm` 请求取消，仍在处理时继续查询。仅获得永久删除授权且已归档记录的 `can_delete=true` 时使用 `tasks delete TASK_ID --confirm`。旧服务不能明确区分取消与删除时，两项操作都拒绝执行。
