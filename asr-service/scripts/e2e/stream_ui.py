"""实时能力和离线/实时声纹参数回归。使用 Playwright Chromium 模拟设备、HTTP 和 WS。"""
import json
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright


WEB = Path(__file__).resolve().parents[2] / "app/web"
FULL = {
    "speaker_labels": True, "speaker_identification": True, "speaker_tunable": True,
    "language_hint": True, "word_timestamps": True, "output_toggles": True,
    "noise_filter_tunable": True, "endpoint_tunable": True,
    "features": {"punctuation": {"can_disable": True}, "speaker_labels": {"can_disable": True}},
}
LIMITED = {key: False for key in FULL if key != "features"}
LANGUAGE_ONLY = {**LIMITED, "language_hint": True}


class WebFiles(SimpleHTTPRequestHandler):
    # Chromium 的 AudioWorklet 不经过 page.route，整个页面使用同一个本地静态源。
    def translate_path(self, path):
        page = {"/web-ui": "/index.html", "/web-ui/stream": "/stream.html"}
        return super().translate_path(page.get(path, path.removeprefix("/web-ui")))

    def log_message(self, *args):
        pass


def set_identification(page, identify, enabled):
    fields = [page.locator(".adv-field").filter(has_text=label).locator("input")
              for label in ("识别阈值", "区分余量")]
    for field in fields:
        expect(field).to_have_count(0)
    identify.click()
    for field, value in zip(fields, ["0.6", "0"]):
        field.fill(value)
        field.press("Tab")
    if not enabled:
        identify.click()
        for field in fields:
            expect(field).to_have_count(0)


def check_offline(browser, origin, enabled):
    page = browser.new_page(locale="zh-CN", base_url=origin)
    page.set_default_timeout(5000)
    page.route("**/v2/health", lambda r: r.fulfill(json={"status": "ready"}))
    page.route("**/v2/capabilities", lambda r: r.fulfill(json={**FULL, "offline_api": True}))
    page.route("**/v2/tasks**", lambda r: r.fulfill(json={"tasks": []}))
    page.route("**/v2/asr", lambda r: r.fulfill(json={"task_id": "test"}))
    page.goto("/web-ui", wait_until="networkidle")
    page.locator("#audio-input").set_input_files(
        {"name": "example.wav", "mimeType": "audio/wav", "buffer": b"audio"})
    page.locator("#advanced summary").click()
    set_identification(page, page.locator("#identify-speakers"), enabled)
    with page.expect_request("**/v2/asr") as req:
        page.locator("#submit-file").click()
    body = req.value.post_data_buffer
    for key, value in [("identify_speakers", "true"), ("speaker_id_threshold", "0.6"), ("speaker_id_margin", "0")]:
        field = f'name="{key}"'.encode()
        if enabled:
            assert field + b"\r\n\r\n" + value.encode() + b"\r\n" in body
        else:
            assert field not in body
    page.close()


def check(browser, origin, stream, handshake, enabled=True, noise=None):
    page = browser.new_page(locale="zh-CN", base_url=origin)
    page.set_default_timeout(5000)
    # 离线能力和实时能力刻意相反。握手时后端也可能已经切换。
    caps = {"speaker_labels": not stream["speaker_labels"],
            "speaker_identification": not stream["speaker_identification"],
            "stream": {"enabled": True, **stream}}
    page.route("**/v2/health", lambda r: r.fulfill(json={"status": "ready", "punc_enabled": True}))
    page.route("**/v2/capabilities", lambda r: r.fulfill(json=caps))
    starts = []

    def connect(ws):
        ws.on_message(lambda data: starts.append(json.loads(data)) if isinstance(data, str) else None)
        ws.send(json.dumps({"type": "session.created", "capabilities": handshake}))

    page.route_web_socket("**/v2/asr/stream", connect)
    page.goto("/web-ui/stream", wait_until="networkidle")
    identify = page.locator("[name=identify_speakers]")
    language = page.locator("[name=language]")
    page.locator(".session-advanced summary").click()
    if stream["language_hint"]:
        language.fill("zh")
    else:
        expect(language).to_be_hidden()
    if stream["speaker_identification"]:
        set_identification(page, identify, enabled)
        for name in ("diarize", "with_punc", "with_words", "noise_filter"):
            expect(page.locator(f"[name={name}]")).to_be_visible()
        expect(page.locator(".adv-field").filter(has_text="断句尾静音")).to_be_visible()
    else:
        expect(identify).to_be_hidden()
        # 会话名是 v2 通用字段，其他参数必须由握手能力明确启用。
        expect(page.locator(".session-advanced .adv-field")).to_have_count(1)
        expect(page.locator(".session-advanced [name]")).to_have_attribute("name", "wav_name")
    if noise is not None:
        gate = page.locator("[name=noise_filter]")
        gate.select_option(label="开启")
        snr = page.locator(".adv-field").filter(has_text="信噪比门").locator("input")
        snr.fill("0")
        snr.press("Tab")
        if not noise:
            gate.select_option(label="关闭")
            expect(snr).to_be_hidden()
    page.locator("#micStart").click()
    if stream["language_hint"] and not handshake["language_hint"]:
        # 新工作台要求用户确认已失去的能力，重试前不发送任何音频或参数。
        expect(page.get_by_text("本场不支持所选功能", exact=False)).to_be_visible()
        assert not starts
        expect(language).to_be_hidden()
        expect(identify).to_be_hidden()
        page.locator("#micStart").click()
    expect(page.locator(".status-pill")).to_contain_text("录音中")
    expected = {"type": "start", "audio_fs": 16000, "wav_name": "stream"}
    if handshake["language_hint"]:
        expected["language"] = "zh"
    if handshake["speaker_identification"]:
        expected["identify_speakers"] = enabled
        if enabled:
            expected.update(speaker_id_threshold=0.6, speaker_id_margin=0)
    if handshake["noise_filter_tunable"] and noise is not None:
        expected["noise_filter"] = noise
        if noise:
            expected["snr_min_db"] = 0
    assert starts == [expected], starts
    page.close()


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(WebFiles, directory=WEB)) as server, sync_playwright() as playwright:
        Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"
        browser = playwright.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"),
            args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        cases = ((LIMITED, LIMITED), (LANGUAGE_ONLY, LANGUAGE_ONLY), (FULL, FULL), (FULL, LIMITED),
                 (FULL, FULL, False), (FULL, FULL, True, True), (FULL, FULL, True, False),
                 (FULL, LIMITED, True, True))
        for pair in cases:
            check(browser, origin, *pair)
        for enabled in (True, False):
            check_offline(browser, origin, enabled)
        browser.close()
        server.shutdown()
        print(f"实时页能力预检与握手 {len(cases)} 组、离线页声纹参数 2 组通过")
