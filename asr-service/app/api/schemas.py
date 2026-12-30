from pydantic import BaseModel, Field, model_serializer


class ASRResponse(BaseModel):
    task_id: str


class TaskStatusResponse(BaseModel):
    task_id: str
    status: str             # "pending" | "processing" | "completed" | "failed" | "cancelled" | "not_found"
    progress: float
    result: dict | None = None
    error: str | None = None
    wav_name: str | None = None      # 原始文件名（展示用）
    created_at: str | None = None
    finished_at: str | None = None


class TaskListItem(BaseModel):
    task_id: str
    status: str
    progress: float
    language: str | None = None
    wav_name: str | None = None      # 原始文件名（展示用）
    created_at: str
    finished_at: str | None = None
    error: str | None = None
    can_delete: bool | None = None   # 仅分页查询返回


class TaskListResponse(BaseModel):
    total: int
    tasks: list[TaskListItem]
    next_cursor: str | None = None

    @model_serializer(mode="wrap")
    def serialize_page(self, handler):
        # 未请求分页时保持原响应。显式传入 None 表示已到最后一页。
        data = handler(self)
        if "next_cursor" not in self.model_fields_set:
            data.pop("next_cursor", None)
            for task in data.get("tasks", []):
                task.pop("can_delete", None)
        return data


class ServicePolicy(BaseModel):
    task_persistence: bool
    task_retention_days: int | None   # 持久化关闭时为 null，0 表示启动时不清理
    task_result_ttl_seconds: int
    task_cleanup_interval_seconds: int
    max_upload_bytes: int
    speaker_auto_enroll: bool | None
    stream_speaker_auto_enroll: bool | None
    speaker_store_audio: bool | None


class CancelResponse(BaseModel):
    task_id: str
    status: str     # "cancelled" | "already_completed" | "already_failed" | "already_cancelled"
                    # | "deleted"（持久化历史记录已删除） | "not_found"
    message: str


class SpeakerTemplateInfo(BaseModel):
    id: int
    dur_sec: float
    created_at: str


class SpeakerInfo(BaseModel):
    id: str                            # uuid4 hex（32 字符）
    name: str                          # 显示名（自动登记为「说话人_NN」，PATCH 可改）
    note: str | None = None
    source: str = "manual"             # "manual" | "auto"（自动登记）
    template_count: int | None = None  # 列表项携带
    model_tag: str | None = None       # 详情携带
    templates: list[SpeakerTemplateInfo] | None = None   # 详情携带（不含向量本体）
    created_at: str
    updated_at: str | None = None


class SpeakerListResponse(BaseModel):
    total: int
    speakers: list[SpeakerInfo]


class EnrollResponse(BaseModel):
    speaker_id: str
    name: str
    templates: int
    quality_hint: str | None = None    # 模板数不足建议值时的提示（警告不阻断）


class IdentifyResponse(BaseModel):
    matched: bool
    speaker_id: str | None = None
    name: str | None = None
    score: float | None = None


class SpeakerUpdateRequest(BaseModel):
    name: str | None = None
    note: str | None = None


class SpeakerDeleteResponse(BaseModel):
    speaker_id: str
    deleted: bool = True


class TemplateDeleteResponse(BaseModel):
    speaker_id: str
    template_id: int
    remaining: int
    hint: str | None = None            # 剩 0 模板时提示补样本或删除说话人


class FeatureSource(BaseModel):
    native: bool | None      # 未确认的上游能力为 null
    auxiliary: str | None
    can_disable: bool


class StreamCapabilities(BaseModel):
    features: dict[str, FeatureSource] = {}
    languages_auto: bool = False
    language_hint: bool = False
    speaker_identification: bool = False
    output_toggles: bool = False
    noise_filter_tunable: bool = False
    speaker_tunable: bool = False
    endpoint_tunable: bool = False
    chunk_size_tunable: bool = False
    scene_preset_tunable: bool = False
    enabled: bool = False
    backend: str | None = None        # vad-offline / remote-qwen-streaming / vllm-native
    max_sessions: int = 0
    path: str | None = None           # "/v2/asr/stream"（统一端点）
    partial_results: bool = False
    word_timestamps: bool = False
    speaker_labels: bool = False      # 实时 final.speaker（匿名 A/B/C…）
    scene: bool = False               # 实时派生场景信封（scene 消息）


class CapabilitiesResponse(BaseModel):
    features: dict[str, FeatureSource] = {}
    languages_auto: bool = False
    mode: str                          # "standard" | "vllm" | "remote"
    offline_api: bool
    word_timestamps: bool = False     # 离线词时间（识别后端或已装配的独立对齐器）
    speaker_labels: bool = False       # 离线说话人分离，实时能力见 stream.speaker_labels
    speaker_identification: bool = False   # 声纹库真名识别（enroll/identify 可用）
    audio_tagging: bool = False        # 通用音频事件标注（离线 audio_events）
    scene: bool = False                # 派生场景视图（segment.scene），需 audio_tagging
    scene_preset: str | None = None    # 当前生效的场景判定预设
    scene_presets: list[str] = []      # 可选预设列表（WebUI 下拉 / 按请求 scene_preset 覆盖）
    stream: StreamCapabilities
    defaults: dict = {}                # 可覆盖参数的当前生效默认值（Web UI 占位提示，反映实际配置）
    compat: dict = {}                  # 兼容接口开关、实时协议列表及增量能力
    task_history: dict[str, bool] = Field(
        default_factory=lambda: {"paged": True, "intent": True, "policy": True})


class HealthResponse(BaseModel):
    """健康检查响应（mode-aware）。仅新增字段/放宽为可选，向后兼容：
    standard 模式响应与原有字段一致，vllm 模式不适用字段为 null。"""
    status: str                        # "ready" | "loading" | "error"
    mode: str = "standard"             # 当前运行模式："standard" | "vllm"
    device: str                        # "cuda" | "cpu"
    model_size: str | None = None      # "0.6b" | "1.7b"
    align_enabled: bool = False
    punc_enabled: bool = False
    speaker_enabled: bool = False
    speaker_db_enabled: bool = False
    audio_tagging_enabled: bool = False
    asr_backend: str | None = None     # "qwen_asr" | "openvino"
    vad_backend: str | None = None     # "pytorch" | "onnx"
    punc_backend: str | None = None    # "pytorch" | "onnx"
    config_file: str | None = None     # 本次生效的配置文件名（None = 未加载配置文件）
    capabilities: CapabilitiesResponse | None = None
