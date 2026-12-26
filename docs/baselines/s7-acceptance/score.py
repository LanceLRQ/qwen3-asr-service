"""按事先固定的 criteria.md 重算 S7。入参为含 samples、baseline、candidate、sync 的目录。"""
from collections import Counter
from itertools import permutations
import json
import math
from pathlib import Path
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "asr-service"))
from app.engines.forced_alignment import valid_words


def tokens(text, zh):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(" " if unicodedata.category(c).startswith("P") else c for c in text)
    return list("".join(text.split())) if zh else text.split()


def edits(ref, hyp):
    # 代价相同按替换、删除、插入顺序回溯，给出每个差异的参考位置（从 0 起）。
    costs = [list(range(len(hyp) + 1))]
    for i, a in enumerate(ref, 1):
        row = [i]
        for j, b in enumerate(hyp, 1):
            row.append(min(costs[-1][j-1] + (a != b), costs[-1][j] + 1, row[-1] + 1))
        costs.append(row)
    diff = []
    i, j = len(ref), len(hyp)
    while i or j:
        if i and j and costs[i][j] == costs[i-1][j-1] + (ref[i-1] != hyp[j-1]):
            i, j = i - 1, j - 1
            if ref[i] != hyp[j]:
                diff.append(["S", i, ref[i], hyp[j]])
        elif i and costs[i][j] == costs[i-1][j] + 1:
            i -= 1
            diff.append(["D", i, ref[i]])
        else:
            j -= 1
            diff.append(["I", i, hyp[j]])
    return diff[::-1]


def measure(name, sample, row, *, with_words=True):
    zh = name.startswith("zh-")
    result = row["result"]
    turns = sample["turns"]
    ref = [t for turn in turns for t in tokens(turn["text"], zh)]
    hyp = tokens(result["full_text"], zh)
    diff = edits(ref, hyp)
    segments = result["segments"]
    issues = []
    if [token for s in segments for token in tokens(s["text"], zh)] != hyp:
        issues.append(["text_coverage"])
    end = 0
    for i, s in enumerate(segments):
        if not (math.isfinite(s["start"]) and math.isfinite(s["end"])
                and end <= s["start"] <= s["end"] <= round(sample["seconds"], 3)):
            issues.append([i, "segment"])
        words_ok = (valid_words(s["text"], s.get("words"), s["start"], s["end"])
                    if with_words else "words" not in s)
        if not words_ok:
            issues.append([i, "words"])
        if not s.get("speaker"):
            issues.append([i, "speaker"])
        end = s["end"]
    if turns and (not segments or not result["full_text"].strip() or result.get("warnings")):
        issues.append(["incomplete"])

    voices = [t["voice"] for t in turns]
    labels = []
    extra = 0
    previous = None
    for i, turn in enumerate(turns):
        votes = Counter()
        # 同一人跨轮连续说话时沿用上一轮的末段标签，每次实际跳变只计一次。
        if i and voices[i] != voices[i-1]:
            previous = None
        for s in segments:
            overlap = min(turn["end"], s["end"]) - max(turn["start"], s["start"])
            if overlap > 0 and s.get("speaker"):
                votes[s["speaker"]] += overlap
                if previous is not None and previous != s["speaker"]:
                    extra += 1
                previous = s["speaker"]
        labels.append(votes.most_common(1)[0][0] if votes else None)
    # 参考最多两人，额外标签计错。用空槽补足被合并的说话人，缺失标签始终算错。
    speakers = set(labels) - {None}
    truth = sorted(set(voices))
    options = sorted(speakers) + [None] * max(0, len(truth) - len(speakers))
    wrong = min(sum(not label or label != mapping[voice] for label, voice in zip(labels, voices))
                for mapping in (dict(zip(truth, perm)) for perm in permutations(options, len(truth))))
    missed = 0
    for i in range(1, len(voices)):
        change = voices[i-1] != voices[i]
        detected = all(labels[i-1:i+1]) and labels[i-1] != labels[i]
        missed += change and not detected
    return dict(client_s=row["client_s"], segments=len(segments),
                words=sum(len(s.get("words", [])) for s in segments), issues=issues,
                **{"cer" if zh else "wer": round(len(diff) / len(ref), 5) if ref else None},
                units=len(ref), errors=len(diff), edits=dict(Counter(d[0] for d in diff)), diff=diff,
                turns="".join(l or "-" for l in labels), wrong_turns=wrong, missing=labels.count(None),
                missed_switches=missed, extra_switches=extra, collapsed=len(truth) > 1 and len(speakers) < 2)


def compare(folder):
    def read(key):
        return json.loads((folder / f"{key}.json").read_text())

    samples = read("samples")
    runs = {k: read(k) for k in ("baseline", "candidate", "sync")}
    for key, run in runs.items():
        assert run["endpoint"] == ("/v2/asr/sync" if key == "sync" else "/v2/asr")
        assert run["samples"].keys() == samples.keys()
    report = {}
    for name, sample in samples.items():
        rows = {k: run["samples"][name] for k, run in runs.items()}
        old = measure(name, sample, rows["baseline"])
        new = measure(name, sample, rows["candidate"])
        equal = rows["candidate"]["result"] == rows["sync"]["result"]
        regressions = [k for k in ("errors", "wrong_turns", "missing", "missed_switches", "extra_switches")
                       if new[k] > old[k]]
        report[name] = dict(baseline=old, candidate=new, regressions=regressions, sync_equal=equal,
                            passed=equal and not regressions and not new["issues"] and not new["collapsed"])
    return report


if __name__ == "__main__":
    metrics = compare(Path(sys.argv[1]))
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    raise SystemExit(0 if all(row["passed"] for row in metrics.values()) else 1)
