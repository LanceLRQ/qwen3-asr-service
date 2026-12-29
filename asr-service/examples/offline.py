"""在 asr-service 目录执行 python -m examples.offline input.wav，可加 --task 走队列。"""
import argparse
import json
import sys


def main():
    parser = argparse.ArgumentParser(description="调用离线 ASR，输出结构化识别结果")
    parser.add_argument("audio")
    parser.add_argument("--config", help="服务配置文件路径，省略时沿用服务的配置发现规则")
    parser.add_argument("--language", help="语种提示，例如 zh、en")
    parser.add_argument("--task", action="store_true", help="提交任务并等待，按 Ctrl+C 请求取消")
    args = parser.parse_args()

    from app.offline import open_offline

    with open_offline(["--config", args.config] if args.config else []) as service:
        if args.task:
            task_id = service.submit(args.audio, language=args.language)
            print(f"task_id={task_id}", file=sys.stderr)
            task = None
            while task is None:
                try:
                    task = service.tasks.wait_done(task_id, timeout=30)
                except KeyboardInterrupt:
                    service.tasks.cancel_task(task_id)
                    print("已请求取消，等待任务结束", file=sys.stderr)
            if task["status"] != "completed":
                raise SystemExit(task["error"] or task["status"])
            result = task["result"]
        else:
            result = service.transcribe(args.audio, language=args.language)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
