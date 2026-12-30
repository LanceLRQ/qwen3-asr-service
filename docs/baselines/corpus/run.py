"""对已启动的 v2 服务执行固定语料回归。"""
import argparse
from datetime import datetime, timezone
import hashlib
from itertools import chain
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "asr-service"))
from audio import prepare
from checks import inspect_result
import specials

PLAN = json.loads((HERE / "samples.json").read_text(encoding="utf-8"))


def select(profile, section="samples"):
    return [s for s in PLAN[section] if profile == "benchmark" or s["group"] == "quick"]


def speaker_turns(segments):
    """按正文位置记录换人，避免同一人的重新分句被记为换人。"""
    turns = []
    offset = 0
    for segment in segments:
        label = segment.get("speaker") or "?"
        if not turns or label != turns[-1][0]:
            turns.append((label, offset))
        offset += len(segment["text"])
    return turns


def changes(before, after):
    fields = {
        "正文": lambda r: r["full_text"],
        "语言": lambda r: r.get("language"),
        "分段": lambda r: [s["text"] for s in r["segments"]],
        "段时间": lambda r: [(s["start"], s["end"]) for s in r["segments"]],
        "词时间": lambda r: [w for s in r["segments"] for w in s.get("words") or []],
        "说话人": lambda r: (r.get("speakers"), speaker_turns(r["segments"])),
        "提示": lambda r: sorted(r.get("warnings", [])),
    }
    return [name for name, value in fields.items() if value(before) != value(after)]


def special_changes(kind, before, after):
    if kind == "diarization":
        return changes(before, after)
    if kind == "speaker":
        return ["命中关系"] if before["matched"] != after["matched"] else []
    changed = []
    for key, label in [("audio_events", "事件"), ("scene_timeline", "场景")]:
        old, new = before.get(key) or [], after.get(key) or []
        if [s["label"] for s in old] != [s["label"] for s in new]:
            changed.append(label + "标签")
        elif [(s["start_ms"], s["end_ms"]) for s in old] != [(s["start_ms"], s["end_ms"]) for s in new]:
            changed.append(label + "时间")
    return changed


def markdown(report):
    cases, times = report["cases"], report["timing"]
    context = report["context"]
    failures = [row for row in cases if row["issues"]]
    warnings = [row for row in cases if row["warnings"]]
    changed = [row for row in cases if row["changes"]]
    lines = [
        f'# {context["profile"].capitalize()} 服务回归',
        '',
        f'{report["started"]}，{context["mode"]}，{context["device"]}，{context["asr_backend"]}，'
        f'{context["model_size"] or "上游未声明大小"}。',
        '',
        f'共 {len(cases)} 条，异常 {len(failures)} 条，服务提示 {len(warnings)} 条，输出变化 {len(changed)} 条。',
        '正文、时间和说话人变化供排查。仅协议及完整性异常判失败。',
        '',
        f'准备 {times["prepare_s"]:.2f} 秒，预热 {times["warmup_s"]:.2f} 秒。'
        '下表统计预热后串行请求的客户端耗时，包含上传和接收响应。请求失败时不计算 RTF 和分位数。',
        '',
        '| 记录 | 音频秒数 | 请求总秒数 | RTF | P50 秒 | P95 秒 |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for label, t in [('本次', times), ('历史', report.get('baseline_timing'))]:
        if t:
            metrics = [t[k] for k in ("audio_s", "client_s", "rtf", "p50_s", "p95_s")]
            lines.append(f'| {label} | ' + ' | '.join(str(v) if v is not None else '未统计' for v in metrics) + ' |')
    lines.append('')
    if report["baseline"]:
        lines.append(f'对比基线 `{report["baseline"]}`。')
        if "delta_s" in report:
            lines.append(f'请求总耗时变化 {report["delta_s"]:+.3f} 秒。')
    else:
        lines.append("没有同档、同配置的通过记录。" + ("本次作为后续基线。" if report["passed"] else "本次不作为基线。"))
        if report["s7_reference"]:
            lines.append("仅对 S7 样本另与归档 sync.json 核对输出，归档运行环境不同，不对比速度。")
    if failures or warnings:
        lines += ["", "## 需排查的样本", ""]
        for row in cases:
            details = row["issues"] + row["warnings"]
            if not details:
                continue
            result = row.get("result", {})
            segments = result.get("segments", [])
            if "with_words" in row["warnings"]:
                missing = sum(not s.get("words") for s in segments)
                details.append(f"{missing}/{len(segments)} 段缺少词时间")
            if "diarize" in row["warnings"]:
                labels = {s["speaker"] for s in segments if s.get("speaker")}
                details.append(f'返回 {len(result.get("speakers", []))} 个说话人，分段标出 {len(labels)} 个')
            lines.append(f'- {row["case"]:03d} `{row["dataset"]}` `{row["id"]}`，' + "，".join(details))
    suite = report["specials"]
    rows = suite["cases"]
    lines += ["", "## 说话人和声音事件专项", ""]
    if rows:
        lines.append(f'另测 {len(rows)} 项，异常 {sum(bool(r["issues"]) for r in rows)} 项。'
                     f'含专项加载共 {suite["elapsed_s"]} 秒，未计入 ASR 耗时。')
        if suite["context"].get("local"):
            lines.append("身份与事件使用测试进程内的 v2 路由和内存中的匿名参照。")
    if suite["baseline"]:
        lines.append(f'专项基线 `{suite["baseline"]}`，当时耗时 {suite["baseline_elapsed_s"]} 秒，'
                     f'本次变化 {sum(bool(r["changes"]) for r in rows)} 项。')
    elif rows:
        lines.append("尚无可比的专项记录。")
    for reason in suite["skipped"]:
        lines.append(f'- 跳过 {reason}')
    if context["options"]["diarize"]:
        for row in cases:
            if row["id"] not in ("dialogue", "zh-dialogue") and row["dataset"] != "multitalk":
                continue
            segments = row.get("result", {}).get("segments", [])
            turns = [label for label, _ in speaker_turns(segments)]
            label = " → ".join(turns) if row["dataset"] == "s7" else f'{len(turns)} 轮，{turns.count("?")} 轮缺标签'
            lines.append(f'- 复用 {row["case"]:03d} `{row["id"]}` 的分人结果，{label or "无分段"}')
    if rows:
        lines += ["", "| 专项 | 样本 | 请求秒数 | 结果 | 异常 | 变化 |", "|---|---|---:|---|---|---|"]
        kinds = {"speaker": "身份", "event": "事件", "diarization": "分人"}
        for row in rows:
            values = [kinds[row["kind"]], row["id"], row["client_s"], row["summary"],
                      "、".join(row["issues"]), "新增" if row.get("new") else "、".join(row["changes"])]
            lines.append("| " + " | ".join(str(v).replace("|", "\\|").replace("\n", " ") for v in values) + " |")
    lines += ['', '## 样本明细', '', '| 编号 | 数据集 | 标识 | 音频秒数 | 耗时秒数 | 段数 | 状态 | 服务提示 | 变化 |',
              '|---:|---|---|---:|---:|---:|---|---|---|']
    for row in cases:
        values = [row["case"], row["dataset"], row["id"], round(row["seconds"], 3), row["client_s"],
                  len(row.get("result", {}).get("segments", [])), "、".join(row["issues"]) or "通过",
                  "、".join(row["warnings"]), "、".join(row["changes"])]
        lines.append("| " + " | ".join(str(v).replace("|", "\\|").replace("\n", " ") for v in values) + " |")
    return "\n".join(lines) + "\n"


def evaluate(http, args, samples, paths, extra, special_paths, prepare_s):
    health = http.get("/v2/health").raise_for_status().json()
    caps = health["capabilities"]
    if health["status"] != "ready" or not caps["offline_api"]:
        raise ValueError("服务未就绪或未启用离线转写")
    options = dict(with_words=caps["word_timestamps"], diarize=caps["speaker_labels"], max_segment=5)
    context = {k: health.get(k) for k in ("mode", "device", "model_size", "asr_backend", "vad_backend",
                                          "punc_enabled", "punc_backend", "audio_tagging_enabled")}
    context.update(profile=args.profile, options=options, features=caps.get("features"),
                   samples_sha256=hashlib.sha256(json.dumps(samples, sort_keys=True).encode()).hexdigest())
    key = hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()[:12]
    reports = args.work_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    suffix = f"-{args.profile}-{key}"

    def history():
        candidates = [args.baseline] if args.baseline else sorted(reports.glob(f"*{suffix}.json"))
        for path in candidates:
            prior = json.loads(path.read_text(encoding="utf-8"))
            if (prior.get("context") == context and prior.get("passed") and
                    [r["case"] for r in prior["cases"]] == [s["case"] for s in samples]):
                yield path.name, prior
            elif args.baseline:
                raise ValueError("指定基线未通过，或档位、样本、服务配置不一致")

    records = history()
    baseline, prior = next(records, (None, {}))

    stamp = datetime.now(timezone.utc)
    name = stamp.strftime("%Y%m%dT%H%M%S.%fZ") + suffix
    reference = {}
    if baseline:
        reference = {r["case"]: r["result"] for r in prior["cases"]}
    elif options["with_words"] and options["diarize"]:
        archived = json.loads((HERE.parent / "s7-acceptance/sync.json").read_text(encoding="utf-8"))["samples"]
        reference = {s["case"]: archived[s["id"]]["result"] for s in samples if s["source"] == "s7"}

    def post(sample, path):
        files = {"file": (path.name, path.read_bytes(), "audio/wav")}
        return http.post("/v2/asr/sync", files=files, data=dict(language=sample["lang"], **options))

    t0 = time.perf_counter()
    post(samples[0], paths[0]).raise_for_status()
    warmup_s = time.perf_counter() - t0
    cases = []
    for s, path in zip(samples, paths, strict=True):
        case = s["case"]
        row = dict(case=case, id=s["id"], dataset=s["config"] if s["source"] in ("short", "multilingual")
                   else s["source"], seconds=s["seconds"], lang=s["lang"], sha256=s["sha256"],
                   changes=[], warnings=[])
        start = time.perf_counter()
        try:
            response = post(s, path)
            row["client_s"] = round(time.perf_counter() - start, 5)
            result = response.raise_for_status().json()
            row["issues"] = inspect_result(s, result, words=options["with_words"], diarize=options["diarize"])
            if case in reference:
                row["changes"] = changes(reference[case], result)
            row.update(result=result, warnings=result.get("warnings", []))
        except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as exc:
            row.setdefault("client_s", round(time.perf_counter() - start, 5))
            row["issues"] = [f"{type(exc).__name__} {exc}"]
        cases.append(row)
        print(f'{case:03d} {s["id"]} {row["client_s"]:.3f}s', *row["issues"], flush=True)
    times = sorted(r["client_s"] for r in cases)
    audio_s = sum(s["seconds"] for s in samples)
    complete = all("result" in r for r in cases)
    timing = dict(prepare_s=round(prepare_s, 3), warmup_s=round(warmup_s, 3),
                  audio_s=round(audio_s, 3), client_s=round(sum(times), 3),
                  rtf=round(sum(times)/audio_s, 5) if complete else None,
                  p50_s=round(statistics.median(times), 3) if complete else None,
                  p95_s=round(times[math.ceil(len(times)*0.95)-1], 3) if complete else None)
    report = dict(started=stamp.isoformat(), context=context, baseline=baseline,
                  s7_reference=not baseline and bool(reference), timing=timing,
                  passed=not any(r["issues"] for r in cases), cases=cases)
    if baseline and complete:
        report["baseline_timing"] = prior["timing"]
        report["delta_s"] = round(timing["client_s"] - prior["timing"]["client_s"], 3)
    start = time.perf_counter()
    suite = specials.evaluate(http, caps, special_paths, local=args.local_specials)
    suite.update(elapsed_s=round(time.perf_counter() - start, 3), baseline=None)
    suite["context"]["samples_sha256"] = hashlib.sha256(json.dumps(extra, sort_keys=True).encode()).hexdigest()
    # 优先取首份覆盖全部专项的基线，旧报告仍能对比共有项目。
    previous = {}
    required = {r["id"] for r in suite["cases"]}
    for filename, record in chain([(baseline, prior)], records):
        old = record.get("specials")
        if old and old["context"] == suite["context"] and old["cases"]:
            results = {r["id"]: r["result"] for r in old["cases"]}
            if not previous or required <= results.keys():
                previous = results
                suite.update(baseline=filename, baseline_elapsed_s=old["elapsed_s"])
            if required <= results.keys():
                break
    for row in suite["cases"]:
        row["changes"] = []
        row["new"] = bool(previous) and row["id"] not in previous
        if row["issues"]:
            report["passed"] = False
        elif row["id"] in previous:
            row["changes"] = special_changes(row["kind"], previous[row["id"]], row["result"])
    report["specials"] = suite
    md = reports / f"{name}.md"
    md.write_text(markdown(report), encoding="utf-8")
    tmp = md.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(md.with_suffix(".json"))
    print(f'{len(cases)} 条，异常 {sum(bool(r["issues"]) for r in cases)} 条，'
          f'服务提示 {sum(bool(r["warnings"]) for r in cases)} 条，'
          f'输出变化 {sum(bool(r["changes"]) for r in cases)} 条，'
          f'请求共 {timing["client_s"]} 秒，基线 {baseline or "无同配置记录"}\n'
          f'专项 {len(suite["cases"])} 项，异常 {sum(bool(r["issues"]) for r in suite["cases"])} 项，'
          f'共 {suite["elapsed_s"]} 秒。{" ".join(suite["skipped"])}\n{md}')
    return 0 if report["passed"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", nargs="?", choices=["quick", "benchmark"], default="quick",
                        help="日常用 quick，准备发版时用 benchmark")
    parser.add_argument("--url", default=os.getenv("GATEWAY", "http://127.0.0.1:8765"), help="v2 服务根地址")
    parser.add_argument("--work-dir", type=Path, default=ROOT / ".cache/corpus", help="音频缓存和报告根目录")
    parser.add_argument("--baseline", type=Path, help="指定同档同配置的历史 JSON 报告")
    parser.add_argument("--prepare-only", action="store_true", help="仅下载并校验样本")
    parser.add_argument("--local-specials", action="store_true", help="在本机隔离运行身份和声音事件接口，需要 CUDA 和本地权重")
    args = parser.parse_args(argv)
    samples = select(args.profile)
    extra = select(args.profile, "specials")
    try:
        start = time.perf_counter()
        paths = prepare(samples + extra, PLAN["sources"], args.work_dir / "audio")
        elapsed = time.perf_counter() - start
        print(f"{args.profile} 已准备 {len(paths)} 条，用时 {elapsed:.2f} 秒", flush=True)
        if args.prepare_only:
            return 0
        special_paths = {s["id"]: p for s, p in zip(extra, paths[len(samples):], strict=True)}
        for s, path in zip(samples, paths):
            if s["id"] in ("short", "silence"):
                special_paths[s["id"]] = path
            elif args.profile == "benchmark" and s["case"] in (66, 14, 16):
                special_paths[f'{s["case"]:03d}'] = path
        key = os.getenv("ASR_API_KEY")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        with httpx.Client(base_url=args.url, headers=headers, timeout=600, trust_env=False) as http:
            return evaluate(http, args, samples, paths[:len(samples)], extra, special_paths, elapsed)
    except (OSError, subprocess.CalledProcessError, httpx.HTTPError, RuntimeError, ValueError, KeyError) as exc:
        print(f"回归未完成，{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
