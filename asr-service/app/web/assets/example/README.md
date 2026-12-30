# 设计评审短对话 / Design review

## 来源 / Source

`review.wav` 是本项目为 WebUI 预览编写的三句英文对话，使用卡内基梅隆大学的
[CMU Flite 2.2](https://github.com/festvox/flite/tree/v2.2) 内置音色 `slt` 和 `rms` 离线合成。
三句按 A、B、A 排列，句间各插入 800 ms 静音。`review.json` 保存原台词和拼接时的片段边界。
制作示例时未调用语音识别服务，也未采集用户录音。示例不包含 Flite 引擎或声库。

The project wrote three English lines for the WebUI preview and synthesized `review.wav`
offline with Carnegie Mellon University’s CMU Flite 2.2 and its built-in `slt` and `rms`
voices. The speakers alternate A, B, A with 800 ms of silence between lines.
`review.json` contains the original script and the clip boundaries used during assembly.
No ASR service or user recordings were used to create the example. The Flite engine
and voice databases are not bundled.

## 许可范围 / License scope

本项目的 MIT 许可涵盖原创台词和参考稿。对合成音频，该许可仅适用于本项目有权许可的部分。
Flite 2.2 的 [COPYING](https://github.com/festvox/flite/blob/v2.2/COPYING) 载明软件及随附文件的许可条件，
未单独规定合成音频的再分发条款。署名仅说明来源，不代表上游作者为本项目背书。

The project’s MIT license covers the original dialogue and reference transcript.
For the audio, it applies only to rights the project can grant. Flite 2.2’s COPYING
file covers the software and accompanying files. It does not specify separate
redistribution terms for synthesized audio. Attribution does not imply endorsement
by the upstream authors.

## 文件信息 / File details

- 英语 / English · PCM 16-bit mono · 16,000 Hz · 10.225 s
- SHA-256 `76df741d1443839bec7d8b4fff26aaf15d7b157e26ff3f601909e8c17482f98f`
