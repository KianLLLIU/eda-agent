# EDA Agent 服务端镜像（v3.1）
#
# 构建：
#   docker build -f docker/Dockerfile -t eda-agent:3.1 .
#   docker build -f docker/Dockerfile --build-arg INSTALL_KICAD=0 -t eda-agent:slim .
#
# 说明：
#   - 默认安装 KiCad CLI 与 Java 21，ERC/DRC 与 Freerouting 可用；
#   - INSTALL_KICAD=0 可构建精简镜像（只能生成工程，跳过 ERC/DRC）；
#   - 输出目录 /app/output、数据目录 /app/data 建议挂载到宿主机；
#   - 若生产使用多 worker（uvicorn --workers > 1），任务队列需换 Redis 后端。

FROM eclipse-temurin:21-jre-jammy AS jre

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

ARG INSTALL_KICAD=1
ARG FREEROUTING_VERSION=2.5.0

# Java 21：Freerouting 2.5 需要较新的 JRE
COPY --from=jre /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk
ENV PATH="${JAVA_HOME}/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl fonts-dejavu-core fonts-noto-cjk tzdata \
    && if [ "$INSTALL_KICAD" = "1" ]; then \
         apt-get install -y --no-install-recommends kicad; \
       fi \
    && rm -rf /var/lib/apt/lists/*

# Freerouting 自动布线器：下载失败不阻塞构建，应用会自动回退到内置布线
RUN mkdir -p /app/tools/freerouting \
    && curl -fsSL --retry 3 --connect-timeout 20 \
       -o /app/tools/freerouting/freerouting.jar \
       "https://github.com/freerouting/freerouting/releases/download/v${FREEROUTING_VERSION}/freerouting-${FREEROUTING_VERSION}.jar" \
    || echo "Freerouting download skipped; autorouting will fall back."

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY backend ./backend
COPY frontend ./frontend
COPY run.py .

RUN mkdir -p /app/output /app/data

ENV EDA_AGENT_OUTPUT=/app/output \
    EDA_AGENT_DATA=/app/data \
    EDA_AGENT_JOB_WORKERS=2 \
    KICAD_CLI=kicad-cli

EXPOSE 8000
VOLUME ["/app/output", "/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

CMD ["python", "run.py", "--host", "0.0.0.0", "--port", "8000", "--no-browser"]
