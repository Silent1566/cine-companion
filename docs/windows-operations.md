# 影伴 Windows 目录版：构建、启动、备份与恢复

## 从源码重建（维护者）

在仓库根目录使用 PowerShell 7。需 Windows、本地 NTFS、Python 3.12（SQLite 带 FTS5）、Node.js 22.12+，以及按锁文件事先准备好的 `backend/.venv` 和 `frontend/node_modules`。构建不联网安装依赖，不启动应用，不读取工作区数据目录或 `.env`，也不使用旧的 `backend/static`。

```powershell
$name = "Release-$(Get-Date -Format yyyyMMdd-HHmmss)"
.\backend\.venv\Scripts\python.exe -B scripts/build_windows_release.py --name $name
if ($LASTEXITCODE) { throw "Release build failed" }
Get-ChildItem ".windows-release/$name" -Recurse -File | Group-Object Extension
```

产物是 `.windows-release/<名称>/`，省略 `--name` 时名为 `Release`。重建换新名，禁止覆盖。构建在 `frontend/.windows-stage-*` 复制前端源码，借用上级依赖，Vite 输出到 `.windows-release/.stage-*`；校验后仅保留运行模块、迁移、依赖声明和锁、生成的 HTML/JS/CSS、`scripts/windows.ps1` 和本文。新增后端模块或迁移须先审查 `scripts/build_windows_release.py` 的明细白名单。不要将装过依赖或已运行过的目录当作原始分发包。

可选验收（在上一步的源码根目录，使用已有开发依赖）：

```powershell
$env:CINE_TEST_WINDOWS_RELEASE = ".windows-release/$name"
.\backend\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q backend/tests/test_windows_release_backup.py backend/tests/test_windows_release.py
Remove-Item Env:CINE_TEST_WINDOWS_RELEASE
```

测试使用合成临时库，将旧版库副本交给产物里的 FastAPI 工厂初始化，进程内检查健康页、首页和静态资源；不用真实模型、站源或正在运行的服务。

## 首次运行（使用者）

这是源码后端 + 预构建网页，不是自包含 EXE。复制整个新产物目录到可写位置，以下命令在该目录执行。使用 PowerShell 7、Python 3.12（含 FTS5）和 uv；首次按锁文件准备运行依赖需要网络或已填充的 uv 缓存。已有匹配环境时可跳过同步，在各命令后加 `-Python <python.exe 的路径>`。无需 Node、开发工具、Ollama 或模型权重。

```powershell
uv --directory backend sync --frozen --no-dev --python 3.12
if ($LASTEXITCODE) { throw "Runtime setup failed" }
$work = Join-Path $env:LOCALAPPDATA ("CineTrial-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work
.\scripts\windows.ps1 start -DataDirectory "$work/current" -Port 18765
```

仅监听 `127.0.0.1`。浏览器打开 `http://127.0.0.1:18765/`；`/api/v1/health` 返回 `status: ok`。端口占用时改用空闲端口，不要关闭其他服务。数据写入显式目录的 `cine.db`。启动会自动迁移该库；演练只能指向新目录或副本。按 Ctrl+C 结束本次启动。脚本不加载 `.env`，如需鉴权由使用者单独配置进程环境中的 `CINE_API_TOKEN`，不要写入分发目录。

## 回忆和手账迁移（与启动相互独立）

以下在同一 PowerShell 会话、已关闭试用实例后运行。先在试用库创建几条回忆与手账。存档与目标库均须使用**未占用的新文件名**；父目录需已存在、可写且支持硬链接。保留原目录，切勿在运行中复制单个 `.db` 或混用旧 WAL 文件。

```powershell
.\scripts\windows.ps1 backup -Database "$work/current/cine.db" -Archive "$work/history.cinebackup"
if ($LASTEXITCODE) { throw "Backup failed" }
New-Item -ItemType Directory -Path "$work/restored"
.\scripts\windows.ps1 restore -Archive "$work/history.cinebackup" -TargetDatabase "$work/restored/cine.db"
if ($LASTEXITCODE) { throw "Restore failed" }
.\scripts\windows.ps1 start -DataDirectory "$work/restored" -Port 18765
```

检查同一角色的回忆检索和手账详情，再决定用哪个数据目录。回退时停止试用实例，改回旧版程序和保留的原目录。程序不做原地恢复、覆盖、合并或降级。

- 范围：角色、回忆（含替代关系）、手账、观影会话及参与者、口味和里程碑；重建活跃回忆全文索引。外部头像回退到内置形象。不迁移聊天原文、字幕、截图、独立媒体库和评分、站源配置、Provider、MCP、插件、密钥配置或权重。
- 格式：v1 ZIP 内含 `manifest.json` 和筛选后的 `cine.db`（最大 2 GiB）。备份读 SQLite 一致性快照；恢复先在目标旁的临时目录核对版本、大小、SHA-256、SQLite 完整性、外键、归属和替代链，再按本版迁移建新库并原子创建新文件。仅接受已知迁移序列，不接受更新的未知版本。
- 返回码非零时停止后续操作，检查输入格式、空间、权限、版本及目标路径（包括 `-wal`、`-shm`、`-journal`）；不要删除旧数据重试。存档未加密，摘要不认证来源；文字仍可能含个人信息。仅使用自己信任的备份，保存在私有目录，切勿混入 Release。
