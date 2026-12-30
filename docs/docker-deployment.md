# Docker 部署指南

本文档介绍如何使用 Docker 部署 UniMCPSim。

## 目录

- [环境要求](#环境要求)
- [快速开始](#快速开始)
- [构建镜像](#构建镜像)
- [运行容器](#运行容器)
- [配置说明](#配置说明)
- [数据持久化](#数据持久化)
- [离线部署](#离线部署)
- [常用命令](#常用命令)
- [故障排查](#故障排查)

## 环境要求

- Docker 20.10+
- Docker Compose v2（需支持可选的 env_file 配置）
- 至少 512MB 可用内存
- 至少 1GB 可用磁盘空间

## 快速开始

### 从当前工作副本构建

在仓库根目录执行。v2.13.0-rc.2 启动的仍是 Legacy 服务，独立 PoC 不随服务启动。模型可在管理后台配置，`.env` 可选。

```bash
export UNIMCPSIM_VERSION=2.13.0-rc.2
export UNIMCPSIM_IMAGE="unimcpsim:$UNIMCPSIM_VERSION"
docker compose up -d --build
docker compose ps
```

服务启动后：
- MCP Server: http://localhost:9090
- Admin Panel: http://localhost:9091/admin/
- 默认账号: admin / admin123

## 构建镜像

### 指定版本和基础镜像

```bash
docker build --build-arg VERSION=2.13.0-rc.2 -t unimcpsim:2.13.0-rc.2 .
```

内网构建可加 `--build-arg USE_CHINA_MIRRORS=true` 启用国内镜像源，或用 `--build-arg PYTHON_IMAGE=python:3.11-slim` 指定可用基础镜像。构建参数 `VERSION` 写入 OCI 标签，运行时版本来自 `version.py`。

### 使用已发布的上游镜像

```bash
docker pull ghcr.io/flagify-com/unimcpsim:latest
```

固定部署时将 `latest` 换成已发布的 `sha-<短提交号>` 标签，并核对目标提交。推送功能分支不会自动生成 RC 镜像。若拉取返回 `denied` 或 `unauthorized`，检查包可见性和账户权限。

## 运行容器

### 方式一：Docker Compose（推荐）

```bash
# 前台运行（查看日志）
docker compose up

# 后台运行
docker compose up -d

# 停止服务
docker compose down

# 停止并删除数据卷
docker compose down -v
```

### 方式二：Docker Run

```bash
# 基础运行
docker run -d \
  --name unimcpsim \
  -p 9090:9090 \
  -p 9091:9091 \
  unimcpsim:2.13.0-rc.2

# 完整配置运行
docker run -d \
  --name unimcpsim \
  --restart unless-stopped \
  -p 9090:9090 \
  -p 9091:9091 \
  -v $(pwd)/data:/app/data \
  -v $(pwd)/logs:/app/logs \
  -e TZ=Asia/Shanghai \
  unimcpsim:2.13.0-rc.2
```

## 配置说明

### 环境变量

| 变量名 | 说明 | 默认值 |
|--------|------|--------|
| `MCP_SERVER_PORT` | MCP 服务端口 | 9090 |
| `ADMIN_SERVER_PORT` | 管理后台端口 | 9091 |
| `TZ` | 时区 | Asia/Shanghai |
| `OPENAI_API_KEY` | OpenAI API 密钥 | - |
| `OPENAI_MODEL` | OpenAI 模型 | gpt-4o-mini |
| `OPENAI_API_BASE_URL` | OpenAI API 地址 | https://api.openai.com/v1 |

### .env 配置文件示例

```env
# OpenAI 配置（可选，用于 AI 响应生成）
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
OPENAI_API_BASE_URL=https://api.openai.com/v1

# 服务端口配置
MCP_SERVER_PORT=9090
ADMIN_SERVER_PORT=9091

# 其他配置
DEBUG=false
LOG_LEVEL=INFO
```

### 端口映射

| 容器端口 | 说明 | 建议映射 |
|----------|------|----------|
| 9090 | MCP Server | 必须映射 |
| 9091 | Admin Panel | 按需映射 |

## 数据持久化

### 首次启动自动初始化

容器首次启动时会自动完成以下初始化：

1. **创建数据库**：SQLAlchemy 自动创建 `/app/data/unimcp.db` 及所有表结构
2. **初始化默认数据**：
   - 创建默认管理员账号 (admin / admin123)
   - 应用表为空时导入 10 个预置产品模拟器
   - 生成 Demo Token

无需手动执行任何初始化脚本。

### 数据卷说明

| 路径 | 说明 | 是否必须 |
|------|------|----------|
| `/app/data` | SQLite 数据库 | **是** |
| `/app/logs` | 运行日志 | 推荐 |
| `./.env` | Compose 可选读取的宿主机环境文件 | 可选 |

### 数据备份

默认 Compose 使用宿主机目录挂载。备份时先停止写入，再打包整个数据目录。恢复时先保留现有数据，在停服状态下将备份恢复到同一挂载目录并核对文件权限。

```bash
docker compose stop
tar -czf "unimcpsim-data-$(date +%Y%m%d-%H%M%S).tar.gz" data
docker compose start
```

## 离线部署

### 1. 导出镜像

先按上文从当前分支构建镜像。使用已发布的上游镜像时，将 `IMAGE` 改为实际拉取的完整镜像名和固定标签，例如 `ghcr.io/flagify-com/unimcpsim:sha-8ff8e19`。

```bash
IMAGE=unimcpsim:2.13.0-rc.2
docker save "$IMAGE" | gzip > unimcpsim.tar.gz
sha256sum unimcpsim.tar.gz > SHA256SUMS
```

### 2. 在内网校验并启动

将 `unimcpsim.tar.gz`、`SHA256SUMS` 和仓库的 `docker-compose.yml` 一同传入目标目录。macOS 可用 `shasum -a 256` 代替 `sha256sum`。导入时请使用和导出时一致的镜像名。

```bash
set -e
sha256sum -c SHA256SUMS
gunzip -c unimcpsim.tar.gz | docker load
export UNIMCPSIM_IMAGE=unimcpsim:2.13.0-rc.2
docker compose up -d --no-build --pull never
docker compose ps
```

有私有镜像仓库时，也可用 `docker tag` 和 `docker push` 将固定镜像同步到内网，再用 `UNIMCPSIM_IMAGE` 指向内网地址。

## 常用命令

### 容器管理

```bash
# 查看运行状态
docker ps | grep unimcpsim

# 查看日志
docker logs -f unimcpsim

# 查看最近 100 行日志
docker logs --tail 100 unimcpsim

# 进入容器
docker exec -it unimcpsim /bin/bash

# 重启容器
docker restart unimcpsim

# 停止容器
docker stop unimcpsim

# 删除容器
docker rm unimcpsim
```

### Docker Compose 命令

```bash
# 启动服务
docker compose up -d

# 停止服务
docker compose down

# 查看状态
docker compose ps

# 查看日志
docker compose logs -f

# 重启服务
docker compose restart

# 重新构建并启动
docker compose up -d --build
```

### 健康检查

```bash
# 检查 MCP Server 健康状态
curl http://localhost:9090/health

# 检查 Admin Panel
curl http://localhost:9091/admin/login
```

## 故障排查

### 容器无法启动

```bash
# 查看容器日志
docker logs unimcpsim

# 检查端口占用
netstat -tlnp | grep -E '9090|9091'
lsof -i :9090
lsof -i :9091
```

### 数据库问题

```bash
# 进入容器检查数据库
docker exec -it unimcpsim /bin/bash
ls -la /app/data/
sqlite3 /app/data/unimcp.db ".tables"
```

### 网络问题

```bash
# 检查容器网络
docker inspect unimcpsim | grep -A 20 "NetworkSettings"

# 测试容器内部网络
docker exec unimcpsim curl -v http://localhost:9090/health
```

### 权限问题

```bash
# 检查数据目录权限
ls -la ./data/

# 修复权限（如需要）
sudo chown -R 1000:1000 ./data ./logs
```

### 镜像构建失败

```bash
# 清理构建缓存后重试
docker builder prune -f
docker build --no-cache --build-arg VERSION=2.13.0-rc.2 -t unimcpsim:2.13.0-rc.2 .
```

## 生产环境建议

### 安全配置

1. **修改默认密码**：首次登录后立即修改 admin 密码
2. **限制端口暴露**：Admin Panel (9091) 建议仅内网访问
3. **使用 HTTPS**：通过反向代理（Nginx/Traefik）配置 SSL

### 反向代理示例（Nginx）

```nginx
server {
    listen 443 ssl;
    server_name mcp.example.com;

    ssl_certificate /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    # MCP Server
    location / {
        proxy_pass http://127.0.0.1:9090;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}

server {
    listen 443 ssl;
    server_name mcp-admin.example.com;

    ssl_certificate /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    # Admin Panel
    location / {
        proxy_pass http://127.0.0.1:9091;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### 资源限制

在 docker-compose.yml 中添加资源限制：

```yaml
services:
  unimcpsim:
    # ... 其他配置
    deploy:
      resources:
        limits:
          cpus: '2'
          memory: 1G
        reservations:
          cpus: '0.5'
          memory: 256M
```

### 日志轮转

```yaml
services:
  unimcpsim:
    # ... 其他配置
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
```

## 版本更新

先备份 `./data` 并记录正在运行的镜像标签。从源码升级时，在目标版本的工作副本中更新 `UNIMCPSIM_VERSION` 和 `UNIMCPSIM_IMAGE`，再执行 `docker compose up -d --build`。使用离线包时按上文校验、导入并切换标签。升级后检查 `/health` 和后台登录，使用授权的产品地址完成握手及工具列表验证。
