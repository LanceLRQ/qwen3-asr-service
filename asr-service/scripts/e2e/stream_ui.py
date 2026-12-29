"""实时能力和离线/实时声纹参数回归。使用 Playwright Chromium 模拟设备、HTTP 和 WS。"""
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


def set_identification(page, identify, enabled):
    page.get_by_text("高级设置（可选覆盖）", exact=True).click()
    fields = [page.locator(".adv-field").filter(has_text=label).locator("input")
              for label in ("识别阈值", "区分余量")]
    for field in fields:
        expect(field).to_be_disabled()
    identify.click()
    for field, value in zip(fields, ["0.6", "0"]):
        field.fill(value)
        field.press("Tab")
    if not enabled:
        identify.click()
        for field in fields:
            expect(field).to_be_disabled()


def check_offline(browser, enabled):
    page = browser.new_page(locale="zh-CN")
    page.set_default_timeout(5000)
    page.route("**/web-ui", lambda r: r.fulfill(path=WEB / "index.html"))
    page.route("**/web-ui/assets/**", lambda r: r.fulfill(path=WEB / r.request.url.split("/web-ui/")[1]))
    page.route("**/v2/health", lambda r: r.fulfill(json={"speaker_enabled": True, "speaker_db_enabled": True}))
    page.route("**/v2/capabilities", lambda r: r.fulfill(json=FULL))
    page.route("**/v2/tasks**", lambda r: r.fulfill(json={"tasks": []}))
    page.route("**/v2/asr", lambda r: r.fulfill(json={"task_id": "test"}))
    page.goto("http://localhost/web-ui", wait_until="networkidle")
    page.locator("input[type=file]").set_input_files(
        {"name": "example.wav", "mimeType": "audio/wav", "buffer": b"audio"})
    set_identification(page, page.get_by_text("声纹识别（标注真名，未知说话人自动登记）", exact=True), enabled)
    with page.expect_request("**/v2/asr") as req:
        page.get_by_text("开始识别", exact=True).click()
    body = req.value.post_data_buffer
    for key, value in [("identify_speakers", "true"), ("speaker_id_threshold", "0.6"), ("speaker_id_margin", "0")]:
        field = f'name="{key}"'.encode()
        if enabled:
            assert field + b"\r\n\r\n" + value.encode() + b"\r\n" in body
        else:
            assert field not in body
    page.close()


def check(browser, stream, handshake, enabled=True, noise=None):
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
        set_identification(page, identify, enabled)
        for label in ("说话人分离", "标点恢复", "词级时间戳", "断句 / 分段", "远场降噪"):
            expect(page.get_by_text(label, exact=True)).to_be_visible()
    else:
        expect(identify).to_be_hidden()
        expect(advanced).to_be_hidden()
    if noise is not None:
        gate = page.locator(".adv-field").filter(has_text="段级降噪过滤")
        gate.get_by_text("默认", exact=True).click()
        page.get_by_text("开启", exact=True).click()
        snr = page.locator(".adv-field").filter(has_text="信噪比门").locator("input")
        snr.fill("0")
        snr.press("Tab")
        if not noise:
            gate.get_by_text("开启", exact=True).click()
            page.get_by_text("关闭", exact=True).click()
            expect(snr).to_be_hidden()
    page.locator("#micStart").click()
    expect(page.locator("#micStart")).to_have_count(0)
    expect(page.locator(".sess-caps")).to_be_visible()
    expected = {"type": "start", "audio_fs": 16000, "wav_name": "web-test"}
    if handshake["language_hint"]:
        expected["language"] = "zh"
    if handshake["speaker_identification"] and enabled:
        expected.update(identify_speakers=True, speaker_id_threshold=0.6, speaker_id_margin=0)
    if handshake["noise_filter_tunable"] and noise is not None:
        expected["noise_filter"] = noise
        if noise:
            expected["snr_min_db"] = 0
    assert starts == [expected], starts
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"),
            args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
        cases = ((LIMITED, LIMITED), (LANGUAGE_ONLY, LANGUAGE_ONLY), (FULL, FULL), (FULL, LIMITED),
                 (FULL, FULL, False), (FULL, FULL, True, True), (FULL, FULL, True, False),
                 (FULL, LIMITED, True, True))
        for pair in cases:
            check(browser, *pair)
        for enabled in (True, False):
            check_offline(browser, enabled)
        browser.close()
        print(f"实时页能力预检与握手 {len(cases)} 组、离线页声纹参数 2 组通过")
