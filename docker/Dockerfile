FROM nvidia/cuda:12.1.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1

# APT 镜像源（可选）：默认官方源（CI/境外可达）；本地构建可传 mirrors.hust.edu.cn 加速
ARG APT_MIRROR=""
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|http://archive.ubuntu.com/ubuntu|https://${APT_MIRROR}/ubuntu|g; s|http://security.ubuntu.com/ubuntu|https://${APT_MIRROR}/ubuntu|g" /etc/apt/sources.list; \
    fi

# 安装系统依赖：Python 3.12、ffmpeg
RUN apt-get update && \
    apt-get install -y software-properties-common && \
    add-apt-repository -y ppa:deadsnakes/ppa && \
    apt-get update && \
    apt-get install -y \
        python3.12 \
        python3.12-venv \
        python3.12-dev \
        ffmpeg \
        curl \
    && curl -sS https://bootstrap.pypa.io/get-pip.py | python3.12 \
    && ln -sf /usr/bin/python3.12 /usr/bin/python3 \
    && ln -sf /usr/bin/python3.12 /usr/bin/python \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 安装项目依赖（requirements.txt 变更时重建此层）
COPY asr-service/requirements.txt asr-service/requirements-api.txt asr-service/requirements-itn.txt /app/
RUN pip install --no-cache-dir --ignore-installed -r requirements.txt -r requirements-itn.txt \
        --extra-index-url https://download.pytorch.org/whl/cu121

# 为 Ubuntu 的 PyGObject 补齐同源 Cairo 绑定，并在构建时检查依赖。
RUN apt-get update && apt-get install -y --no-install-recommends python3-cairo \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m pip check

# 镜像版本号（CI 按 git tag 注入，本地构建默认 dev）；置于依赖安装后，避免版本变更使 pip 层缓存失效
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION

# 复制应用代码
COPY asr-service/ /app

# 复制文档（/web-ui/docs 文档中心；/app 的父目录即 /，与源码仓库布局一致）
COPY docs/ /docs/
COPY README.md README_zh.md /
COPY skills/qwen3-asr-service/SKILL.md /skills/qwen3-asr-service/
COPY skills/qwen3-asr-service/scripts/asr.py /skills/qwen3-asr-service/scripts/
COPY skills/qwen3-asr-service/references/usage.md skills/qwen3-asr-service/references/usage_EN.md /skills/qwen3-asr-service/references/

# 创建模型 / 日志 / 数据（SQLite 库）挂载目录
RUN mkdir -p /app/models /app/logs /app/data

EXPOSE 8765

ENTRYPOINT ["python", "-m", "app.main", "--host", "0.0.0.0"]
