"""实时页能力回归。使用 Playwright Chromium 模拟设备、HTTP 和 WS，不启动 ASR。"""
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


WEB = Path(__file__).resolve().parents[2] / "app/web"
FULL = {
    "speaker_labels": True, "speaker_identification": True, "speaker_tunable": True,
    "language_hint": True, "word_timestamps": True, "output_toggles": True,
    "noise_filter_tunable": True, "endpoint_tunable": True,
    "features": {"punctuation": {"can_disable": True}},
}
LIMITED = {key: False for key in FULL if key != "features"}
LANGUAGE_ONLY = {**LIMITED, "language_hint": True}


def check(browser, stream, handshake):
    page = browser.new_page(locale="zh-CN")
    page.set_default_timeout(5000)
    # 离线能力和实时能力刻意相反。握手时后端也可能已经切换。
    caps = {"speaker_labels": not stream["speaker_labels"],
            "speaker_identification": not stream["speaker_identification"],
            "stream": {"enabled": True, **stream}}
    page.route("**/web-ui/stream", lambda r: r.fulfill(path=WEB / "stream.html"))
    page.route("**/web-ui/assets/**", lambda r: r.fulfill(path=WEB / r.request.url.split("/web-ui/")[1]))
    page.route("**/v2/health", lambda r: r.fulfill(json={"status": "ready", "punc_enabled": True}))
    page.route("**/v2/capabilities", lambda r: r.fulfill(json=caps))
    starts = []

    def connect(ws):
        ws.on_message(lambda data: starts.append(json.loads(data)) if isinstance(data, str) else None)
        ws.send(json.dumps({"type": "session.created", "capabilities": handshake}))

    page.route_web_socket("**/v2/asr/stream", connect)
    page.goto("http://localhost/web-ui/stream", wait_until="networkidle")
    identify = page.get_by_text("声纹识别（真名标注）", exact=True)
    language = page.get_by_placeholder("语言（默认 auto，如 zh / en）")
    advanced = page.get_by_text("高级设置（可选覆盖）", exact=True)
    if stream["language_hint"]:
        language.fill("zh")
    else:
        expect(language).to_be_hidden()
    if stream["speaker_identification"]:
        identify.click()
        advanced.click()
        for label in ("说话人分离", "标点恢复", "词级时间戳", "断句 / 分段", "远场降噪"):
            expect(page.get_by_text(label, exact=True)).to_be_visible()
    else:
        expect(identify).to_be_hidden()
        expect(advanced).to_be_hidden()
    page.locator("#micStart").click()
    expect(page.locator("#micStart")).to_have_count(0)
    expect(page.locator(".sess-caps")).to_be_visible()
    expected = {"type": "start", "audio_fs": 16000, "wav_name": "web-test"}
    if handshake["language_hint"]:
        expected["language"] = "zh"
    if handshake["speaker_identification"]:
        expected["identify_speakers"] = True
    assert starts == [expected], starts
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"),
            args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        cases = ((LIMITED, LIMITED), (LANGUAGE_ONLY, LANGUAGE_ONLY), (FULL, FULL), (FULL, LIMITED))
        for pair in cases:
            check(browser, *pair)
        browser.close()
        print(f"实时页能力预检与握手 {len(cases)} 组通过")
