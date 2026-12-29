FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

# 编译字节码加速启动，容器内使用 copy 模式安装依赖
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# 1. 先拷贝依赖清单安装第三方包（利用 Docker 层缓存，改业务代码不用重装依赖）
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 2. 再拷贝源码与 README（pyproject.toml 声明了 readme），完成项目包安装
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

# 预创建持久化目录
RUN mkdir -p /app/data /app/logs

EXPOSE 8000 8501

# 默认启动 FastAPI 后端（frontend 服务会在 docker-compose.yml 中覆盖 command）
CMD ["uvicorn", "my_agent.api.app:app", "--host", "0.0.0.0", "--port", "8000"]