"""当前本地后端和 CPU 远端网关的跨阶段回归。历史版本的原始断言见各阶段目录。"""
import argparse
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import sys
import time

BASE = Path(__file__).resolve().parent
S7 = BASE / "s7-acceptance"
sys.path.insert(0, str(S7))
from gateway import client, transcribe
from score import compare, measure


def check_standard(result, original, turns):
    # S5 四份标准样本恰好每轮一段。只允许 S6 去掉误报、S7 修正匿名标签。
    expected = dict(original)
    assert expected.pop("warnings") == ["with_punc"]
    expected["speakers"] = list(dict.fromkeys(turns))
    expected["segments"] = [dict(segment, speaker=label)
                            for segment, label in zip(original["segments"], turns, strict=True)]
    assert result == expected, "与 S5 的差异超出已验收的标点提示和说话人修正"


def run(http, service, args):
    samples = json.loads((S7 / "samples.json").read_text())
    metrics = compare(S7)
    assert metrics == json.loads((S7 / "metrics.json").read_text())
    assert all(item["passed"] for item in metrics.values())
    original = json.loads((BASE / "s5-offline/async-20907e2.json").read_text())
    health = http.get("/v2/health").raise_for_status().json()
    caps = http.get("/v2/capabilities").raise_for_status().json()
    assert caps == health["capabilities"] and caps["mode"] == args.mode
    remote = args.mode == "remote"
    if remote:
        assert health["device"] == "cpu" and health["model_size"] is None
    else:
        assert health["device"] == "cuda" and health["model_size"] == "1.7b"
    aligned = not args.missing_aligner
    assert caps["speaker_labels"] and health["align_enabled"] == caps["word_timestamps"] == aligned
    feature = caps["features"]["word_timestamps"]
    assert feature["native"] == (None if remote else aligned)
    assert feature["auxiliary"] == ("aligner" if aligned else None)
    assert caps["stream"]["word_timestamps"] == (args.mode == "standard" and aligned)
    if args.mode == "vllm":
        vad = {"native": False, "auxiliary": "silero+energy", "can_disable": False}
        assert caps["features"]["vad"] == caps["stream"]["features"]["vad"] == vad
    if service:
        assert all(caps[k] == v for k, v in service.capabilities.items())

    def count():
        return http.get("/v2/tasks").raise_for_status().json()["total"]

    report = {}
    for name, sample in samples.items():
        silent = not sample["turns"]
        path = args.audio / f"{name}.wav"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sample["sha256"], name
        reference = metrics[name]["candidate"]
        # 纯静音、纯噪声在对齐器不可用时也不应产生正文或缺项提示。
        requested = [True] if service else [False]
        if not service and (aligned or name == "short" or silent):
            requested.append(True)
        for words in requested:
            case = f"{name}/words={words}"
            fields = dict(language="zh" if name.startswith("zh-") else "en", with_words=words, diarize=True)
            if service:
                fields["with_punc"] = True
            before = count()
            start = time.monotonic()
            result = transcribe(http, path, sync=True, **fields)
            elapsed = time.monotonic() - start
            assert count() == before, case
            assert transcribe(http, path, **fields) == result, case
            if service:
                assert service.transcribe(path, **fields) == result, case
                task = service.tasks.wait_done(service.submit(path, **fields), timeout=600)
                assert task and task["status"] == "completed" and task["result"] == result, case
                if name in original:
                    check_standard(result, original[name], reference["turns"])
            assert count() == before + 1, case
            assert hashlib.sha256(path.read_bytes()).hexdigest() == sample["sha256"], case
            assert result["align_enabled"] == caps["word_timestamps"], case
            if args.mode == "vllm":
                assert result["full_text"] == "".join(s["text"] for s in result["segments"]), case
            expected_warnings = ["with_words"] if words and not aligned and not silent else []
            assert result.get("warnings", []) == expected_warnings, case
            # S7 的完整性检查要求无告警。权重故障用例已单独核对该提示。
            row = dict(result=dict(result, warnings=[]), client_s=round(elapsed, 3))
            measured = measure(name, sample, row, with_words=words and aligned)
            assert not measured["issues"] and not measured["collapsed"], (case, measured)
            if silent:
                assert result["full_text"] == "" and result["segments"] == [] and not result.get("speakers"), case
            else:
                assert result["speakers"] == list(dict.fromkeys(measured["turns"])), case
            for key in ("errors", "wrong_turns", "missing", "missed_switches", "extra_switches"):
                assert measured[key] <= reference[key], (case, key, measured[key], reference[key])
            report[case] = dict(measured, warnings=expected_warnings)
            print(case, measured["turns"], measured["words"], "OK", flush=True)
            if aligned and words and name in ("short", "zh-short"):
                # 单人短句的原始词时间固定，显式限长只能改变分段。
                expected = [w for seg in result["segments"] for w in seg["words"]]
                for limit in (1, 2, 5, 30):
                    key = f"{case}/max_segment={limit}"
                    before = count()
                    start = time.monotonic()
                    limited = transcribe(http, path, sync=True, max_segment=limit, **fields)
                    elapsed = time.monotonic() - start
                    assert count() == before, key
                    assert transcribe(http, path, max_segment=limit, **fields) == limited, key
                    assert count() == before + 1, key
                    assert limited["full_text"] == result["full_text"], key
                    segments = limited["segments"]
                    assert [w for s in segments for w in s.get("words", [])] == expected, key
                    assert all(s["end"] - s["start"] <= limit + .001 or len(s["words"]) == 1
                               for s in segments), key
                    row = measure(name, sample, dict(result=limited, client_s=round(elapsed, 3)))
                    assert not row["issues"] and row["turns"] == measured["turns"], (key, row)
                    report[key] = row
                    print(key, row["segments"], row["words"], "OK", flush=True)
    disabled = transcribe(http, args.audio / "dialogue.wav", sync=True, language="en",
                          with_words=False, diarize=False)
    assert disabled["full_text"] and disabled["segments"] and not disabled.get("warnings")
    assert "speakers" not in disabled
    assert all("words" not in s and "speaker" not in s for s in disabled["segments"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["standard", "vllm", "remote"])
    parser.add_argument("audio", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--missing-aligner", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("回归验证需要开启 Python 断言")
    context = nullcontext()
    if args.mode == "standard" and not args.missing_aligner:
        from app.offline import open_offline
        context = open_offline(["--config", str(BASE / "s1-standard-gpu/config.yaml")])
    with client() as http, context as service:
        results = run(http, service, args)
    args.out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
