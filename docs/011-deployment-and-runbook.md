# 011｜VM Docker Compose + 本机后端：部署与运维教程

> 版本 0.1 · 2026-11-06 · 假设 VM Ubuntu 24.04 LTS amd64、本机 Windows PowerShell；其他系统先调整安装命令

## 0. 先区分哪些现在能做

本次已有 `deploy/vm` 中的 Compose、环境模板和 PostgreSQL bootstrap，可按第 1–7 步启动**基础设施**。仓库还没有 Python 后端、依赖锁文件、迁移和 worker；第 8–10 步定义**实现后**的标准启动/验收入口，不要把尚不存在的命令当已交付应用。

部署过程中不需要在本机安装 Docker。VM 运行数据库容器，本机 Python 程序经 SSH 访问 VM，DeepSeek 是远程 API，本地只下载 embedding 模型。本文不会让你把 API key 配进 Codex 或其他聊天应用的全局设置。

## 1. 拓扑、地址和准备

```text
本机浏览器/客户端 -> 127.0.0.1:8000 FastAPI（本机）
本机 API/worker -> 127.0.0.1:15432 SSH 隧道
SSH 隧道 -> <VM_HOST>:22 -> VM 127.0.0.1:5432 -> PostgreSQL 容器
本机 API/worker -> https://api.deepseek.com
本机 worker -> 已批准的 LlamaParse 服务
```

准备 VM 地址、普通 sudo 用户、SSH 密钥、磁盘容量与外网/镜像源访问。VM 建议 4 vCPU/8 GiB/100 GiB SSD，实际按容量和负载调整。本机与 VM 时间同步。云安全组/VM 防火墙仅允许所需来源访问 SSH；**不开放 5432 到公网**。API 首版仅本机使用。

以下 PowerShell 中把占位值替换成实际值：

```powershell
$RagVmHost = '192.168.56.20'
$RagVmUser = 'ubuntu'
ssh "$RagVmUser@$RagVmHost"
```

首次 SSH 提示主机指纹时，向 VM 控制台或管理员核对 fingerprint 后接受，不盲目绕过校验。`<VM_HOST>` 在 Bash 文本中是说明占位，不应原样输入。

## 2. VM 安装 Docker Engine 与 Compose 插件

下面全部在 **VM Bash** 执行。已有 Docker 时先查看版本/来源，避免破坏已有工作负载。全新 Ubuntu VM 可按 Docker 官方 apt 仓库安装流程操作；与当前页面有差异时以 [Ubuntu 安装文档](https://docs.docker.com/engine/install/ubuntu/) 和 [Compose 插件说明](https://docs.docker.com/compose/install/linux/) 为准。

```bash
cat /etc/os-release
uname -m
df -h
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
```

创建 apt 源文件（以下是一个完整 heredoc）：

```bash
RAG_UBUNTU_CODENAME=$(. /etc/os-release && echo "$VERSION_CODENAME")
RAG_DPKG_ARCH=$(dpkg --print-architecture)
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $RAG_UBUNTU_CODENAME
Components: stable
Architectures: $RAG_DPKG_ARCH
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker run --rm hello-world
sudo docker compose version
```

预期：hello-world 成功，compose 显示版本。本文一直用 sudo，不要求把用户加到具有高权限的 docker 组。若公司网络不能访问 Docker 源，使用组织批准的镜像/包源，记录差异，不随意复制未知安装脚本。

## 3. 上传配置到 VM

在 **本机 PowerShell**：

```powershell
Set-Location 'F:\Project\my-repository'
ssh "$RagVmUser@$RagVmHost" 'mkdir -p ~/techdoc-infra'
scp -r .\deploy\vm\. "$($RagVmUser)@$($RagVmHost):~/techdoc-infra/"
```

在 **VM Bash** 检查：

```bash
cd ~/techdoc-infra
ls -la
ls -l init
sed -i 's/\r$//' init/10-bootstrap.sh
if [ ! -e .env ]; then cp .env.example .env; fi
chmod 600 .env
```

目录应含 compose.yaml、.env.example、init/10-bootstrap.sh。仅在.env不存在时复制模板，重复教学步骤不会覆盖既有密码。`sed` 仅去除这个已知脚本的 Windows CRLF，避免容器提示 `bash\r`。如果 scp 没复制隐藏模板，显式从本机执行 `scp .\deploy\vm\.env.example ...`，不要用空环境文件继续。

## 4. 设置四个独立数据库密码

在 **VM Bash** 用编辑器打开 `.env`，分别给 POSTGRES_PASSWORD、RAG_APP_PASSWORD、RAG_WORKER_PASSWORD、RAG_MIGRATOR_PASSWORD 设置不同强密码。可逐个用 `openssl rand -hex 24` 生成，安全保存到密码管理器；不要提交 `.env` 或把结果发进聊天。

默认镜像为 `pgvector/pgvector:pg17`，选择 PostgreSQL 17 固定主版本。首次验证可使用此 tag，验证后记录实际 digest 并写回 PGVECTOR_IMAGE，避免 tag 漂移。更新数据库主版本需要正式迁移，不直接把 pg17 改成 pg18 复用原卷。

bootstrap用psql的`\getenv`读取容器环境，不将密码作为命令行参数。当前Compose仍将数据库秘密作为容器环境注入，拥有VM root/Docker管理权的人可读取；VM管理权限本身必须受控。要求更强秘密隔离时改用组织secret manager/Compose secrets并调整初始化读取方式，不能把.env权限当作对root的隔离。

```bash
sudo docker compose config --quiet
sudo docker compose pull
sudo docker image inspect pgvector/pgvector:pg17 --format '{{index .RepoDigests 0}}'
```

`config --quiet` 只验证，不把包含密码的展开配置打印到终端/日志。把 inspect 输出的 `pgvector/pgvector@sha256:...` 填入 `.env` 的 PGVECTOR_IMAGE；不要照抄省略号。

## 5. 启动和检查数据库

```bash
sudo docker compose up -d
sudo docker compose ps
sudo docker compose logs --tail 80 postgres
sudo docker compose exec -T postgres psql -U postgres -d techdoc -c 'SELECT version();'
sudo docker compose exec -T postgres psql -U postgres -d techdoc -c "SELECT extname, extversion FROM pg_extension WHERE extname='vector';"
sudo docker compose exec -T postgres psql -U postgres -d techdoc -c '\du'
sudo docker compose exec -T postgres psql -U postgres -d techdoc -c '\dn'
```

预期：postgres healthy；vector 有一条记录；rag_app/rag_worker/rag_migrator 三角色存在；app/rag_vectors/checkpoints 三 schema 存在。healthy 只说明 PostgreSQL 接受连接，不证明业务迁移/模型/向量索引完成。

bootstrap 只在**空数据卷首次初始化**运行。以后改 `.env` 不会更改已有角色密码；需管理员通过交互式 psql `\password rag_app` 等轮换，再更新本机配置。也不要为重跑初始化随手删除数据卷。初始化中途失败先看日志/备份数据，由管理员修复缺失步骤；不可把 `docker compose down -v` 当通用排错命令。

## 6. 建立本机数据库隧道

单独打开一个 **本机 PowerShell** 窗口并保持运行：

```powershell
$RagVmHost = '192.168.56.20'
$RagVmUser = 'ubuntu'
ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L 127.0.0.1:15432:127.0.0.1:5432 "$RagVmUser@$RagVmHost"
```

它不显示 shell，保持空白是正常的。再开本机窗口验证：

```powershell
Test-NetConnection 127.0.0.1 -Port 15432
```

预期 TcpTestSucceeded=True；这仅测端口，不验证密码。15432 避免和本机已有 PostgreSQL 的 5432 冲突。隧道断开会触发 API readiness 503，重连后连接池需要丢弃坏连接并重建。开发阶段手动保持隧道；有人值守试点可用组织批准的服务管理方式常驻 SSH，不能依赖人的终端保证 7×24。

## 7. 验证本机真实数据库认证

本机已有 psql 时运行下列命令，`-W` 交互输入对应密码，避免把密码写进命令行：

```powershell
psql -h 127.0.0.1 -p 15432 -U rag_app -d techdoc -W -c 'SELECT current_user, current_database();'
```

没有 psql 时，可用后续 Python 依赖中的 psycopg；在临时诊断环境安装并交互连接：

以下回退路径要求本机已有uv，先运行`uv --version`。若提示找不到命令，在支持WinGet的Windows上按[Astral官方安装说明](https://docs.astral.sh/uv/getting-started/installation/)执行`winget install --id=astral-sh.uv -e`，安装后重新打开PowerShell验证。没有WinGet时按同一官方页面选择受信安装器，不绕过组织软件安装策略。uv首次创建Python3.11环境可能下载解释器，需本机联网；已有可用Python/psql也可直接用，不要求为检查数据库重复装环境。

```powershell
uv venv .venv-infra-check --python 3.11
uv pip install --python .venv-infra-check\Scripts\python.exe 'psycopg[binary]'
@'
import getpass
import psycopg
password = getpass.getpass('rag_app database password: ')
with psycopg.connect(host='127.0.0.1', port=15432, dbname='techdoc', user='rag_app', password=password, connect_timeout=5) as conn:
    print(conn.execute('SELECT current_user, current_database()').fetchone())
'@ | .\.venv-infra-check\Scripts\python.exe -
```

该临时环境只验证基础设施，不是后端依赖锁。这里也未执行上述联网安装；由实施人员在本机运行。预期输出 rag_app/techdoc；账户错误要查密码/初始化，不能把 API 账号改成 postgres 规避。

## 8. 实现后的本机依赖和环境配置

**本节依赖 012 的 M0–M1 实现完成。** 目标 Python 3.11，uv 管理项目依赖，提交 pyproject.toml/uv.lock。主要包族：fastapi/uvicorn、pydantic-settings、sqlalchemy/alembic/psycopg、llama-index-core/readers-file/vector-stores-postgres/embeddings-huggingface/retrievers-bm25/llms-openai-like、langgraph/langgraph-checkpoint-postgres、DeepSeek 兼容客户端、LlamaParse 官方 SDK、RAGAS、pytest。锁定兼容版本，不一次无脑安装所有最新包。

建议本机环境变量（在实现时提供根目录 `.env.example` 并从进程环境/本机 `.env` 读取）：

```dotenv
APP_ENV=local
AUTH_MODE=dev
API_HOST=127.0.0.1
API_PORT=8000
DB_HOST=127.0.0.1
DB_PORT=15432
DB_NAME=techdoc
DB_APP_USER=rag_app
DB_APP_PASSWORD=<仅本机填写>
DB_WORKER_USER=rag_worker
DB_WORKER_PASSWORD=<仅本机填写>
DB_MIGRATOR_USER=rag_migrator
DB_MIGRATOR_PASSWORD=<仅本机填写>
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_API_KEY=<仅本机填写>
DEEPSEEK_THINKING=disabled
LLAMA_CLOUD_API_KEY=<外发审批通过后填写>
EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
EMBEDDING_REVISION=<M0锁定的真实commit>
EMBEDDING_DIM=512
DATA_ROOT=F:/Project/my-repository/.local-data
RETRIEVAL_PROFILE=D1
QUERY_DEADLINE_SECONDS=50
```

用 SQLAlchemy URL.create 或驱动字段构造连接，不手工拼带特殊字符的密码 URL。API、worker、迁移各用自己的账号。embedding revision 必须填真实 commit，不保留尖括号。LlamaParse key 没配时只允许不需要它的合成 MD/TXT 链路，复杂 PDF 明确报配置缺失。

模型下载缓存放本机，第一次启动预下载并校验，不在每个 API 请求里下载。不要给本机虚拟环境配置 PostgreSQL 容器服务名 `postgres`：它只能在 VM 的 Compose 网络内解析，本机应连接隧道地址。

## 9. 实现后的标准启动顺序

计划实现下列入口后才能执行：

```powershell
Set-Location 'F:\Project\my-repository'
uv sync --frozen
uv run python -m techdoc.cli doctor
uv run alembic upgrade head
uv run python -m techdoc.cli init-framework-storage
uv run uvicorn techdoc.main:app --host 127.0.0.1 --port 8000
```

doctor 验证配置/网络/DB角色/embedding revision；迁移使用 rag_migrator，框架存储初始化同样使用迁移角色并指定 schema；API 用 rag_app，不自动建表。另一个本机窗口运行：

```powershell
uv run python -m techdoc.worker
```

顺序：VM DB → SSH 隧道 → doctor/迁移 → embedding 预热 → API → worker → 上传/审核/构建/发布。停止 API 不删除数据库；停止 worker 后 queued 任务继续保留，running 经租约恢复。

## 10. 实现后的冒烟验收

1. `Invoke-RestMethod http://127.0.0.1:8000/health/live` 和 ready 均成功。
2. 用合成 MD 手册导入/审核/发布；询问 1.0/2.0 管理端口，分别得到 9443/8443 及章节引用。
3. 问无答案问题得到 refused；故障 E104 进入只读检查并等待反馈。
4. 停 API、重启并续接；重复反馈不推进两步。
5. 临时关闭重排服务得到明确降级，关闭必需证据审核得到 503。
6. 重启 PostgreSQL/断隧道，验证可观察错误与重连，不能假回答。
7. 保存迁移版本、镜像 digest、模型指纹、日志和每项结果。

真实 PDF、页码、表格和 OCR 验收另跑，不拿 MD smoke 替代。

## 11. 数据库备份与恢复演练

先在 **VM Bash** 建受限备份目录，生成容器内 custom 格式 dump，再 docker cp 到 VM，避免 PowerShell 对二进制 stdout 重定向的编码风险：

```bash
cd ~/techdoc-infra
install -d -m 0700 backups
RAG_STAMP=$(date -u +%Y%m%dT%H%M%SZ)
sudo docker compose exec -T postgres pg_dump -U postgres -d techdoc -Fc -f /tmp/techdoc.dump
RAG_PG_CID=$(sudo docker compose ps -q postgres)
sudo docker cp "$RAG_PG_CID:/tmp/techdoc.dump" "backups/techdoc-$RAG_STAMP.dump"
sudo chown "$(id -u):$(id -g)" "backups/techdoc-$RAG_STAMP.dump"
chmod 600 "backups/techdoc-$RAG_STAMP.dump"
sha256sum "backups/techdoc-$RAG_STAMP.dump"
sudo docker compose exec -T postgres pg_restore --list /tmp/techdoc.dump >/dev/null
```

试点每天备份一次，保留/加密策略按 010；定时化后给每次 dump 独立临时名并防并发。`pg_dump` 不备份角色/密码，角色由 bootstrap 和密钥管理重建；也不备份本机文件。记录数据库版本、vector 扩展版本、角色恢复办法与 dump hash。

一致文件备份：先暂停发布/删除/摄入写入，等待正在发布事务结束；记录备份 cut 和 manifest；打包本机 DATA_ROOT（加密后 scp 到 VM 独立备份目录），再完成 DB dump，核对数据库引用的全部原件/解析/稀疏文件存在，最后恢复写入。单独复制数据库卷或只备数据库都不满足完整恢复。

恢复演练优先在**独立测试 VM/独立 Compose 项目和端口**进行，不覆盖现有 techdoc。完成 bootstrap 角色/扩展后，在测试实例建空库 techdoc_restore，用 `pg_restore --no-owner --no-privileges --exit-on-error` 导入；此选项会改变所有权/授权，因此演练中显式重授角色权限并检查，不能把能读超级用户库当应用恢复成功。恢复本机文件到新的 DATA_ROOT，验证引用/模型指纹、查询和 checkpoint 后才记录 RTO。

正式恢复使用审核过的具体恢复脚本，先核对目标主机/数据库、停止相关写入并备份现状；不在教程里给未经确认的覆盖生产库命令。

## 12. 常见故障定位

| 现象 | 先查 | 处理 |
|---|---|---|
| Compose 报密码未设置 | .env 是否位于 compose 同目录、值是否为空 | 填四个独立密码；不打印展开配置 |
| container unhealthy | docker logs、磁盘、初始化脚本 LF | 修正已知配置；不要删除卷尝试 |
| vector 不存在 | 是否使用 pgvector 镜像、bootstrap 是否执行 | 管理员确认扩展权限后补建；保留错误证据 |
| 改密码后仍旧密码 | 是否已有 PG 数据卷 | `\password` 真正修改角色；同步本机秘密 |
| 本机端口不通 | SSH 窗口、ExitOnForwardFailure、本机15432冲突 | 修复隧道；查 VM localhost5432 是否监听 |
| 密码失败 | rag_app 是否创建、用的是哪角色密码 | 核对角色，不切超级用户当日常账户 |
| 能连DB但没有表 | 是否只做了 bootstrap | 完成后端迁移；本次文件不包含业务 migration |
| PGVectorStore 想建表而 API 无权限 | 适配器 perform_setup/初始化开关、迁移角色 | M0 固化建表，运行时关闭自动 setup |
| model_not_found/401/429 | base_url/model/API key/余额与限额 | 按供应商错误分类；不把聊天模型当 embedding |
| JSON 只有空格/被截断 | content.strip、finish_reason、输出预算 | 有限修复，失败返回 502，不直接信任解析 |
| 文档可检索但原件打不开 | 本机 DATA_ROOT 与原件是否存在/有权 | 恢复文件或修复路径；不伪造页链接 |
| 本机休眠后不可用 | 后端、worker、SSH 都在本机 | 唤醒并启动；持续服务需迁到常在线机器 |

## 13. 可观察性与日常操作

结构化日志包含 trace/query/session/job/generation ID、stage、耗时、模型别名/返回 ID、token、degradation、错误码。指标包含队列长度/最老任务、解析失败页、检索空率、闸门四类、拒答/覆盖率、重排降级、模型错误、隧道/DB 连接、费用、磁盘与备份年龄。

首版可 JSON 日志+本机汇总报告；有长期试点才加 Prometheus/Grafana，不为了面试一次性上所有 infra。推荐告警是备份超过26h、磁盘不足、任务长时间无心跳、关键依赖持续失败；具体阈值依据试点观测，避免把业务无答案当系统宕机。

VM 常用命令：`sudo docker compose ps`、`logs --tail 100 postgres`、`restart postgres`、`stop`、`start`。普通 `down` 会停止并移除容器/网络但保留命名卷；仍应先确认影响，任何带 `-v` 的删卷操作都不作为日常步骤。升级先做备份和恢复演练，再在测试环境验证兼容，最后安排停机窗口。
