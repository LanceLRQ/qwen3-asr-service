"""离线与实时分别声明可用来源。单次推理的缺项不修改装配信息。"""


def feature_sources(*, vad, punctuation, word_timestamps, restore=False,
                    align=False, speaker=False, partial=False):
    def feature(native=False, auxiliary=None, can_disable=False):
        return {"native": native, "auxiliary": auxiliary, "can_disable": can_disable}

    return {
        # 离线 vLLM 仅在说话人处理时用能量 VAD，增量流的能量端点始终启用。
        "vad": feature(auxiliary=vad, can_disable=vad == "energy" and not partial),
        "punctuation": feature(punctuation, "punc" if restore else None,
                               can_disable=punctuation is False and restore),
        "word_timestamps": feature(word_timestamps, "aligner" if align else None, can_disable=True),
        "speaker_labels": feature(auxiliary="speaker" if speaker else None, can_disable=True),
        "partial_results": feature(partial),
    }


def ignored_incremental_option(key, value):
    """增量后端保留原生标点，未启用的辅助输出无需再关闭。"""
    if key in ("with_words", "diarize", "identify_speakers", "return_speaker_id", "noise_filter"):
        return value is not None and value is not False
    if key == "with_punc":
        return value is False
    return value is not None
