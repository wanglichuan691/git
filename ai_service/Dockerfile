# TinyDrive AI 服务镜像。
# 基础镜像复用 compose 中已有的 mysql:8.0（Oracle Linux 9，可经 yum 装 Python），
# 在 Docker Hub 不可达的环境也能构建；网络正常时建议换成 python:3.12-slim 以减小体积。
FROM mysql:8.0
RUN microdnf install -y python3.11 python3.11-pip && microdnf clean all
WORKDIR /ai
COPY ai_service/requirements.txt ./
RUN pip3.11 install --no-cache-dir -r requirements.txt
RUN microdnf install -y --setopt=install_weak_deps=0 \
    libreoffice-writer libreoffice-calc libreoffice-impress google-noto-sans-cjk-ttc-fonts \
    && microdnf clean all
COPY ai_service/main.py ai_service/analyzer.py ai_service/extractor.py ai_service/preview.py ./
COPY ai_service/model/*.py ./model/
COPY ai_service/model/selfstyle/*.md ./model/selfstyle/
# blob 实体目录（与 C++ 服务共享数据卷，容器内应以只读挂载）
ENV BLOB_DIR=/data/blobs
ENV PREVIEW_CACHE_DIR=/preview-cache
EXPOSE 8000
# 监听 0.0.0.0：compose 中与 C++/MySQL 共享网络命名空间，仅内部可达
CMD ["python3.11", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
