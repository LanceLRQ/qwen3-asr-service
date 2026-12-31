"""离线实验能力。只替换底层模型，保留表单、任务、切片和对齐校验。"""
import sys
from types import SimpleNamespace

import pytest

from app.api import routes
from app.engines.qwen_asr_engine import QwenASREngine
from app.engines.vllm_asr_engine import VLLMASREngine
from app.runtime import assembly
from app.utils.validation import normalize_request


@pytest.fixture
def offline(monkeypatch):
    def open_service(predict, *, itn=False, backend="qwen_asr", spans=((0, 2000),), align=False):
        if backend == "vllm":
            engine = VLLMASREngine(enable_align=align)
            engine.new_speech_detector = lambda: lambda samples: True
            vad = None
        else:
            engine = QwenASREngine(enable_align=align, device="cpu")
            vad = SimpleNamespace(detect=lambda _: spans, source="test")
        engine._model = SimpleNamespace(transcribe=predict, forced_aligner=None)
        models = assembly.Models("cpu", "0.6b", backend, engine, vad=vad)
        mode = "vllm" if backend == "vllm" else "standard"
        monkeypatch.setattr(assembly, "_load_" + mode, lambda *args: models)
        monkeypatch.setattr(assembly, "_load_speaker", lambda *args: None)
        monkeypatch.setattr(assembly.cfg, "SERVE_MODE", mode)
        args = SimpleNamespace(device="cpu", enable_itn=itn)
        return assembly.load_offline(args)[0]
    return open_service


def output(text, timed=False):
    item = SimpleNamespace(text=text, start_time=0.1, end_time=0.8)
    return SimpleNamespace(text=text, language="Chinese",
                           time_stamps=SimpleNamespace(items=[item]) if timed else None)


def test_invalid_fields_are_rejected_without_echoing_user_content():
    for fields in (dict(context=1), dict(hotwords="内部"), dict(hotwords=["内部", 3]),
                   dict(context="内部" * 257), dict(hotwords=["内部" * 33]),
                   dict(hotwords=[str(i) for i in range(65)]),
                   dict(hotwords=[str(i) * 32 for i in range(30)]), dict(with_itn=1)):
        with pytest.raises(ValueError) as error:
            normalize_request(**fields)
        assert "内部" not in str(error.value)
    assert normalize_request(context=" ", hotwords=[""], with_itn=False) == normalize_request()


@pytest.mark.parametrize("backend", ["qwen_asr", "vllm"])
def test_prompt_forms_and_queued_snapshot(offline, make_wav, make_client, backend):
    def predict(*, audio, language, return_time_stamps, context=""):
        return [output("芦汀线。" if context == "调度\n芦汀线 A, B" else "普通。")]

    source = make_wav()
    with offline(predict, backend=backend) as service, make_client() as client:
        assert service.capabilities["features"]["context"]["native"]
        assert service.capabilities["features"]["hotwords"]["auxiliary"] == "context"
        routes.init_routes(service.tasks, runner=service.runner)
        words = [" 芦汀线", "A, B", "芦汀线", " "]
        fields = dict(context=" 调度 ", hotwords=words)
        task_id = service.submit(source, **fields)
        words.clear()
        done = service.tasks.wait_done(task_id, timeout=5)
        assert done["result"]["full_text"] == "芦汀线。"
        assert "A, B" not in str(done)
        assert service.transcribe(source)["full_text"] == "普通。"
        with open(source, "rb") as audio:
            files = {"file": ("audio.wav", audio.read())}
        for route in ("/v2/asr/sync", "/v2/asr", "/v1/asr"):
            data = dict(context="调度", hotwords=["芦汀线", "A, B"], with_itn="true")
            response = client.post(route, files=files, data=data).json()
            if "task_id" in response:
                detail = service.tasks.wait_done(response["task_id"], timeout=5)
                response = detail["result"]
            assert response["full_text"] == "芦汀线。"
            assert response["warnings"] == ["with_itn"]
            assert client.post(route, files=files, data={"context": "x" * 513}).status_code == 400


@pytest.mark.parametrize("fallback", [False, True])
def test_retry_only_echoed_chunk_and_use_its_own_words(offline, make_wav, fallback):
    calls = []
    def predict(*, audio, language, return_time_stamps, context=""):
        calls.append((context, return_time_stamps))
        if isinstance(audio, list):
            if fallback:
                raise RuntimeError("batch unavailable")
            return [output("芦汀线", True), output("芦汀线 白沙线", True)]
        if context and audio.endswith("chunk_0000.wav"):
            if return_time_stamps:
                raise RuntimeError("align unavailable")
            return [output("芦汀线")]
        return [output("芦汀线 白沙线" if context else "快到站了", True)]

    with offline(predict, spans=((0, 1000), (1600, 2600)), align=True) as service:
        result = service.transcribe(make_wav(3), hotwords=["芦汀线", "白沙线"], max_segment=1)
    assert result["warnings"] == (["hotwords", "with_words"] if fallback else ["hotwords"])
    assert "白沙线" not in result["full_text"] and "芦汀线" in result["full_text"]
    assert result["segments"][-1]["words"][-1]["text"] == "快到站了"
    assert calls.count(("", True)) == 1
    assert calls[0] == ("芦汀线 白沙线", True)
    if fallback:
        assert ("芦汀线 白沙线", False) in calls


def test_echo_retry_keeps_word_fallback_local_to_the_failed_chunk(offline, make_wav):
    def predict(*, audio, language, return_time_stamps, context=""):
        if isinstance(audio, list):
            raise RuntimeError("batch unavailable")
        first = audio.endswith("chunk_0000.wav")
        if first and return_time_stamps:
            raise RuntimeError("alignment unavailable")
        if context:
            return [output(context)]
        return [output("第一句。" if first else "第二句。", return_time_stamps)]

    with offline(predict, spans=((0, 1000), (1600, 2600)), align=True) as service:
        result = service.transcribe(make_wav(3), hotwords=["芦汀线", "白沙线"], max_segment=1)
    assert result["full_text"] == "第一句。第二句。"
    assert result["warnings"] == ["hotwords", "with_words"]
    first, second = result["segments"]
    assert "words" not in first
    assert second["words"] == [{"text": "第二句。", "start": 1.7, "end": 2.4}]


@pytest.mark.parametrize(("words", "spoken"), [
    (["母线"], "母线。"),
    (["芦汀线", "白沙线"], "芦汀线，白沙线。"),
    (["断路器", "隔离开关", "电缆头"], "断路器、隔离开关、电缆头。"),
])
def test_spoken_list_with_its_own_punctuation_keeps_hints(offline, make_wav, words, spoken):
    def predict(**kwargs):
        return [output(spoken if kwargs.get("context") else "识别偏差。")]

    with offline(predict) as service:
        result = service.transcribe(make_wav(), hotwords=words)
    assert result["full_text"] == spoken
    assert "warnings" not in result


@pytest.mark.parametrize("backend", ["qwen_asr", "vllm"])
@pytest.mark.parametrize(("words", "spoken"), [
    (["主变", "跳闸"], "主变跳闸"),
    (["差动保护", "动作"], "差动保护动作"),
    (["一号主变", "差动保护", "动作"], "一号主变差动保护动作"),
])
def test_unprompted_retry_confirms_short_command(offline, make_wav, backend, words, spoken):
    calls = []
    def predict(*, audio, language, return_time_stamps, context=""):
        calls.append(context)
        return [output(spoken if context else spoken + "。", timed=not context)]

    with offline(predict, backend=backend, align=True) as service:
        result = service.transcribe(make_wav(), context="调度", hotwords=words)
    assert calls == ["调度\n" + " ".join(words), ""]
    assert result["full_text"] == spoken + "。"
    assert result["segments"][0]["words"][0]["text"] == spoken + "。"
    assert result["warnings"] == ["context", "hotwords"]


@pytest.mark.parametrize("backend", ["qwen_asr", "vllm"])
def test_short_audio_copying_a_run_of_hotwords_retries_once(offline, make_wav, backend):
    # 13EN 的输出跳过清单首词，前面多出「调度员」，中间插入了标点。
    words = "并联电抗器 芦汀线 母差保护 带电 母线 无功补偿 主变 母联 压板 白沙线 零序电流 差动保护".split()
    echoed = "调度员，芦汀线母差保护带电，母线无功补偿主变母联压板，白沙线零序电流差动保护。"
    calls = []
    def predict(*, audio, language, return_time_stamps, context=""):
        calls.append(context)
        return [output(echoed if context else "状态有变化吗？", True)]

    with offline(predict, backend=backend, align=True) as service:
        result = service.transcribe(make_wav(), context="电力调度", hotwords=words)
    assert result["full_text"] == "状态有变化吗？"
    assert result["warnings"] == ["context", "hotwords"]
    assert result["segments"][0]["words"][0]["text"] == "状态有变化吗？"
    assert len(calls) == 2 and not calls[-1]


def test_long_spoken_list_and_unordered_terms_are_not_echoes(offline, make_wav):
    words = "芦汀线 母差保护 带电 母线 无功补偿 主变 母联 压板 白沙线 零序电流 差动保护".split()
    for seconds, order in [(12, words), (2, list(reversed(words)))]:
        spoken = "、".join(order) + "。"
        def predict(**kwargs):
            return [output(spoken if kwargs.get("context") else "识别偏差。")]
        with offline(predict, spans=((0, seconds * 1000),)) as service:
            result = service.transcribe(make_wav(seconds), hotwords=words)
        assert result["full_text"] == spoken and "warnings" not in result


@pytest.mark.parametrize("backend", ["qwen_asr", "vllm"])
@pytest.mark.parametrize(("options", "echo"), [
    ({"context": "这是一段电力调度的对话"}, "这是一段电力调度的对话。"),
    ({"hotwords": ["芦汀线", "白沙线"]}, "芦汀线 白沙线"),
    ({"hotwords": ["主变", "母线", "压板", "开关"]}, "主变母线压板开关。"),
    ({"context": "一号主变差动保护动作", "hotwords": ["一号主变", "差动保护动作"]}, "一号主变差动保护动作。"),
])
def test_persistent_echo_stops_after_one_retry(offline, make_wav, backend, options, echo):
    from app.engines.asr_result import TranscriptionError

    calls = []
    def predict(**kwargs):
        calls.append(kwargs.get("context"))
        return [output(echo)]

    with offline(predict, backend=backend) as service, pytest.raises(TranscriptionError):
        service.transcribe(make_wav(), **options)
    assert len(calls) == 2 and not calls[-1]


@pytest.mark.parametrize("backend", ["qwen_asr", "vllm"])
@pytest.mark.parametrize("retry_text", ["。", " … …\t?! "])
def test_punctuation_only_echo_retry_fails_transcription(offline, make_wav, backend, retry_text):
    from app.engines.asr_result import TranscriptionError

    def predict(**kwargs):
        return [output("芦汀线 白沙线" if kwargs.get("context") else retry_text)]

    with offline(predict, backend=backend) as service, pytest.raises(TranscriptionError):
        service.transcribe(make_wav(), hotwords=["芦汀线", "白沙线"])


def test_punctuation_only_echo_retry_keeps_other_chunk_and_words(offline, make_wav):
    def predict(*, audio, **kwargs):
        if isinstance(audio, list):
            return [output("保留。", True), output("芦汀线 白沙线", True)]
        return [output("……", True)]

    with offline(predict, spans=((0, 1000), (1600, 2600)), align=True) as service:
        result = service.transcribe(make_wav(3), hotwords=["芦汀线", "白沙线"], max_segment=1)
    assert result["warnings"] == ["hotwords", "asr"]
    assert result["full_text"] == "保留。"
    first, failed = result["segments"]
    assert first["words"] == [{"text": "保留。", "start": 0.1, "end": 0.8}]
    assert failed["text"] == "[识别失败]" and "words" not in failed


def test_unsupported_backend_and_missing_optional_package(offline, make_wav, monkeypatch):
    monkeypatch.setitem(sys.modules, "wetext", None)
    def predict(*, audio, language, return_time_stamps):
        return [output("百分之三。")]

    with offline(predict, backend="remote", itn=True) as service:
        features = service.capabilities["features"]
        assert not features["context"]["native"] and not features["itn"]["auxiliary"]
        result = service.transcribe(make_wav(), language="zh", hotwords=["内部"], with_itn=True)
        assert set(result["warnings"]) == {"with_itn", "hotwords"}
        assert "display_text" not in result["segments"][0]
    with offline(predict, spans=()) as service:
        assert "warnings" not in service.transcribe(make_wav(), with_itn=True)


def test_vllm_failed_task_does_not_log_prompt(offline, make_wav, caplog):
    def predict(**kwargs):
        raise RuntimeError("模型输入 " + kwargs.get("context", ""))

    with offline(predict, backend="vllm") as service:
        task = service.submit(make_wav(), hotwords=["内部站名"])
        done = service.tasks.wait_done(task, timeout=5)
    assert done["status"] == "failed"
    assert "内部站名" not in str(done) + caplog.text


@pytest.mark.parametrize("backend", ["qwen_asr", "vllm"])
def test_cancelled_result_neither_returns_nor_retries_echo(offline, make_wav, backend):
    calls = []
    def predict(**kwargs):
        calls.append(kwargs.get("context"))
        return [output("芦汀线 白沙线")]

    with offline(predict, backend=backend) as service:
        result = service.transcribe(make_wav(), hotwords=["芦汀线", "白沙线"], cancelled=lambda: bool(calls))
    assert "芦汀线" not in str(result)
    assert calls == ["芦汀线 白沙线"]


@pytest.mark.parametrize("backend", ["qwen_asr", "vllm"])
def test_itn_with_real_rules_preserves_original_and_timing(offline, make_wav, backend):
    pytest.importorskip("wetext")
    def predict(**kwargs):
        text = "增长了百分之十二点五。" if kwargs.get("context") == "会议" else "百分之三。"
        return [output(text, True)]

    with offline(predict, backend=backend, itn=True, align=True) as service:
        assert service.capabilities["features"]["itn"]["auxiliary"] == "wetext"
        source = make_wav()
        result = service.transcribe(source, language="zh-CN", context="会议", with_itn=True)
        assert result["segments"][0].pop("display_text") == "增长了12.5%。"
        assert result == service.transcribe(source, language="Chinese", context="会议")
        assert result["segments"][0]["words"]
        assert service.transcribe(source, with_itn=True)["warnings"] == ["with_itn"]
        task = service.submit(source, language="zh", with_itn=True)
        assert service.tasks.wait_done(task, timeout=5)["result"]["segments"][0]["display_text"] == "3%。"


def test_itn_approved_spans_only():
    pytest.importorskip("wetext")
    from app.pipeline.itn import apply_itn, load_itn

    cases = [
        ("今年是二零二六年十二月三十一日。", "今年是2026/12/31。"),
        ("增长了百分之十二点五，利润率是百分之三。", "增长了12.5%，利润率是3%。"),
        ("  每人两百块钱，增长了百分之三。 ", "  每人200块钱，增长了3%。 "),
        ("验证码为〇〇幺九，订单编号是二零二六零零一八。", "验证码为0019，订单编号是20260018。"),
        ("日期是二零二六年二月三十一日。", None), ("百分之一二三四。", None),
        ("验证码是一二三四，五六。", None), ("每人一百五块钱。", None),
        ("每人两百元五角。", None), ("每人两百块砖。", None), ("验证码是007 296。", None),
        ("订单号是AB二零二六零零一八。", None), ("百分之十二", None), ("点五。", None),
        ("验证码是一二三四。", None), ("五六。", None), ("[识别失败]", None),
    ]
    result = {"segments": [{"text": text} for text, _ in cases]}
    apply_itn(result, load_itn(), "Chinese")
    assert [s.get("display_text") for s in result["segments"]] == [v for _, v in cases]
    assert "warnings" not in result


@pytest.mark.parametrize(("first", "continuation", "gap"), [
    ("折扣是百分之十二。", "点五。", 0.8),
    ("折扣是百分之十二。", "点 五。", 0.8),
    ("增长百分之十。", "二点五。", 1.2),
    ("增长百分之三点一。", "五九。", 1.2),
    ("负荷率百分之三点一", "五九请记录", 1.2),
    ("负荷率百分之三点一", "五九左右。", 0.8),
    ("负荷率百分之九十", "五请记录", 1.2),
    ("负荷率百分之三", "十六请记录", 1.2),
    ("负荷率百分之一", "百请记录", 1.2),
    ("涨了百分之十", "几左右。", 0.1),
    ("涨了百分之二十。", "多一点。", 1.2),
    ("验证码是零零七二。", "九六。", 1.2),
    ("验证码是零零七二。", "九六请勿泄露。", 1.2),
    ("验证码是零零七二。", "九请核对。", 1.2),
    ("订单号是一二三四五六七八。", "九零，请核对。", 1.2),
    ("订单号是一二三四五六七八。", "九零请核对。", 1.2),
    ("订单号是一二三四五六七八", "九请核对", 1.2),
    ("订单号是一二三四五六七八", "A六请核对", 1.2),
    ("订单号是一二三四五六七八", "-91请核对", 1.2),
    ("每人两百元。", "五角。", 1.2),
    ("每人两百元。", "五角六分。", 1.2),
    ("每人两百元。", "五角六分就够了。", 1.2),
])
def test_itn_preserves_numbers_continued_after_a_pause(first, continuation, gap):
    pytest.importorskip("wetext")
    from app.pipeline.itn import apply_itn, load_itn

    segments = [{"text": first, "start": 0, "end": 1},
                {"text": continuation, "start": 1 + gap, "end": 4}]
    result = {"segments": [s.copy() for s in segments]}
    apply_itn(result, load_itn(), "Chinese")
    assert result == {"segments": segments}


def test_itn_keeps_approximate_percentages_without_blocking_exact_ones():
    pytest.importorskip("wetext")
    from app.pipeline.itn import apply_itn, load_itn

    text = "涨幅百分之十几，成本增加百分之二十多，利润率是百分之三。"
    result = {"segments": [{"text": text}]}
    apply_itn(result, load_itn(), "Chinese")
    assert result == {"segments": [{"text": text, "display_text": "涨幅百分之十几，成本增加百分之二十多，利润率是3%。"}]}


def test_bad_mapping_does_not_lose_other_segments():
    from app.pipeline.itn import apply_itn

    def normalize(text):
        if text == "百分之二":
            raise RuntimeError("no rules")
        mapping = SimpleNamespace(input_start=0, input_end=4, input_text="百分之三",
                                  token_type="measure", output_text="3%")
        return SimpleNamespace(mappings=[mapping])
    segments = [{"text": f"百分之{n}"} for n in "一二三"]
    result = {"segments": segments, "warnings": ["diarize"]}
    apply_itn(result, SimpleNamespace(normalize_with_mapping=normalize), "Chinese")
    assert result["warnings"] == ["diarize", "with_itn"]
    assert [s.get("display_text") for s in segments] == [None, None, "3%"]


@pytest.mark.parametrize(("first", "second", "expected"), [
    ("百分之二十。", "一九四零年八月十五日。", ["20%。", "1940/08/15。"]),
    ("负荷率百分之九十。", "五分钟后复测。", ["负荷率90%。", None]),
    ("增长百分之三。", "百分之五。", ["增长3%。", "5%。"]),
    ("一九四零年八月十五日。", "二零二六。", ["1940/08/15。", None]),
    ("验证码是零零七二。", "二零二六年开始。", ["验证码是0072。", None]),
    ("验证码是零零七二。", "三分钟内有效。", ["验证码是0072。", None]),
    ("验证码是零零七二。", "二十分钟内有效。", ["验证码是0072。", None]),
    ("验证码是零零七二。", "15分钟内有效。", ["验证码是0072。", None]),
    ("验证码是零零七二。", "一会儿失效。", ["验证码是0072。", None]),
    ("每人两百元。", "五分钟后集合。", ["每人200元。", None]),
])
def test_independent_numbers_after_long_pause(first, second, expected):
    pytest.importorskip("wetext")
    from app.pipeline.itn import apply_itn, load_itn

    segments = [{"text": first, "start": 0, "end": 2},
                {"text": second, "start": 3.2, "end": 5}]
    apply_itn({"segments": segments}, load_itn(), "Chinese")
    assert [s.get("display_text") for s in segments] == expected


@pytest.mark.parametrize("backend", ["openvino", "remote"])
def test_local_itn_independent_of_backend_prompt_support(backend, make_wav, monkeypatch):
    pytest.importorskip("wetext")
    from app.engines.asr_result import ASRResult, BackendCapabilities

    def transcribe(audio_path, language, with_words=False, chunk_id=None):
        return ASRResult("百分之三。", language)

    engine = SimpleNamespace(capabilities=BackendCapabilities(), transcribe=transcribe,
                             new_speech_detector=lambda: lambda x: True,
                             split_chunks=lambda wav, sr, sec: [(wav, 0.0)], is_remote=backend == "remote")
    vad = SimpleNamespace(detect=lambda _: [(0, 2000)], source="test")
    models = assembly.Models("cpu", None, backend, engine, vad=vad)
    monkeypatch.setattr(assembly, "_load_standard", lambda *args: models)
    monkeypatch.setattr(assembly, "_load_speaker", lambda *args: None)
    monkeypatch.setattr(assembly.cfg, "SERVE_MODE", "standard" if backend == "openvino" else backend)
    with assembly.load_offline(SimpleNamespace(device="cpu", enable_itn=True))[0] as service:
        result = service.transcribe(make_wav(), language="zh", context="会议", with_itn=True)
        assert result["warnings"] == ["context"]
        assert result["segments"][0]["display_text"] == "3%。"
