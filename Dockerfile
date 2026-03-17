# Dockerfile
FROM python:3.10-slim

# 系统依赖（OpenCV / EasyOCR 需要）
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 安装 Python 依赖
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ── 预下载 EasyOCR 英文模型（构建期下载，避免冷启动慢）──
RUN python -c "import easyocr; easyocr.Reader(['en'], gpu=False)"

# ── 预下载 spaCy 英文模型 ──
RUN python -m spacy download en_core_web_sm

# 复制业务代码
COPY app.py pipeline.py ./

# Cloud Run 默认使用 PORT 环境变量，改造启动方式
ENV PORT=8080
EXPOSE 8080

CMD ["python", "app.py"]
