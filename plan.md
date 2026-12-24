# codesync (dev-tools V2) — 开发计划

### 2.44.0 从主目录接续开发

- 用户始终打开原项目。工具先按项目读取私有登记，按已确认的工作选择位置，接收前再核实本机文件。已有同级工作树不迁移。
- 通过 Git 双向链接、源仓库身份和私有登记共同核对工作树。新建的后台分支使用独立私库引用，仅能沿已核实的祖先前进。
- 用两个独立克隆验证跨机恢复暂存区、工作树、新增文件与开发提交。正式库和独立私库分别比对，覆盖登记丢失、目标已占用、分叉和移出后台区域。
- 复现部分提交后草稿基线不同、分叉后已提交的独立工作仅留本机。联合写入提交和草稿，分别核对两条引用的原值。连续保存、全量同步、快推各自验证两端分叉备份，接收操作保持只读。
- 在临时正式仓库加入同名分支，复现 `push.default=matching` 会从主目录带出其他分支的情况。普通推送和影子同步都检查批量推送范围，并用两份独立仓库验证隐私边界。
- 复现前台测试向当前用户的守护进程写入完成信号，推迟后台回执更新。测试改用单独配置，连续草稿模式保留独立巡检周期。重新核实过期项目和本地空目录差异，不延长旧回执的有效期。
- 在三台 Windows 上复现前台创建工作树时，后台文件事件因让路重试导致已核实的主目录失去回执。只在尚未开始读取时保留上次记录，重试期间不对外确认。测试覆盖重新核对后未变、提交变化、文件修改、来源变化和采集失败。
- 在 Windows 的长路径临时仓库复现分叉备份无法创建 Git 锁文件。后台提交用工作标识和提交号的完整摘要，后台草稿用快照号，保留普通分支和旧备份。验证两类分叉都能读取原版本。
- 整体验证覆盖原生文件事件、休眠提示、已有副本、未做全量巡检和刚重启的接收端。发布前核对三平台兼容性、安装包和版本保护。

### 2.43.1 手动快推回执

- Windows 的远程登录与桌面会话可能具有不同的 GitHub 授权。实测远程进程无法核实私有仓库时，
  客户端拒绝写入，但外层命令仍可能返回成功。
- 采用当前用户的本机一次性请求，由已运行的守护进程执行固定操作。仅匹配本次请求的回执可确认结果。
  测试并发、过期、重启、异常、目录不可用、版本保护和实际跨进程往返。保留直接快推和锁屏流程。

### 2.43.0 正式提交与草稿衔接

- 实测在推送正式提交和归档私有草稿之间，其他机器会等待原机后续同步。两个克隆复现原机推送后立即离线，覆盖全暂存、全未暂存、部分暂存、接收过程再次编辑、远端变化和下一份草稿发布。
- 为手工提交的仓库增加仅适用于私有草稿的显式选择，检查配置往返读写、工作树继承、错误配置拒绝及显式提交路径保持原排除。
- 继续以三平台完整回归、真实文件监控、休眠信号、离线恢复、正式包校验和多机工作区复核作为发布依据。

### 2.42.2 同时接入同名工作树

- 多机首轮同步时有 14 组登记被重复提交，独立读取确认其内容一致。补充只读复核，接受相同登记的不同提交时间。
- 验证另一端先登记、回执丢失、只读回查失败、登记不一致、部分批次、原有登记变化和身份验证失败，保留所有本地文件。

### 2.42.1 访问失败恢复

- 覆盖普通桌面账户读不到新增工作树时的错误处理，保留待处理项目并在权限恢复后核验新一轮同步。
- 主目录仍使用已登记分支时单独提示待交接，继续处理其余工作树。检查不存在提前确认或文件覆盖。

### 2.42.0 持续保存与换机接收

- 按一级工作区合并事件，连续输入时定期保存，系统通知提前触发。覆盖三种桌面系统的原生监听和轮询回退。
- 先保留本地恢复点，再验证私库身份和原对象。网络失败、推送丢失响应和交错编辑必须可恢复。
- 用独立双克隆演练分支、暂存区、未跟踪文件、忽略文件碰撞、接收期间的改动和私有工作树登记。
- 发布验收包括全套测试、构建产物与源码逐文件比对、按设备升级、真实私库回执和工作区一致性检查。

- 补充跨文件系统的可执行位往返测试。会话检测独立于保存队列，覆盖进程退出、权限不足和项目排除。

### 2.41.0 私有草稿

- 将正式分支与草稿目标分开。验证仓库身份与写权限，覆盖普通同步、快推、冲突与清理。
- 使用两个独立 Git 仓库演练恢复、并发写入、目标不可用与地址重写。发布前运行全量测试和 Ruff。
- 本地验收通过。专项 49 项，CodeSync 全量 940 项通过、1 项跳过，PortableCodex 62 项通过、18 项跳过。Ruff 通过。隔离目录从两种私有目标只读恢复，工作区指纹一致。
- 升级各设备前保留旧配置与工作区，验证私库访问、安装版本及后台任务后再恢复草稿同步。

> **上一阶段**：`codesync 2.40.4` 已发布（修复后台守护全量同步期间前台 `codesync sync` 静默等待无输出及 `daemon status` 缺少首轮实时状态记录问题，支持前台命令秒级抢占让锁与零窗口静默守护）；`portablecodex` 继续作为同仓库下职责独立的子项目维护。V1 已 frozen 为 `v1.0.0` release。

### v2.40.0（2026-11-30）— Shadow WIP 零感影子同步、Dropbox 全目录语义与跨平台守护进程（已完成）

#### 1. 核心目标与设计取舍

解决多机（办公室 Windows PC ↔ 家里 Windows PC / Mac mini / Ubuntu）切换时的最大摩擦：**“人离开电脑时不会特意打开终端敲 `codesync sync`，而旧的 `chore: auto-commit` 又会污染正式分支历史并抹平编辑器的未提交修改高亮现场。”**

确立 **方式 ①（统一影子同步协议）**：
- **正式分支只承载人工/Agent 有意识的 `git commit`**：无论后台守护自动运行还是手动执行 `codesync sync`（默认 `commit.mode = "shadow"`），未提交的工作区改动一律打包到远端隐藏命名空间 `refs/codesync/wip/<branch_key>`，**绝不移动 `refs/heads/<branch>`**。保留 `commit.mode = "commit"` / `--commit` 兼容旧版自动正式提交。
- **跨机完整保留编辑现场**：目标机器拉取时保持 `HEAD` 不变，用 `index_tree` 还原暂存区、用 `worktree_tree` + `empty_dirs` 铺回工作区文件与空子目录，使另一台机器打开 VS Code / Cursor 时侧边栏的 `Modified` / `Staged` / `Untracked` 状态与离开上一台机器时完全一致。
- **旧草稿自动消融（防次日假冲突）**：本机 `~/.config/codesync/wip-state.json` 记录已上传/已应用草稿的工作区指纹（`worktree_tree + index_tree + empty_dirs + base_head`）。当另一台机器接力修改产生新快照 `E2` 或正式提交 `C1` 后，原机器再次同步时若检测到本地脏工作区仍严格等于上次已同步的旧草稿 `E1`（无新增离线修改），先将 `E1` 留存至本地隐藏备份引用 `refs/codesync/local-backup/<ts>`，再静默平滑推进到 `E2` 或 `C1`，零冲突打扰。
- **主动放弃草稿不诈尸**：若某台机器已应用快照 `E1` 后，用户主动 `git restore` / `checkout` 清空了工作区（变为 clean 且 `remote_wip == last_applied_wip`），下次 push 自动清理远端 `refs/codesync/wip/<branch_key>`，避免旧草稿反向复活。
- **真双机离线冲突 Fail-Closed**：两台机器在未联网状态下各自对同一分支产生了未同步的本地修改时，绝不覆盖任何一方工作区；将本机草稿备份至 `refs/codesync/wip-conflict/<host>-<branch_key>`，保留本地现场并登记 `followups` + 系统桌面通知。

#### 2. `SyncRepos` 全目录 Dropbox 语义闭环

将 `code_roots`（如 `SyncRepos`）视为“底层为 Git 仓库群的 Dropbox 同步根目录”，除显式忽略项外全部自动纳管：
- **顶层空目录自动建库同步**：新建空目录（如 `SyncRepos/new-idea/`）不再被 `publish` 跳过；在 `shadow` 默认模式下执行 `git init -b main` + `git commit --allow-empty -m "chore: init repository"` + 创建 GitHub 私有库并推送，工作区**零多余文件（不强写 `.gitignore` 或 `.gitkeep`）**，其他机器 clone 后同样是合法空目录。
- **新目录非空草稿无损接管**：新建非空无 `.git` 目录在 `shadow` 模式下同样以 `--allow-empty` 建立根提交并创建私有库，目录内尚未手动 commit 的文件直接走 Shadow WIP 同步，既上云又保留未提交状态。
- **无侵入隐式安全排除与超大文件隔离**：当仓库自身没有 `.gitignore` 时，Shadow WIP 临时索引通过进程级 `-c core.excludesFile=<temp>` 默认排除敏感凭据（`.env*` 但放行 `.env.example`、私钥证书等）与构建缓存（`node_modules/`、`.venv/`、`__pycache__/`、`.DS_Store`），不改动用户工作区文件；对 `>95 MiB` 单文件自动排除在快照之外并提示待办，绝不把大文件焊死进历史导致整个仓库无法推送。
- **跨机同步的 `.codesyncignore`**：支持在 `code_root/.codesyncignore` 中声明忽略的顶层目录或根文件名，统一作用于 `github_auto`、`publish`、`shadow_wip` 与根目录散落文件同步。
- **根目录散落单文件同步（`root_files.py`）**：将 `code_root` 下直接存放的单文件（含 `.codesyncignore`）隔离镜像至 `~/.config/codesync/root-files/<owner>/` 并关联隐藏私有仓库 `<owner>/codesync-root-files`（常规 repo 扫描与 auto-clone 自动排除该管理仓库，和 `codesync-journal` 同级），避免在 `SyncRepos` 根目录直接建 `.git` 误伤子仓库。
- **资源管理器 / Finder 直接改名同步与 `rename` 状态修复**：
  - 修复 `codesync rename` 后未即时同步更新 `known-repos.json`（`Known` / `Repositories`）及 `missing_for_archive` 未校验 `Repositories` 历史 `repo_id` 的边界缺陷；
  - 当用户在 Explorer / Finder 中直接修改已纳管仓库的目录名（非 `--local-only` 标记）时，`github_auto` 通过同一 `repo_id` / `origin` 的路径变化自动识别改名意图，联动更新 GitHub 仓库名、`origin` URL 与其他机器目录名。

#### 3. 跨平台零依赖后台守护进程（`codesync daemon`）

保持 `pyproject.toml` **零第三方依赖**、所有子进程经 `proc.run` 受控执行：
- **双节奏调度引擎（`daemon.py`）**：
  - **本地变更防抖环**（默认每 15s 轻量扫描目录树 `mtime`，耗时 `<100ms`）：检测到仓库或根目录文件变化后启动防抖计时；静默稳定满 `debounce_seconds`（默认 180s）且无活跃 `.git/index.lock` 时，**仅对发生变化的仓库**执行定向增量同步（2～3 秒完成）。
  - **远端增量巡检与唤醒环**（默认每 600s + 进程启动时 + 睡眠唤醒时钟跳变检测时）：通过 GitHub 列表 `pushedAt` 与远端引用比对快速定位云端变化的仓库，拉取新仓库、正式提交与远端 Shadow WIP 快照。
  - **后台删除保护**：守护模式下默认不自动执行远端归档（`[daemon] archive_on_delete = false`），发现本地缺失已知目录时仅发温和桌面通知，留给显式 `codesync sync` 或 `codesync delete` 确认，彻底杜绝无人值守误删。
- **子命令体系**：
  - `codesync daemon install`：跨平台一键注册用户态自启（Windows 计划任务登录无窗口自启 + `Win+L` 会话锁屏即时 `flush` 钩子；macOS `~/Library/LaunchAgents/com.tinyvane.codesync.plist`；Linux `~/.config/systemd/user/codesync.service`）。
  - `codesync daemon uninstall`：停止并移除自启服务/任务。
  - `codesync daemon status`：显示安装状态、守护 PID、最近同步时间、防抖队列与日志摘要。
  - `codesync daemon run [--once]` / `codesync daemon flush`：守护主循环与离开锁屏时的快速冲刷入口。
- **异常时才出声的跨平台通知**：正常同步 100% 静默；仅在双机草稿冲突、rebase 冲突、超大文件跳过时调用原生系统通知（Windows Toast / macOS `osascript` / Linux `notify-send`）。

#### 4. 分阶段实施清单

- [x] 阶段 1：`plan.md` 架构落盘 + 修复 `reserved_names.py` 与 `test_reserved_names.py` 在 Windows 10 下的设备名与符号链接兼容。
- [x] 阶段 2：实现 `src/codesync/shadow_wip.py`（临时索引快照打包、`index_tree` 父提交对象可达性、`worktree_tree` + `empty_dirs` 无损铺回、旧草稿自动消融、主动丢弃识别、`>95 MiB` 排除与状态账本），接入 `sync.py` 与 `status.py`（`+wip-synced` 状态展示）。
- [x] 阶段 3：升级 `publish.py`、`github_auto.py`、`rename.py` 与新增 `src/codesync/root_files.py`、`src/codesync/ignore_rules.py`（支持顶层空目录建库、`.codesyncignore`、根目录单文件镜像、Explorer/Finder 改名自动同步及 `repo_id` 归档核验）。
- [x] 阶段 4：实现 `src/codesync/daemon.py` 与 `cli.py` 中文子命令/帮助接入（`install` / `uninstall` / `status` / `run` / `flush`）。
- [x] 阶段 5：编写完整单测与真实本地 Git 端到端回归测试（覆盖双机草稿接力、次日旧草稿自动消融、主动放弃草稿、双机离线冲突、空目录与空子目录、根目录单文件、Explorer 改名、守护防抖与跨平台注册），更新 `README.md`、`CLAUDE.md`、`CHANGELOG.md` 与版本号 `2.40.0`，通过全量 `pytest`、`ruff check .` 与本机安装验收。

---

### v2.34.0（2026-09-05）— stash 自解释诊断与精确处置建议（已完成）

- [x] 现场复核：`git status --short --branch` 的 `## main...origin/main` 且无文件行表示工作区干净、上下游 0/0；stash 独立存在，因此普通 status 不显示它。
- [x] 只对实际带 stash 的 repo 并发读取最新 stash 的本地时间、来源/说明和文件清单；文件摘要必须包含当时的 untracked 文件。
- [x] 只读比较最新 stash 的 tracked/index/untracked 内容快照与当前 `HEAD`；完全相同时标成“重复备份候选”，不确定或任一内容不同则禁止建议删除。
- [x] 指引解释 status 与 stash 的关系，并按“未知 / 仍有独有内容 / 内容已在 HEAD”给出不同命令；始终不自动 apply/pop/drop。
- [x] 增加真实 Git stash、并发变化 fail-closed 与输出回归，更新版本/README/CHANGELOG/CLAUDE；status 聚焦 50 passed、编排聚焦合计 77 passed，全量 Codesync 633 passed / 13 skipped，PortableCodex 60 passed，Ruff/compileall/wheel/pip check/diff check 均通过；实现提交 `9d43a34` 已推送且 GitHub Actions 9/9 通过，184-repo 实机只读 smoke 精确识别 2 份 HEAD 重复候选和 1 份仍有独有内容的 stash。

### v2.33.1（2026-09-05）— clone 冲突与 publish 跨阶段去重（已完成）

- [x] 现场诊断：某私有项目 `<项目A>` 父目录无 `.git`，唯一子目录 `<子仓库>` 才是指向期望 GitHub repo 的真仓库；auto-clone 正确拒绝覆盖，publish 却又把同一父目录当成孤儿。
- [x] 在不删除数据的前提下，把子仓库提升到 `V:\SyncRepos\<项目A>`，保留空的 `.layout-backup`，并以 `--ff-only` 拉取 Mac 已推送的 25 个提交。
- [x] `github_auto.run` 收集本轮已阻断的 clone 目标，`publish_orphans` 显式排除这些路径，不再对同一目录二次倒计时/发布。
- [x] 严格识别“父目录唯一子项是 Git 仓库，且 origin 与期望 owner/name 完全一致”的多嵌套布局，给出可回退整理指引；不自动移动泛化用户目录。
- [x] 增加跨阶段排除、嵌套识别和只读状态回归，更新版本/README/CHANGELOG/CLAUDE；聚焦 96 passed，全量 Codesync 629 passed / 13 skipped，PortableCodex 60 passed，Ruff/compileall/wheel/pip check/diff check 均通过；实现提交 `04a1700` 已推送，GitHub Actions 9/9 通过，实机只读扫描确认 `<项目A>` 被正常识别为顶层 repo。

### v2.33.0（2026-09-05）— 按状态自动收敛与人工边界（已完成）

- [x] 实跑审计：完整 `codesync sync` 已验证普通 dirty repo 会被 auto-commit 后 pull/push 自动收敛；残留 modified 分别来自第三方 pull-only 和 `[commit].skip`，4 个 stash 属用户备份。
- [x] 实跑定位三个真正流程缺口：HTTPS Git Credential Manager 仍可弹窗/卡死；Windows timeout 只杀直接 `git pull` 而后代继续持有 pipe；合法空 GitHub repo clone 成功后被误判为 `incomplete-clone`。
- [x] 所有 Codesync Git 子进程强制非交互凭据模式；认证缺失快速失败并显示原错误，不再等待 GCM UI。
- [x] 重做 Git 网络传输的 `proc.run` 超时收尾：Windows 按精确 PID 终止完整子进程树，POSIX 终止独立 process group；保留普通命令契约和 rc 124。
- [x] 完整 `sync` 中对 pull 失败 repo 跳过后续 submodule update 和 push，避免重复卡死、未拉取最新远端却继续推送；将大量“无待推送提交”改为汇总输出。
- [x] 为成功 clone 的合法空远端写入受控 Git 元数据标记，扫描时只认可严格格式标记；真正中断 clone 仍按现有 TOCTOU + 可恢复垃圾箱协议 fail closed。
- [x] 强化无 upstream 的首次 push：仅在当前分支没有既有 remote 配置、且 `origin` 明确存在时使用 `push --set-upstream origin <branch>`；不覆盖已有 remote/upstream 意图。
- [x] 只在完整 sync/pull/push 的最终状态中注入本轮阶段结果，逐 repo 解释自动处理后为何仍残留；`sync --status` 继续是纯只读现状和手工指引，不执行或承诺针对性修复。
- [x] 保持安全边界：stash 不自动 apply/pop/drop；third-party pull-only 不自动 commit/push；diverged 只尝试现有可回滚 rebase；不 force-push；`--status` 零写入、零额外网络。
- [x] 增加 Windows 子树超时集成测试及凭据/空远端/失败短路/首推/状态上下文回归，更新版本/README/CHANGELOG/CLAUDE；聚焦 239 passed，全量 codesync 626 passed / 13 skipped，portablecodex 60 passed，Ruff/compileall/wheel/pip check/diff check 均通过。
- [x] 实现提交 `d7740ed` 已推送 `origin/main`，Windows/macOS/Ubuntu × Python 3.11–3.13 共 9 个 CI job 全绿；本机已从该精确提交安装 Codesync 2.33.0，5 个关键模块 Git blob 全部同源，183-repo 只读 smoke 通过。

### v2.32.1（2026-09-05）— 非 clean 状态中文处理指引（已完成）

- [x] 明确入口边界：指引属于统一的 `status.print_status` 收尾输出，不限于 `sync --status`；完整 `sync`、`pull`、`push` 的最终状态同样覆盖。
- [x] 按真实状态维度归类受影响仓库，而不是只看 primary label；覆盖 modified、untracked、mixed、stash、ahead、behind、diverged、no-upstream 附加状态与探测 error。
- [x] 在状态表末尾输出中文含义、安全检查命令和可选处理路径；只给建议，不自动 add/commit/stash/pull/push/drop/restore。
- [x] 保持 `--problems` 过滤、clean 判定、状态扫描次数和只读保证不变；全部 clean 时不输出多余指引。
- [x] 增加 3 个指引回归测试并更新版本、README、CHANGELOG、CLAUDE；聚焦 70 passed、全量 codesync 616 passed / 13 skipped、portablecodex 60 passed，Ruff、compileall、两个 wheel、pip check 和 diff check 均通过。
- [x] 实现提交 `8c0aee5` 已推送 `origin/main`，Windows/macOS/Ubuntu × Python 3.11–3.13 共 9 个 CI job 全绿；真实 182-repo 只读 smoke 已验证完整路径、状态归类与中文指引，最终提交继续按同一安装来源锁定本机 codesync。

## 目标体验

```bash
# 装：
curl -fsSL https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.sh | bash   # Mac/Linux/WSL
irm https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.ps1 | iex          # Windows

# 用：
codesync sync                # 拉取所有 repo
codesync sync --push         # 拉取 + 推送
codesync sync --status       # 只看状态
codesync migrate-config      # 一次性迁移 V1 config.local.ps1 → TOML
codesync --update            # 自更新（=claude --update 体验）
codesync -U                  # short form
```

首次跑 `codesync sync` 若 `auto_clone` 已配置且 gh 未登录，会自动调 `gh auth login`，浏览器 Device Flow，等价 `claude auth login` 体验。

## 任务进度

### codesync / portablecodex 职责拆分（2026-09-05，已完成）

#### 1. 架构与兼容边界

- [x] 保留一个 `dev-tools` Git 仓库；新增 `tools/portablecodex` 独立 Python distribution、模块、命令、版本和测试，不新建远端仓库。
- [x] 明确职责：`codesync` 只处理 Git 仓库代码一致性；`portablecodex` 独占 Codex context/portable/onboarding；`codex` 固定为 C: LOCAL，`codexv` 固定为 V: PORTABLE。
- [x] 新工具不得在运行时 import `codesync`；复制后独立拥有 output/proc/path/config 边界，CI 和 wheel 分别安装验证。
- [x] 原位读取现有 schema-v1 `V:\CodexPortable\manifests\portable.json`、Volume GUID、备份和数据目录；不得要求重新迁移，不直接合并 C:/V: SQLite，不复制 `auth.json`。
- [x] 新工具可安全接管现有 codesync 管理的 `codexv.cmd`，并用修正后的 launcher 刷新它；同名非受管命令仍 fail closed。

#### 2. 新工具与交互式 onboarding

- [x] 提供 `portablecodex --version`、`status/verify/prepare/migrate/alias/attach/detach/rollback`，保留现有事务、dry-run、阻塞 PID、下载进度和恢复语义。
- [x] 提供 `portablecodex context status|doctor`，把只读 conversation/index/lock 诊断从 codesync 移出；新配置位于 `~/.config/portablecodex`，可只读识别旧 codesync context 配置。
- [x] 提供 `portablecodex onboard` 交互向导：自动探测本机 C: home、session/memory、V: 注册状态和 Volume GUID；已有 complete workspace 默认“连接此 PC”，空目标才允许“首次初始化”；本机历史导入必须单独审查，禁止隐式覆盖。
- [x] 非交互环境提供显式 `--mode connect|initialize` 与 `--execute`；没有明确模式或确认时只报告计划，不写磁盘。
- [x] 每台 PC 的 `codexv` shim 只启动独立 PowerShell 子进程，透传 CWD/参数/退出码，不持久化 V: PATH 或 `CODEX_*`；凭据继续保存在各机 Windows keyring。

#### 3. codesync 收口与迁移

- [x] 从 codesync CLI、描述和主文档移除 `portable/context`；删除对应实现和测试，但在 changelog/迁移文档中给出新命令映射。
- [x] 保留解析旧 `[context]` 配置所需的最小兼容，避免 codesync 后续保存配置时静默丢失；portablecodex onboarding 可迁移或读取该配置。
- [x] 更新根 README/CHANGELOG/CLAUDE、portable 设计和新工具 README/CHANGELOG；分别维护 codesync 2.32.0 与 portablecodex 0.1.0 版本。

#### 4. 验收与交付

- [x] portablecodex 聚焦测试覆盖 manifest 兼容、connect/initialize 分流、TTY 确认、非交互 fail closed、legacy shim 接管、launcher 参数和冲突保护。
- [x] 完成 portablecodex 60 passed、codesync 613 passed / 13 skipped、Ruff、compileall、两个 wheel、pip check、PowerShell setup 语法和 `git diff --check`；GitHub 首轮暴露 Windows runner 临时目录更长导致测试前置断言失效，修正后 Windows/macOS/Ubuntu × Python 3.11–3.13 共 9 个 CI job 全绿。
- [x] 实现提交 `3bb0852` 已推送 `origin/main`；从精确 pushed commit 分别重装本机 codesync 2.32.0/portablecodex 0.1.0，安装源码 Git blob 与仓库逐字一致。
- [x] 当前真实 V: 的 status/verify 为 0 error / 1 active-writer warning；显式 connect 只刷新 launcher/shim 和本机配置，registration mtime 仍为 2026-09-04 15:10:28 UTC，证明没有重迁数据。
- [x] `codexv --version` 已输出 `PORTABLE (V:\CodexPortable)` / `codex-cli 0.153.2`；普通 `codex` 仍为 `C:\Users\<用户>\AppData\Local\Programs\OpenAI\Codex\bin\codex.exe`。
- [x] 第二/第三台 PC 使用 `V:\SyncRepos\dev-tools\tools\portablecodex\Setup-PortableCodex.ps1` 进入向导；已有 complete dual 自动推荐 connect，随后验证 `codexv --version`，仅未登录机器运行 `codexv login`。

### v2.31.1（2026-09-05）— 每机 `codexv` portable 快捷入口（已由 portablecodex 0.1.0 接管）

- [x] 明确边界：不把 `V:\CodexPortable\bin` 放回 PATH，避免 portable `codex.exe` 遮蔽本机 `codex`；`codexv` 是当前 Windows PC 的本地 shim。
- [x] 新增可重复执行且默认 dry-run 的 `codesync portable alias --execute`，在当前 `codesync` 所在 PATH 目录原子安装 `codexv.cmd`；支持显式移除并拒绝覆盖非 codesync 管理内容。
- [x] shim 检查 V: launcher 是否存在，通过独立 Windows PowerShell 子进程调用并透传参数、工作目录和退出码；最终设备身份仍由 `Start-Codex.ps1` fail closed 校验。
- [x] 增加安装、幂等、冲突拒绝、移除、参数透传和 CLI 路由测试；聚焦 31 passed，全量 661 passed / 13 skipped，ruff、compileall、wheel、pip check 和 diff check 均通过。
- [x] 版本、README、CHANGELOG、CLAUDE 和设计已迁入独立子项目；真实 `codexv --version` smoke 由 portablecodex 完成。
- [x] 第二、第三台 PC 不再经 codesync；改用 PortableCodex setup/onboard/connect 流程。

### v2.30.1（2026-09-05）— Windows portable staging 长路径修复（已完成）

- [x] 复现并定位：`V:\CodexPortable\.dual-staging-<uuid>\home\...` 的 259 字符文件复制成功，紧邻的 260 字符文件触发 `[WinError 3]`；本机 `LongPathsEnabled=0`。
- [x] staging 目录创建和文件复制使用 Windows extended-length path，不修改系统注册表，不削弱路径/设备身份校验。
- [x] 增加超过 260 字符目标路径的 Windows 回归测试，并验证失败后的 `dual-stage-pending` 仍按既有协议归档后重建。
- [x] 更新版本、CHANGELOG、README、CLAUDE 和 portable 设计文档。
- [x] 完成聚焦测试（25 passed）、全量测试（655 passed / 13 skipped）、Ruff、compileall、wheel、`pip check` 和 `git diff --check`。
- [x] 提交并推送 `origin/main`，从相同提交重装本机 `codesync 2.30.1`；只读 smoke 确认安装含长路径 helper，真实迁移仍由用户退出全部 writer 后重试。

### v2.30.0（2026-09-04）— Portable-primary + local fallback dual workspace（进行中）

- [x] 明确数据边界：Git 继续保证代码一致性；V: 是三台 PC 共用的主要 Codex memory/对话；C: 在未插盘时独立可用，C: 临时会话不自动回灌 V:。
- [x] 现场确认旧迁移停在 `data-ready`，C: live home 尚未改名；portable CLI 0.153.0 已安装，但官方 installer 已把 `V:\CodexPortable\bin` 写到用户 PATH 首位。
- [x] `migrate --mode dual` 对 `prepared/data-ready` 建立当前 C: 的全新静止快照，将旧 V: home/sqlite 整体移入带时间戳 backup 后再原子换入；任何中断都必须可判定、可续跑。
- [x] dual 完成时保留 C: home，不设置用户级 `CODEX_HOME/CODEX_SQLITE_HOME/CODEX_INSTALL_DIR`，并从用户 PATH 删除 portable bin；portable launcher 仅对子进程设置环境并显著显示 `PORTABLE` 模式。
- [x] 官方 installer 强制 `CODEX_NON_INTERACTIVE=1`，不得再等待 `Start Codex now?`；下载进度、官方 SHA-256 校验和 fallback 保持不变。
- [x] `status/verify/attach/detach/rollback` 按 dual/exclusive mode 分流；dual 把 C: 与 V: 同时存在视为正常，禁止误报旧 home、禁止全局 attach。
- [x] 更新设计文档、README、CLAUDE、CHANGELOG 与版本；聚焦测试、全量 pytest（653 passed / 13 skipped）、Ruff、compileall、`git diff --check`、远端 push、本机同提交安装及真实只读 smoke 全部通过。
- [x] 现场 dual migration 已完成；2026-09-05 由 `portablecodex verify` 再次确认 `mode=dual`、`phase=complete`、0 error，并分别验收 LOCAL `codex` 与 PORTABLE `codexv`。

### v2.29.0（2026-09-03）— Codex Portable on V:（工具与 prepare 已完成，实际切换待停机）

- [x] 重新划分场景：同一块移动 NVMe 在三台 Windows PC 间移动时，以 `V:\CodexPortable` 为唯一 live state；`codesync sync/context` 继续服务 PC↔Mac 的 Git/conversation 传输。
- [x] 用 OpenAI Docs 核对稳定公开接口：`CODEX_HOME`、`CODEX_SQLITE_HOME`、`CODEX_INSTALL_DIR`、`sqlite_home` 优先级和 keyring 凭据模式。
- [x] 只读盘点本机：V: Volume GUID、当前 CLI 0.153.0、C: live home、Dropbox sessions junction、SQLite/WAL 家族和环境变量。
- [x] 新增独立 `codesync portable status/prepare/migrate/verify/attach/detach/rollback`，不修改 `sync` 或已冻结的 `context` 行为。
- [x] `prepare` 创建 portable 目录、设备身份 manifest 和 fail-closed `Start-Codex.ps1`；不得把“盘符仍为 V:”当作设备身份。
- [x] `migrate` 仅在所有 Codex/ChatGPT/app-server writer 退出后运行：生成 staging、按 UUID/hash 合并静止 rollout、整体迁移一套 SQLite 权威源、安装 standalone CLI、保留 C: 回滚目录，然后登记用户环境变量。中断意图在改名/切换前持久化并支持续跑。
- [x] `verify` 检查 volume、路径、CLI、配置、SQLite、rollout hash/UUID、旧 C: home 不再增长和 Dropbox 禁止内容；Windows App 是否跟随环境变量必须实机验证，不能从 CLI/app-server 文档外推。
- [x] `attach/detach` 按 Windows MachineGuid 分别保存三台 PC 的用户环境回滚点；整体 rollback 只允许源机器执行，且要求其他机器先 detach。
- [x] 完整测试、真实 inventory/prepare/dry-run、提交前打包验证；V: 已登记 109/109 rollout/index、Volume GUID 和 2.8 GiB 空间预算。
- [x] v2.29.0 已提交推送、CI 通过，并从同一远端提交重装本机 `codesync`。
- [x] 原待办的停机切换已完成；此后由 `portablecodex` 原位接管现有 complete dual workspace，不再运行已移除的 `codesync portable migrate`。
- [x] memory 保持 V: 当前权威副本；没有合并其他机器的 `memories_*.sqlite`，也没有调用 LLM 生成或改写 memory。

### v2.28.0（2026-09-03）— Codex context D1 只读诊断（已完成）

- [x] 新能力命名为独立顶层命令 `codesync context`；不改 `codesync sync` 的参数、默认行为或 `[sync]` 配置。
- [x] 将问题拆成 conversation JSONL 传输、每机 Codex 索引重建、LLM memory 语义合并三层。
- [x] 明确 SQLite/WAL/SHM、锁、认证、配置和沙箱秘密绝不经 Dropbox 同步。
- [x] 明确原始 conversation 冲突 fail closed；LLM 只生成可追溯 draft，不改写原始 JSONL。
- [x] 详细设计、分阶段实现与验收标准已迁至 `tools/portablecodex/docs/CODEX_CONTEXT_SYNC_DESIGN.md`。
- [x] 实现 D1：只读 `context status/doctor`，支持人类可读和 `--json` 输出。
- [x] 原 D1 后续的 session 级归集方案已被“V: 单一 live state”取代；维护操作继续对全部 writer fail closed，日常读写不再做跨副本归集。
- [x] 原 D2-D4 adapter 方案已被 PortableCodex 的可逆 connect/initialize、manifest 版本锁定和每机 `codexv` launcher 取代。
- [x] 原 D5-D6 的 LLM memory draft 不再实施；改为不合并、不生成 memory，并以 manifest、verify、真实 V: smoke 和跨平台 CI 作为 evidence。
- [x] 真实数据验收：108 个 rollout 逐行解析、108/108 本机索引覆盖、SQLite `quick_check`、junction 目标均通过；活跃 writer 仅作 session 级警告。

### v2.26.2（2026-09-03）— 诊断准确性与静态质量门禁（已完成）

- [x] non-fast-forward push 待办使用 push 专属状态说明，不得声称发生过自动 rebase 或回滚。
- [x] loose refs 扫描改为三态；权限/IO 错误必须让残骸识别 fail closed，禁止自动移动不可读 repo。
- [x] 清零全仓 Ruff 告警并把 `ruff check .` 纳入 GitHub Actions 9 组矩阵；GitHub Actions `33714657018` 全部通过。
- [x] 更新版本、CHANGELOG、README、CLAUDE；聚焦测试 331 passed，全量测试 601 passed / 13 skipped，wheel、Ruff、compileall、pip check、`git diff --check` 均通过。
- [x] 提交并推送 `origin/main`，最终 CI 全绿，并让本机 `codesync` 与远端最终提交一致。

### v2.26.1（2026-09-03）— 安全事务与跨平台 CI 修复（已完成）

- [x] `delete --local-only` 改为崩溃安全的“先持久化意图、再移动、最后落账”事务；任何状态失败不得误报成功或在下轮归档远端。
- [x] 收紧 GitHub 404 分类；DNS、TLS、403、超时和命令异常必须归为 `unavailable` 并 fail closed。
- [x] 修复 9 组 GitHub Actions 矩阵中的 macOS ControlPath 和 Windows 时间边界夹具；GitHub Actions `33713299618` 全部通过。
- [x] 恢复本地垃圾时先 rename 再删 manifest，并收紧源/目标路径边界。
- [x] held repo 确诊传递剩余 timeout，让整批 60 秒预算成为真正硬上限。
- [x] 更新 CHANGELOG / README / CLAUDE；聚焦测试 131 passed / 13 skipped，全量测试 598 passed / 13 skipped，Ruff、compileall、pip check、`git diff --check` 已通过。
- [x] 提交并推送 `origin/main`，更新本机 `codesync` 到同一最终提交并完成只读冒烟测试。

- [x] 1. 骨架：pyproject.toml + src/codesync/
- [x] 2. CLI 路由（argparse）+ 子命令
- [x] 3. 配置 loader（TOML） + V1 PS1 一次性迁移
- [x] 4. 核心 sync 流程（gita 注册/pull/push + gh auth 探测）
- [x] 5. GitHub auto-clone 模块
- [x] 6. DB sync 模块（Docker MySQL via Dropbox）
- [x] 7. 自更新机制（--update / -U，Windows detached subprocess）
- [x] 8. install.sh + install.ps1 双 bootstrap
- [x] 9. README 重写 + sync.ps1 加 deprecation header
- [x] 10. 本地 smoke test + commit + push
- [x] 11. plan.md / CLAUDE.md / README.md
- [x] 12. unit tests（pytest，30 个全过）
- [x] 13. fix smoke-test 发现的 2 个 bug（gita ls 计数 + Python stdout buffering）
- [x] 14. Tag v2.0.0 + GitHub Release（v1.0.0 / v2.0.0 双 release 形成对照）

## 阶段性结论（2026-05-26）

V2 在 main 分支可用，pip install 入口跑通，本机 smoke 通过（133 个 repo 正确注册和列出）。
后续验证由用户在 Mac 上跑 install.sh 完成，问题反馈后再改 install.sh 边界。

## v2.17.0（2026-06-20）— Repository ID 跨机垃圾箱

删除事故的共同根因是把多个不可判定事件压缩成名字集合运算：GitHub 列表里缺一个名字可能是
archive、rename、transfer、权限变化或 API 不完整；本地扫描不到也可能是 root 掉盘、`.git`
损坏或 origin 读取失败。旧实现仍会据此 archive/rmtree，且 archive 失败会清掉 known，下一次
又把用户刚删的 repo clone 回来。

2.17.0 改为可恢复协议：GitHub repo 使用不可变 ID，重命名为 `zz-trash--v1--...` 后 archive；
本地整个目录 rename 到 `.codesync-trash`。另一台机器先按 ID 移走旧目录，之后才能 clone 新的
同名 repo。状态保存 ID/path/pending/trash，原子加锁写入；远端或扫描状态不明确一律 fail closed。
永久删除只存在于显式的 `trash purge`。配套要求所有写能力 sync 每次 fresh 版本检查，旧客户端、
离线和版本未知都不能执行协议操作。

## v2.4.1（2026-05-28）— 修 `--status` 不是真只读

用户问"哪个参数只展示状态、不 pull 不 push"。答案是 `codesync sync --status`，但核查代码发现
**bug**：`--status` 模式下 auto_clone 那步**没被跳过**，而且 `--status` 没设 no_push →
`do_push=True` → `github_auto.run(..., push=True)` **在 push 模式跑** —— 会去 gh 拉列表、
clone 缺失的 repo、甚至 archive 本地删掉的 repo。**根本不是只读。**

修法：auto_clone 那步加 `and not status_only` 条件。现在 `--status` 严格只读：
不 gh 调用、不 clone、不 archive、不 pull/push/publish/commit，只 scan + 打印状态。

- [x] 测试 +2 (156 total)：status_only 不调 auto_clone / 不 pull-push / 不 publish / 不 commit；
  回归锁定 auto_clone 在 status 模式调用次数 = 0

## v2.4.0（2026-05-28）— sync 自动 commit 脏 repo（默认开）

用户要"感觉不到就把每次本地更新上传"。但 codesync 一直只推 **commit**，不碰工作区改动 ——
已存在 repo 的零散改动得手动 commit 才会同步。用户提议给每个 repo 加 Claude Code Stop hook
(`auto-commit.sh`) 自动提交。

否决了 per-repo hook 方案，原因：
- 用户现有的 `auto-commit.sh` 写死 `git push origin main` —— 他大量 repo 是 master 分支，会失败
- `BASH_SOURCE/../..` 定位 repo 根的方式改全局就失效
- 111 份副本要维护、跨平台 hook 命令可移植性差、只抓 Claude 会话不抓手动编辑

改成 **codesync-native auto-commit**：

- `[commit]` 配置：`enabled`（默认 true）+ `skip`（默认 `["dev-tools"]`）
- `git_ops.auto_commit_dirty()`：并行查 dirty + 串行 `git add -A` + commit（clean 跳过不产生空 commit）
- message 固定 `chore: auto-commit <YYYY-MM-DD HH:MM:SS>`
- 流程位置：v2.22.0 起为 **commit → pull --rebase --autostash → push**。先把用户工作
  记录进 Git，再把未推送 commit 重放到远端最新之上；旧 pull-first + `--ff-only`
  无法收敛多机各自 auto-commit 已经产生的分叉。
- `--no-commit` flag opt-out；`[commit] enabled = false` 永久关
- **skip dev-tools 的理由**：它是 codesync 源码 repo，有 curated/tagged/released 的历史，
  auto-commit 会插入垃圾提交污染版本历史。通用原则：commit 历史有意义的 repo 都该 skip

优于 per-repo hook 的点：DRY（一处实现）、分支无关（push 当前分支）、跨平台（Python）、
抓全部改动（不只 Claude 会话）、行为随 codesync 版本同步、可全局开关。

- [x] 测试 +8 (154 total)：auto_commit_dirty commit dirty / skip clean / 尊重 skip 名单；
  CommitConfig 默认 / 显式关 / 显式空 skip / 缺 skip key 默认 dev-tools / round-trip

### 默认开的注意
[commit] section 缺失也默认 enabled=True（匹配用户"默认开"），所以升级到 2.4.0 后下次
`codesync sync` 会自动 commit 所有脏 repo（除 dev-tools）。用户已明确要这个行为。

## v2.3.3（2026-05-28）— 并发 push 失败自动重试 + 报错信息改进

实测 v2.3.2 在另一台 PC 全量 sync：publish ✓、pull 111/111 ✓，但 **push 107/111，4 个失败**：
```
✗ repo-a                               and the repository exists.
✗ repo-b                               and the repository exists.
✗ repo-c                               and the repository exists.
✗ repo-d                               and the repository exists.
```

诊断 `repo-a`：origin 是 `git@github.com:<owner>/repo-a.git`（自己的 repo），
HEAD == origin/master（同步），手动 `git push` → "Everything up-to-date"。**repo 完全正常**。

根因：**16 worker 并发 push，SSH 握手被 GitHub 间歇限流**，失败的连接 git 报
"Repository not found / access rights"（SSH 认证没完成，git 没法确认 repo 存在）。
4 个位置分散、都是 clean repo、手动单推秒过 —— 全是间歇连接问题，不是 repo 坏。
v2.3.0 默认 push 后才暴露（以前 pull-only 不跑 push）。

### 修法

- **失败 op 自动串行重试一次**（`parallel_op`）：第一遍并发跑完，失败的收集起来，
  `time.sleep(_RETRY_DELAY_SEC)` 后用 `max_workers=1` 串行重试。间歇限流重试就过；
  真无权限的（clone 的别人 repo、远端被删）重试仍失败 → 报真失败。
  抽出 `_execute_pass()` helper，retry pass 带 `retry ` 前缀打印进度。
- **`_short_err` 改进**：优先返回 `fatal:`/`error:` 行，不再截 "and the repository exists."
  这种没头没尾的尾巴。现在会显示 "fatal: Could not read from remote repository" 之类。

- [x] 测试 +5 (146 total)：retry 恢复间歇失败 / 真失败重试仍失败 / _short_err 优先 fatal 行 /
  跳过 From 行 / 无优先行时回退末行

### 设计取舍
- **不降并发**：retry 对症（间歇限流），降 worker 是钝刀且拖慢正常情况
- **串行重试**：retry 用 max_workers=1，避免重试时再撞限流
- **只重试一次**：够清掉间歇问题；真问题不该无限重试

## v2.3.2（2026-05-28）— 修 publish 对"git init 过但 0 commit"目录的处理

实测发现：用户的 2 个本地孤儿（`<项目B>`、`<项目C>`）
是 `git init` 过、有未跟踪文件、但 **0 commit** 的目录。

v2.3.1 的 `publish_one` 按 `has_git` 分流：has_git=True 直接 `gh repo create --source=. --push`，
**假设有 commit**。这俩 0 commit，真跑会建出空 remote + push 失败的半残状态。

修法：改成按 **`has_commits`** 而非 `has_git` 分流。

| 目录状态 | 处理 |
|---|---|
| 无 commit、无 `.git` | 写 gitignore(若缺) + `git init -b main` + add + commit + push |
| 无 commit、有 `.git`（init 过没 commit） | 写 gitignore(若缺) + **跳过 init** + add + commit + push |
| 有 commit、无 origin | 直接 push |

- `OrphanCandidate` 加 `has_commits` 字段；`_has_commits()`（`git rev-parse --verify HEAD`）
- `find_orphan_candidates` 对 has_git 候选检测 commits，据此设 reason
- publish 候选列表 marker 三态：`[init+push]` / `[commit+push]` / `[push only]`
- 测试 +3 (141 total)：find 检测 commits 有/无；publish_one 对 has-git-no-commits 走 commit
  但不 re-init；既有 committed repo 不写 gitignore/不 commit

## v2.3.1（2026-05-28）— publish 孤儿目录时写默认 .gitignore（敏感文件兜底）

用户在 v2.3.0 上线后提的：孤儿目录 publish 时，如果没 `.gitignore`，`git add .` 会把
`.env` 等敏感文件一起提交。希望 codesync 在 `git init` 前自动写一个含敏感扩展名的默认
`.gitignore` 兜底。（这是之前讨论 secret-guard 时的"方案 B"轻量版，用户当时选了搁置 fail-closed
方案 A，现在要这个温和版。）

修法（`publish.py`）：

- 加 `DEFAULT_GITIGNORE` 常量：`.env` / `.env.*`（negation 放行 `.env.example` 等模板）/
  `*.pem` / `*.key` / `*.pfx` / `*.p12` / `id_rsa` / `id_ed25519` / `credentials.*` /
  `secrets.*` / `service-account*.json` / `.npmrc` / `.pypirc` / `.netrc` + 少量 OS/build junk
- `publish_one` 的 no-git 分支：`git init` 前，若目录**没有** `.gitignore` 就写默认那份；
  **已有则绝不覆盖**（尊重用户自己的）
- has-git 分支不写（已有 repo，文件可能早就 tracked 了，写了也没用）

- [x] 测试 +4 (138 total)：DEFAULT_GITIGNORE 覆盖关键 pattern + negation；no-git 无 gitignore →
  写入；已有 gitignore → 不覆盖；has-git → 不写

### 边界说明
- 这是**减少**误提交，不是**消灭**。如果敏感文件名不在默认列表里（比如自定义的 `my-prod-token.txt`），
  仍会被提交。彻底防护要 fail-closed 扫描（方案 A），用户已知并接受这个权衡
- 如果目录里**只有**敏感文件（全被 ignore 了），`git add .` 只剩 `.gitignore` 可提交 →
  会建一个近乎空的 repo。罕见边界，无害

## v2.3.0（2026-05-28）— "一个命令、感觉不到"：sync 自动 publish + 默认 push

用户诉求（原话）："如无必要勿增实体...希望能一个命令，检查本地所有目录是否建立了 git，
然后新的 mkdir 的目录默认建立 private repo 然后上传，让我'感觉不到'就能把每次本地更新上传、
把本地落后代码更新。"

拒绝了 v2.2 时期讨论的「方向 1 手动 gh repo create」和「方向 2 独立 publish 命令」，
要求全部塞进 `codesync sync` 一条命令。

### `codesync sync` 默认行为（按顺序）

1. auto_clone（GitHub → 本地，已有）
2. **publish orphans（本地 → GitHub，新）**
3. 并发 pull（已有）
4. DB restore（已有）
5. **并发 push（新默认，之前要 --push opt-in）**
6. DB dump（已有，跟随 push）
7. 状态总览（已有）

### publish orphans 逻辑（`src/codesync/publish.py`）

扫 `code_roots/*`：
- 非空目录、无 `.git/` → `git init -b main` + add + commit + `gh repo create --private --source=. --push`
- 有 `.git/` 但无 origin → 同上（跳过 init/commit）
- 有 origin → 跳过（已 tracked）
- 空目录 / 隐藏目录 / `node_modules`/`__pycache__`/`.venv` 等 artifact / 配置 skip 名单 → 跳过
- GitHub 上已存在同名 repo → 跳过 + warn（不覆盖）

安全：列出所有候选 + 5 秒倒计时（Ctrl+C 取消），`[publish] skip_confirmation = true` 可关。

### push 变默认

`--push` 保留但变 no-op（向后兼容）。新增 `--no-push`（跳过 push）和 `--no-publish`。
push 默认后，DB dump、auto_clone 的 archive-on-local-delete 也随之默认触发。

### 新 config 段

```toml
[publish]
skip              = []        # 永不 publish 的目录名
skip_confirmation = false      # true = 跳过 5 秒倒计时
```

wizard 生成的 TOML 含此段。CONFIG_TEMPLATE 注释里也有。

- [x] `publish.py`（find_orphan_candidates / _gh_repo_exists / publish_one / publish_orphans）
- [x] `PublishConfig` dataclass + load + _to_toml + template + wizard
- [x] `sync.run_sync` 重写：publish 阶段 + push 默认 + no_publish/no_push opt-out
- [x] cli.py：--no-push / --no-publish，--push 降级 no-op
- [x] 测试 +18 (134 total)：orphan 识别各分支、gh 存在性、publish_one init/skip/fail 流程、
  PublishConfig round-trip / absent

### 设计取舍

- **5 秒倒计时**而非完全静默：publish 是不可逆操作（GitHub 上真建 repo），保留取消窗口。
  想完全无感的人 `skip_confirmation = true`
- **默认 private**：符合用户偏好
- **空目录不 publish**：`mkdir` 占位但没文件不该建 repo
- **artifact 黑名单**：node_modules 这种不是项目，硬跳过
- **GitHub 已存在不覆盖**：撞名只 warn，避免误操作

## v2.2.9（2026-05-28）— fork 自动配 upstream remote（A + B）

V2.2.8 把 fork 也 auto_clone 下来了，但只配了 origin，**upstream 还要手动 `git remote add`**。
违背了"我用 AI/工具不学 git"的承诺。

为完成 "git fetch upstream + cherry-pick / AI port" 工作流的前置条件，本版本两个改动一起做：

**A. auto_clone clone 完 fork 后自动配 upstream**

`github_auto.run()` 的 clone 循环里，clone 成功后如果 `name in all_forks`（独立于
`include_forks` 的过滤），调用 `fork_setup.add_upstream_for_fork()` 拿 parent SSH URL
并 `git remote add upstream <url>`。失败仅 warn，不阻断 clone。

**B. `codesync fork-setup` 命令补漏老 fork**

`auto_clone` 看到目录已存在就跳过 clone，**老 fork（pre-v2.2.9 时期 clone 的、或者你
手动 clone 的）就吃不到 A 路径的好处**。所以加个一次性 backfill 命令：

```
codesync fork-setup
  扫所有 code_roots/*
  对每个本地 git repo:
    - 已有 upstream → skip
    - origin 不是你 owner → skip
    - origin 是你 owner 但不在 fork 列表 → skip (是自创 repo)
    - 是 fork 但没 upstream → 调 gh api 拿 parent URL → git remote add upstream
  打印汇总（新配 / 已有 / 非fork / 非owned / 失败）
```

幂等 + 显式 + 不破坏。跟 `migrate-config` 同类，一次性运维命令。

新模块 `src/codesync/fork_setup.py`：
- `_gh_get_parent_url(owner, name) → str|None`（gh api repos/X/Y --jq .parent.ssh_url）
- `_git_remotes(repo) → dict`（解析 `git remote -v` 输出）
- `_list_user_forks(owner) → set[str]`（gh repo list --fork --json name）
- `_ORIGIN_OWNER_NAME` regex 匹配 SSH/HTTPS origin URL 拆出 owner/name
- `add_upstream_for_fork(repo, owner, name) → (ok, msg)`（被 github_auto 和 fork-setup 复用）
- `run_fork_setup()` 主入口

`cli.py` 加 `fork-setup` 子命令。

- [x] 测试 +16 (116 total)：parent_url happy / failure / null / empty；git_remotes 解析；
  list_user_forks json / 失败 / bad json；add_upstream 成功 / parent 缺失 / git 失败；
  origin URL regex SSH / HTTPS / 带 .git / 带末尾斜杠 4 种

### 不在本版本做的事
- 不在 `codesync sync` 里自动 invoke fork-setup —— sync 不应该跑长 IO（gh api 每个 fork 一次调用）
- 不支持非 GitHub upstream（gh-only）—— 用户场景全是 GitHub fork
- 不去重连 origin 是 https 但用户想用 ssh 之类的格式转换 —— gh API 给的 parent.ssh_url 就是 ssh，不动

## v2.2.8（2026-05-28）— auto_clone 默认包含 fork（include_forks）

V2.2.7 用户实测后反馈：「我有几个 fork 别人的库，有的是想保存别人代码的快照，
有的是 fork 来改的，希望都能像自己创建的 repo 一样跨机器同步。」

原 `github_auto.py` 写死 `not r.get("isFork")` 把所有 fork 排除。改成可配。

### 修法

`AutoCloneConfig` 加字段：`include_forks: bool = True`。

| 值 | 行为 |
|---|---|
| `true`（默认） | fork 跟自己创建的 repo 同等对待：会被 clone、被 status 列出、本地删 + `--push` 时会被 archive 到 GitHub |
| `false` | 跳过所有 fork（pre-v2.2.8 行为；适合 fork 上游只是为了读代码、不想本地堆积的人） |

- `load()`：缺字段时默认 True（personal 用户的常见预期 + opt-out 简单）
- `_to_toml()`：始终输出 `include_forks = <bool>`（明确无歧义）
- `wizard._build_initial_toml()`：新生成的 TOML 显式写 `include_forks = true`
- `github_auto.run()`：按 `ac.include_forks` 分支 `fork_set` 和 `active` 集合构造
- 测试 +4 (100 total)：缺字段 / 显式 false / round-trip / wizard 生成

### 不在本版本做的事（明确 punt 到下一轮）

用户后续会请我做「**把 fork 转成 detach 的 private repo**」—— 不是改 codesync 代码，
而是对他 GitHub 账户的几个具体 fork 做一次性运维操作（clone → 新建 private → push →
删原 fork）。**那部分不进 codesync 主线**，留给下一轮交互式做。

## v2.2.7（2026-05-28）— wizard 自动接管「v2.2.5 留下的空模板」

V2.2.6 用户实测 Mac 后反馈：升级到 v2.2.6 后跑 `codesync sync`，wizard
没触发 —— 因为 v2.2.5 那次跑过一次 `codesync sync`，**已经在磁盘上留下了
一份未编辑的空模板** `config.toml`。v2.2.6 的 wizard 只看「文件不存在」，
看到文件就放过 → sync 拿到空配置跑了个寂寞 → 用户被推回「rm ~/.config/...」
的手动指令，跟「自动化和优雅」直接对立。

修法 (`config.py::is_template_unedited()`)：

- 检 `config.toml` 是否与 `CONFIG_TEMPLATE` **完全一致**（byte-for-byte）
- 一致 → 视为「v2.2.5-era 空模板，用户没动过」→ wizard 该跑
- 任何修改（哪怕加一行注释）→ 视为「用户碰过了」→ wizard 不动它

`cli.py` 的 sync 入口：

```python
needs_setup = (not cfg_file.exists()) or is_template_unedited()
if needs_setup:
    run_first_run_wizard()
    if is_template_unedited():
        # wizard 因故 bail 了（没 gh / 用户拒绝），告诉用户怎么办，不傻跑 sync
        return 1
```

wizard bail 后还是空模板的话，**不再无声 fallback 到 sync**（v2.2.6 的隐患），
而是给出明确指令：跑 `codesync init` 重试 wizard，或手动编辑后再 sync。

- [x] `is_template_unedited()` byte-for-byte 比对
- [x] sync 入口检测 + 失败时干净退出（非 0）
- [x] 测试 +4 (96 total)：fresh template / missing / user-edited / wizard-written

### 设计取舍

- 用 byte-for-byte 而非「结构性是否为空」：简单、误判风险最低。template 改的话
  老用户那台 is_template_unedited 会返回 False（视为"用户碰过"，不重跑 wizard），
  这种 false negative 是安全的（用户能手动 `codesync init`）。
- 不在 `load()` 里查 is_template_unedited：保持 `load()` 纯，wizard 触发逻辑集中在 cli.py。

## v2.2.6（2026-05-28）— 首次运行不再让用户自己编辑 TOML

V2.2.5 用户在 Mac 装完，跑 `codesync sync`，看到的是：

```
⚠ 配置文件不存在，已生成模板: /Users/<用户>/.config/codesync/config.toml
⚠ 请编辑后重新运行 `codesync sync`。
```

用户反馈：「难道不应该帮我配置好需要同步的内容么？或者让我登陆 GitHub，
然后帮我把 GitHub 名下所有的 repos pull 下来？」

完全合理 —— 装机一行 + 首跑还要手 vi `config.toml` 不算「优雅」。

### 修法：first-run wizard

新模块 `src/codesync/wizard.py`：

1. 检 gh CLI 是否装 —— 没装 → fall back 到原模板逻辑（让用户手编辑）
2. 没认证 → 调 `ensure_gh_authenticated()`（已有逻辑，浏览器 Device Flow）
3. `gh api user --jq .login` 拿 owner
4. 打印拟生成的配置（owner、code_roots=~/SyncRepos、auto_clone.target=~/SyncRepos、db_sync 留空）
5. 提示用户确认（默认 Y；EOF / 空输入 → Y；显式 n → bail）
6. 写 TOML，返回 True 让 `codesync sync` 继续执行 —— auto_clone 会拉齐所有 repo

`codesync sync` 在 config 不存在时**自动 invoke wizard**。新增 `codesync init` 子命令
显式触发同一个 wizard（适合用户想重置的场景，或者纯做配置不立刻 sync）。

- [x] `wizard.run_first_run_wizard()` + `_prompt_yes()` + `_build_initial_toml()`
- [x] `auth.gh_username()`（`gh api user --jq .login`）
- [x] `cli.py`：`init` 子命令 + `sync` 首跑自动 invoke
- [x] 测试 +8 (92 total)：gh 缺失 / 认证失败 / 用户名拿不到 / Y / 空输入 / EOF / 显式 N / 生成的 TOML 可解析
- [x] db_sync 故意留空 —— 大部分用户没 Docker MySQL，需要的人手动加

### 不做：

- 不在 wizard 里问 db_sync。这玩意儿涉及 docker container 名字、密码、Dropbox 路径，
  问起来啰嗦且大部分用户用不上。TOML 模板里有注释示例，自助加即可。
- 不让用户选 code_roots 路径。默认 `~/SyncRepos` 跨平台一致，想要别的位置就改 TOML。
- 不自动跑 `gh auth login`。直接复用 `ensure_gh_authenticated()`，如果未登 gh 会弹浏览器
  —— 这条路径在更早版本就跑通过。

## v2.2.5（2026-05-28）— 修 macOS bash 3.2 兼容（`set -u` + 变量后跟中文标点）

V2.2.4 真实 Mac 跑日志：

```
⚠ pipx 未装。在 externally-managed Python 上，pipx 是装 Python 应用的标准方式。
bash: line 128: installer_label?: unbound variable
```

错误出在脚本里这一行：

```bash
detail "检测到 $installer_label。"
```

`$installer_label` 是已赋值的（`installer_label="Homebrew"`），但 macOS 自带的 **bash 3.2.57**（Apple 2007 年的 fork，因 GPL v3 至今不升级）在 `set -u` 下解析 `$var<UTF-8>` 时
有 bug：它把 `。`（U+3002, UTF-8 `\xe3\x80\x82`）的首字节 `\xe3` 当成变量名延伸字符，
得到一个 `installer_label?`（`?` 是 bash 错误信息里的不可打印字符占位符）的伪变量名，
触发 unbound variable 错误。bash 5.x（Linux/WSL/Homebrew bash）和 zsh 都没这个 bug，
所以 CI 矩阵（Ubuntu）和我本机（Git Bash 5.2）都没暴露。

修法：变量后紧跟非 ASCII 字符时显式用 `${var}` 大括号定界。脚本里只有这一处中招，其他地方
变量后都跟空格（ASCII 安全分界符）。

- [x] line 128 改 `${installer_label}。`
- [x] 加内联注释（防止后人无知拆掉大括号）
- [x] bump 2.2.5

### 未来 install.sh 写法守则
变量后**紧跟非 ASCII 字符**时必须用 `${var}` 大括号定界。变量后跟空格、ASCII 标点不需要。
最稳的做法是养成所有 `$var` 都写 `${var}` 的习惯，但脚本里已存在的安全用法不动。

## v2.2.4（2026-05-28）— install.sh 自动装 pipx

V2.2.3 让脚本在 PEP 668 Python 上检测出问题、提示用户**手动**装 pipx。
真实用户反馈："普通用户不会知道要先 brew install pipx，一行命令的承诺就破了。"

修法：脚本检测到缺 pipx 时，按 OS 自动选包管理器跑安装命令：

| OS / 包管理器 | 命令 |
|---|---|
| macOS + brew | `brew install pipx` |
| Debian/Ubuntu | `sudo apt-get update && sudo apt-get install -y pipx` |
| Fedora/RHEL | `sudo dnf install -y pipx` |
| 老 RHEL/CentOS | `sudo yum install -y pipx` |
| Arch | `sudo pacman -S --noconfirm python-pipx` |

- [x] 5 秒倒计时给用户取消窗口（Ctrl+C 可中断）—— 和 auto_clone 的破坏性确认套路一致
- [x] 装失败时 fall back 到打印手动指令 + exit 1
- [x] macOS 没装 brew：不替用户装 brew（太深），直接提示 brew 一键装命令 + exit 1
- [x] 其他未识别的 Linux 发行版：提示 https://pipx.pypa.io/stable/installation/ + exit 1

注意：脚本是 `curl ... | bash` 形式跑的，bash 的 stdin 是管道但 stderr/stdout/terminal 是真的，
所以 sudo 弹密码会正常出现（sudo 从 `/dev/tty` 读，不依赖 stdin）。

## v2.2.3（2026-05-27）— macOS Homebrew Python（PEP 668）支持

V2.2.2 用户在 Mac 上跑 `install.sh` 报错：

```
error: externally-managed-environment
× This environment is externally managed
```

Homebrew 装的 Python 标记自己是 "externally managed"（[PEP 668](https://peps.python.org/pep-0668/)），
拒绝 `pip install --user`。PEP 668 推荐的替代是 [pipx](https://pipx.pypa.io)：
每个 Python 应用一个 venv，跟 system Python 隔离。

### 修法

- [x] **install.sh 加 PEP 668 检测**：用 `sysconfig.get_path('stdlib')` 找 stdlib 目录，
  检测 `EXTERNALLY-MANAGED` 文件是否存在。在就走 pipx 分支，不在保持原 pip --user 路径。
- [x] **install.sh pipx 分支**：要求 pipx 已装（不自动 brew install，太激进），
  跑 `pipx install --force git+...`（`--force` 让 install 等价于 install-or-upgrade，
  幂等）；`pipx ensurepath` 管 PATH（写入 ~/.zshrc / ~/.bashrc，自家逻辑，不跟我们的
  marker 段冲突）。
- [x] **updater.py 适配 venv**：pipx 装的 codesync `sys.executable` 是 venv 里的 python，
  `pip install --user` 在 venv 里会被拒（"User site-packages are not visible in this
  virtualenv"）。新增 `_in_venv()`（`sys.prefix != sys.base_prefix`），venv 里跑 pip
  不传 `--user`，venv 外保持原行为。同时支持 stdlib venv 和 pipx。
- [x] 测试 +3 (84 total)：`_pip_args` 在 venv 内/外的分支、base_prefix 缺失的回退。

### 设计取舍

- 不自动装 pipx：每个 OS 命令不同（`brew install pipx` / `apt install pipx` / 别的），
  错误率高 + 需要 sudo。脚本只检测 + 提示用户怎么装。
- 不让用户用 `--break-system-packages`：那是 PEP 668 故意留给"我知道我在干什么"的逃生口，
  长期会污染 system Python。pipx 是干净路径。

## v2.2.2（2026-05-27）— 修复 --update 在 Windows 上的静默失败

V2.2.1 用户在另一台机器跑 `codesync --update` 两次都报"升级已在后台开始"，但
`codesync --version` 始终是旧版。手动同步跑 pip 没问题 → 锁定 root cause 是
`updater.py` 的 detached subprocess 调用：

- `subprocess.Popen(cmd, close_fds=True, creationflags=DETACHED_PROCESS|...)` 没指定
  stdin/stdout/stderr → 继承 parent 的 console handle，但 `DETACHED_PROCESS` 把子进程
  从 console 解绑，继承来的 handle 变成悬空
- pip 一启动就写日志/进度 → 写到坏 handle 触发异常 → pip 静默崩溃，没卸也没装
- 用户两次 `--update` 还会并发两个 detached pip，互相抢锁更乱

### 修法
- [x] **`updater._run_detached_windows()`**：显式把 stdout/stderr 重定向到
  `~/.config/codesync/update.log`（append 模式，多次跑能串起来），stdin = DEVNULL
- [x] **日志加 header**：每次 `--update` 写一行 `=== codesync --update ... ===`，
  含时间戳、cmd，便于事后排查
- [x] **CLI 加 `--foreground` flag**：用户可以 `codesync --update --foreground` 同步跑，
  实时看 pip 输出（Windows 上的 escape hatch；Unix 上本来就是同步）
- [x] **告知日志位置**：detach 前的"升级已在后台开始"提示后面，多打一行日志路径
- [x] 测试 +6 (81 total)：foreground/background 分支、Popen 关键 kwargs、log 文件创建

## v2.2.1（2026-05-27）— 装机 + 迁移工具链的真实场景修复

- [x] **install.ps1** Python 探测重写：
  - 加 `py` launcher 优先尝试（`py -3.13` / `-3.12` / `-3.11` / `-3`），是 Windows 上最可靠的 Python 入口
  - 用 `--version` 输出做版本判定，绕开 PowerShell 5.1 native-command 双引号 bug
    （原来的 `-c 'import sys; print(f"{...}")'` 在 PS 5.1 下会被错误转义导致 python 报语法错误）
  - 直接扫 `%LocalAppData%\Programs\Python\Python3*\python.exe`，兜底"winget 刚装完 PATH 没传播"
  - 用 `sysconfig.get_path('scripts', scheme='nt_user')` 取真实 user-scripts 路径
    （原来用 `site --user-base` 拼 `\Scripts` 缺失 `\Python313\` 层，导致 PATH 加了不存在的目录）
  - 移除 script-wide `$ErrorActionPreference='Stop'`：pip 写到 stderr 的 warning（如
    "Ignoring invalid distribution"）会被包成 NativeCommandError 把脚本拽停
- [x] **migrate-config 过滤 dev-tools/codesync 自身**：
  - V1 用户常把 `~/dev-tools` 也写进 `$CodeRoots`（V1 是从源码目录跑的）
  - V2 是 pip 安装的，`codesync --update` 自己升级，源码目录不需要进 code_roots
  - `filter_codesync_self_dirs()` 检测 `sync.ps1`（V1 marker）或 `src/codesync/__init__.py`（V2 marker），
    迁移时自动剔除并打印 notice；保守策略 — 不存在的路径不动，叫 dev-tools 但没 marker 的也不动
- [x] **repo 改 public**：原 private repo 让 `raw.githubusercontent.com` 拒绝匿名 GET → install 一行命令 404
  改 public 后 install URL 真正可用，pip git+ 也不再需要 token
- [x] 测试新增 6 个 (75 total)：`filter_codesync_self_dirs` 的 keep/drop 各种组合

## v2.2.0（2026-05-27）— 自实现 status + 删 gita 依赖

- [x] 18. 自实现 status 显示（替代 `gita ll`）
  - `status.py`：每个 repo 跑 `git rev-parse / status --porcelain / rev-list / stash list` 探测
  - CJK 宽度对齐用 `unicodedata.east_asian_width`，中文名 repo 不再让后续列错位
  - 文字标签 (`clean` / `modified` / `untracked` / `mixed` / `stash` / `ahead N` / `behind N` /
    `diverged` / `no upstream` / `error`) 替代 gita 的 cryptic 字符
  - 顶部加汇总 + 一行 legend，clean 行视觉 dim，problems 行高亮
  - 新 flag `--problems`：隐藏所有 clean，只看需要关注的
- [x] 同时删 gita 依赖：pull/push 早已自实现，status 替换后 gita 不再被任何代码调用，
  pyproject `dependencies` 变成空数组；删 `shell.py`（ensure_gita 等死代码）和 github_auto 里
  最后一处 `gita rm`

测试 69（+28 v.s. v2.1.0）：覆盖 visual_width、pad_visual、truncate_visual（CJK），
RepoStatus.label 各种状态组合，compute_status 用 tmp_path 真实 git init 验证 dirty/untracked/mixed。

## v2.1.0（2026-05-27）— CI + 单源版本号 + 自实现 parallel

- [x] 15. GitHub Actions matrix CI（ubuntu/macos/windows × Python 3.11/3.12/3.13）
- [x] 16. 版本号单源化：`__version__` 用 `importlib.metadata.version("codesync")` 读 pyproject.toml
- [x] 17. 自实现 parallel pull/push（`git_ops.py`）：ThreadPoolExecutor + 每完成一个 repo 打印 `[X/Y] ✓/✗ name`，
       不再依赖 gita pull 输出的解析；新加 `--workers N` flag（默认 ~2×CPU，capped 16）；
       任一 repo pull/push 失败导致整体退出码 2（CI/pipeline 可识别）

测试覆盖：41 个 pytest（test_git_ops.py 用 tmp_path + git init 真实构造小型 repo 树测 find_repos，
parallel_op 用 mock 测；symlink 测试在 Windows 自动 skip）。

## 关键技术决策（决策日志）

### 路径选择：Python 重写 vs PowerShell 跨平台改造
**选 Python**（路径 A）。理由：
- gita 本来就是 Python 包，依赖谱系一致
- `pip install --user git+https://...` 是天然的跨平台分发
- `--update` 实现简洁（`pip install --upgrade`），等价 claude code 体验
- TOML 配置比 PS1 脚本配置更安全（无代码注入）

### 分发：PyPI vs GitHub-direct
**GitHub-direct**。`pip install --user git+https://github.com/tinyvane/dev-tools.git@main`。
- 个人工具不需要 PyPI 的发版纪律
- 不引入第三方信任 hop
- `--update` 内部跑同一条命令，永远从 main 拉最新

### 命令名
**`codesync`**。`sync` 撞 Unix `sync(8)`，`dt` 含义不清，`codesync` 长但语义清楚。

### 配置位置
**`~/.config/codesync/config.toml`**（所有平台一致，包括 Windows）。
- `Path.home()` 在 Windows 是 `$env:USERPROFILE`
- 同目录还放 state 文件：`known-repos.json`、`db-sync-state.json`、`db-sync-backups/`

### TOML 字符串引号
**写入用 literal string（单引号）**，因为 Windows 路径含 `\U` 会被 TOML basic string 当成 Unicode escape 报错。
工具函数 `_toml_str()` 在 `config.py`：含 `'` 才退回 basic string（带反斜杠转义）。

### GitHub 认证
**复用 `gh auth login`**，不自己注册 OAuth App。
- gh 内部就是 Device Flow，UX 等价
- 顺带搞定 SSH key 上传 / git credential helper
- gh 已经是 auto-clone 的依赖，不引入新依赖

### `--update` 在 Windows 的处理
**Detached subprocess + 立即 exit**。
- Windows 上 pip 不能边跑边覆盖自己（.exe 被当前进程持有）
- spawn 一个 `subprocess.Popen` 后立即 `sys.exit(0)`
- 用户看到「升级在后台开始」的提示，下次重跑就是新版
- Claude Code 在 Windows 上也是这套（这是公开惯例）

### 版本管理：V1 / V2 共存
**Git tag + GitHub Release**。
- V1 终态 tag `v1.0.0` 已推到 GitHub Releases
- V2 占据 main 分支
- sync.ps1 留在 main 加 deprecation header，V2 稳定后 PR 删除（tag 永久保留）

## 不做（明确放弃的设计）

- ❌ **不上 PyPI**：trust hop 和发版纪律的成本不抵收益
- ❌ **不写 sync 的 wrapper alias 到 .zshrc/$PROFILE**：`codesync sync` 已经短到没必要再短
- ❌ **不打包成单文件二进制**（PyInstaller/Nuitka）：用户已经在装 Python 跑 gita，没必要再装一份
- ❌ **不支持 Linux 自动装 gh / python**：每个发行版命令不同，错误率高，install 脚本只提示

## 文件总览（V2 实现）

```
dev-tools/
  pyproject.toml                    # 包元数据
  install.sh / install.ps1          # bootstrap
  plan.md                           # 本文件
  CLAUDE.md                         # 给 Claude 看的项目笔记
  README.md                         # V2 用户面文档
  sync.ps1                          # V1，加了 deprecation header（暂留）
  config.local.ps1                  # V1 配置（暂留供 migrate-config 读取）
  src/codesync/
    __init__.py                     # __version__, __repo_url__
    __main__.py                     # python -m codesync 入口
    cli.py                          # argparse 路由
    config.py                       # TOML loader + V1 迁移
    sync.py                         # 主同步流程
    github_auto.py                  # GitHub auto-clone
    db_sync.py                      # Docker MySQL via Dropbox
    auth.py                         # gh auth 探测/触发
    updater.py                      # --update 实现
    paths.py                        # 配置目录、state 文件路径
    shell.py                        # subprocess 包装、gita 安装
    output.py                       # 颜色化输出
  tests/
    test_config_migration.py
    test_toml_quoting.py
    test_cli.py
```

## 2026-09-11 Codex 双入口升级修复（已完成）

- [x] 只读核对 C: 0.153.0、V: 0.154.0，确认旧版本锁和用户 PATH 泄漏。
- [x] 备份 launcher、registration、用户 PATH 至 V:\CodexPortable\backups\upgrade-startup-repair-20260911T124042。
- [x] 实现签名验证后的版本自动登记、dual PATH 启动/退出清理，保留 root/volume/auth 校验。
- [x] Windows 隔离回归：正常升级、重复启动、拒绝降级/坏签名/损坏登记、PATH 保留、退出码/参数。
- [x] 部署本机 launcher，验证两套版本/登录、便携 verify 和新环境命令解析。
- [x] 完整测试、文档和子包版本更新，源码提交 9928d3e 已推送 origin/main；本机 portablecodex 0.1.2 / codesync 2.34.0 已安装。

验收：portablecodex 80 passed；codesync 633 passed / 13 skipped；Ruff 通过。
实机：C CLI 0.153.0、V CLI 0.154.0，两者 login status 均已登录；便携 verify exit 0 / errors 0。
重新读取持久环境后 codex 解析到 C:；PATH 仅移除 V bin，registration 仅更新版本号。

安装验收：本机 codesync 24 个源码文件、portablecodex 12 个源码文件与提交逐项一致；
installed alias 刷新成功，codexv -c 参数透传及 --version 正常。codesync --version/config-path 只读冒烟通过。
