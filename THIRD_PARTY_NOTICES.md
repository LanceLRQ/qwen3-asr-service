# Third-Party Notices / 第三方组件声明

本项目（qwen3-asr-service）采用 [MIT 许可](LICENSE)。第三方组件各自适用其上游许可。
随源码内置的组件保留各自的版权与许可声明。运行时下载的模型权重不随仓库分发。

This project (qwen3-asr-service) uses the [MIT license](LICENSE). Third-party components
remain subject to their respective licenses. Vendored components retain their copyright
and license notices. Model weights are downloaded at runtime and are not bundled here.

---

## WebUI sample recording / WebUI 示例录音

[`review.wav` and `review.json` / 示例文件与来源记录](asr-service/app/web/assets/example/README.md)

WebUI 的英文对话由本项目编写，使用卡内基梅隆大学的 [CMU Flite 2.2](https://github.com/festvox/flite/tree/v2.2)
及其内置音色 [`slt`](https://github.com/festvox/flite/blob/v2.2/lang/cmu_us_slt/cmu_us_slt.c)
和 [`rms`](https://github.com/festvox/flite/blob/v2.2/lang/cmu_us_rms/cmu_us_rms.c) 离线合成。
示例随附合成音频和参考稿，未采集用户录音，也未打包 Flite 引擎或声库。

Flite 的 [COPYING](https://github.com/festvox/flite/blob/v2.2/COPYING) 载明软件及随附文件的许可条件，
未单独规定合成音频的再分发条款。本项目的 MIT 许可涵盖原创台词和参考稿。
对合成音频，该许可仅适用于本项目有权许可的部分。署名仅说明来源，不代表上游作者为本项目背书。

The project wrote the English dialogue and synthesized it offline with Carnegie Mellon
University’s CMU Flite 2.2 and its built-in `slt` and `rms` voices. The example bundles
the synthetic audio and reference transcript. No user recordings were collected.
The Flite engine and voice databases are not bundled.

Flite’s COPYING file covers the software and accompanying files. It does not specify
separate redistribution terms for synthesized audio. The project’s MIT license covers
the original dialogue and reference transcript. For the audio, it applies only to
rights the project can grant. Attribution does not imply endorsement by the upstream authors.

---

## Vendored source / 随源码内置

### IBM Plex Sans Variable (Latin)
- Path: `asr-service/app/web/assets/vendor/ibm-plex/`
- Source: https://www.npmjs.com/package/@fontsource-variable/ibm-plex-sans/v/6.0.1
- License: SIL Open Font License 1.1 (see `OFL.txt` in the same directory)
- Usage: WebUI 本地字体，拉丁字符和数字。

### CAM++ speaker model (3D-Speaker)
- Path: `asr-service/app/engines/campplus/`
- Source: https://github.com/modelscope/3D-Speaker
- License: Apache License 2.0
- Usage: 说话人 embedding 网络结构（DTDNN），纯 torch 推理。

### PANNs CNN14 audio tagging model
- Path: `asr-service/app/engines/panns/`
- Source: https://github.com/qiuqiangkong/audioset_tagging_cnn
- License: MIT License
- Reference: Q. Kong et al., "PANNs: Large-Scale Pretrained Audio Neural Networks for
  Audio Pattern Recognition", IEEE/ACM TASLP, 2020.
- Usage: 通用音频事件标注网络结构（去训练期算子），纯 torch 推理。

### AudioSet class labels / 类目表
- Path: `asr-service/app/data/audioset_labels.csv`（527 类）、`asr-service/app/data/yamnet_labels.csv`（521 类）
- Source: Google AudioSet ontology (https://research.google.com/audioset/)
- License: Creative Commons Attribution 4.0 International (CC-BY-4.0)
- Citation: J. F. Gemmeke et al., "Audio Set: An ontology and human-labeled dataset for
  audio events", ICASSP, 2017.

---

## Python dependencies / 运行依赖（pip，不随仓库分发）

| Component | License | Used for |
|-----------|---------|----------|
| torch / torchaudio | BSD-3-Clause | 模型推理 |
| torchlibrosa | MIT | PANNs logmel 前端（1:1 复现官方精度） |
| librosa | ISC | 音频重采样 |
| funasr | MIT | VAD / 标点 / 对齐模型加载 |
| silero-vad | MIT | vLLM 离线与实时语音检测，使用 Python 包内的 TorchScript 权重 |
| tflite-runtime / ai-edge-litert | Apache-2.0 | YAMNet 推理（可选依赖，requirements-yamnet.txt） |
| [wetext](https://pypi.org/project/wetext/0.2.1/) / [kaldifst](https://pypi.org/project/kaldifst/1.9.2/) | Apache-2.0 | 中文离线逆文本规范化 / Chinese ITN (requirements-itn.txt) |

---

## Model weights / 模型权重（运行时下载，不随仓库分发）

| Model | Source | License |
|-------|--------|---------|
| Qwen3-ASR / Qwen3-ForcedAligner | HuggingFace / ModelScope `Qwen/*` | Apache-2.0 |
| FSMN-VAD / CT-Transformer 标点 / CAM++ 权重 | ModelScope `iic/*` | Apache-2.0 |
| PANNs CNN14 16k 权重 | Zenodo record 3987831 (`Cnn14_16k_mAP=0.438.pth`) | Apache-2.0 |
| PANNs CNN14 32k 权重 | HuggingFace `nicofarr/panns_Cnn14` | Apache-2.0 |
| YAMNet TFLite | HuggingFace `thelou1s/yamnet`（Google 官方 TFLite） | Apache-2.0 |

> 各模型权重的许可以其发布方页面为准；本项目仅在运行时按需下载，不再分发。
