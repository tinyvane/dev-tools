# dev-tools

[![test](https://github.com/tinyvane/dev-tools/actions/workflows/test.yml/badge.svg)](https://github.com/tinyvane/dev-tools/actions/workflows/test.yml)

个人开发工具合集，目前包含两个职责独立的安装包：

- `codesync`：类 Dropbox 零感多机 Git 仓库群同步工具（Shadow WIP 影子同步未提交草稿、自动发布空/非空目录、同步根目录散落文件、递归同步嵌套 repo/submodule、跨平台开机后台守护）。
- `portablecodex`：在 Windows 本机 C: fallback 与移动盘 V: 共享 Codex 工作区之间安全引导和切换。

`portablecodex` 0.1.2 的 `codexv` 可自动登记经过 OpenAI 签名验证的 CLI 稳定版升级，
并在启动/退出时恢复 dual PATH，避免升级后旧版本锁阻塞或普通 `codex` 误用 V:。
已有安装需更新 portablecodex 后运行 `portablecodex alias --root 'V:\CodexPortable' --execute`
刷新便携启动器；升级不会合并 C:/V: 会话。

> **codesync 是跨平台 Python 包；portablecodex 是同仓库内独立安装的 Windows 子项目。**
> V1 PowerShell 版冻结在 [v1.0.0 release](https://github.com/tinyvane/dev-tools/releases/tag/v1.0.0)，仅供回溯。

## 私有草稿（2.41.0）

默认的 `shadow` 模式把 GitHub 草稿和冲突备份写到私有仓库。正式提交仍按原分支推送。
私有项目沿用自己的仓库。公开项目需要在同一账号下预先创建独立、非 fork 的私有仓库
`codesync-private-wip`，并在各机用 `gh` 登录拥有者账号。CodeSync 按源仓库 ID 与分支隔离草稿，
自动克隆和归档会跳过这个内部库。无法确认身份、私有性或写权限时，保留本地修改并报错。

升级前请暂停旧客户端对公开项目的草稿同步。旧版隐藏引用可能已被公开读取。
先把历史草稿与冲突备份复制到私库，逐条验证对象和恢复结果，再核对原引用是否可以撤下。
升级不会自动搬迁或删除旧引用，也不能撤回已下载的副本。若曾包含凭据，请及时轮换。

`commit.skip` 中的项目默认跳过草稿。需要为手工提交的仓库同步未完成改动时，可在现有的
`[commit]` 中加入 `private_drafts`。仅允许列出原跳过名单内的目录名。以下示例保留手工提交保护。

```toml
[commit]
mode = "shadow"
skip = ["dev-tools"]
private_drafts = ["dev-tools"]
```

先在各端核实私库和已有改动，使用同一配置，重启守护进程。保留原有其他跳过项。
`--commit` 和 `commit.mode = "commit"` 仍跳过这些目录和它们的附加工作树。
此设置不限制手动 Git 操作或已有正式提交的常规推送。不要将口令、令牌或私钥放入项目。
本地文件路径直接使用指定的本地 Git 仓库。请保管好本地副本，避免使用镜像推送发布草稿引用。

## 保存后换机开发（2.43.0）

原机正式推送后即可离线。如果接收端已经确认相同的私有草稿，远端正式提交的唯一父提交是草稿基线，
且提交文件树等于草稿的工作树、暂存区与基线或提交一致，接收端可以直接快进。
接收前会备份旧草稿并重新核对本地文件和 Git 状态。`codesync resume` 只从远端读取。
`--json` 中的 `advanced` 标明本机提交是否前进，`received` 标明是否接收了私有草稿。
如暂存区另有不同版本、出现并发编辑或无法核实远端，请先检查本地改动。

### 从原项目继续开发（2.44.0）

使用支持工作树接续的交接工具时，每台电脑都打开原项目。需要继续开发时说明任务目标。
交接工具能从主目录找到既有开发分支，也能在后台处理新建的临时工作树。多份任务并行时，先确认要做的事。

在各端启用下文的连续草稿和工作树登记，并将参与设备更新到 2.44.0 或更高版本。
以下接口供工具使用，日常换机无需手工选目录。

- `codesync workspace create --json` 仅从干净、与正式远端默认分支一致的主目录创建。
  新工作树位于同步根下的 `.codesync-worktrees`。不要将该区域加入 `code_roots`。
  已有同级工作树保持原位。每次成功都会创建独立工作树，结果不明时请先核对登记。
- `codesync workspace refresh --json` 只核对当前项目。在基线、名称和链接都可核实时补齐缺少的新工作树，
  并为接续提供本机证据。已有工作树的内容和暂存区保持原样。工具选定任务后，在对应位置执行
  `codesync resume --json`，成功后重新读取 Git 状态和项目规则。
  长时间闲置后，接续时重新核实本机文件、暂存区和私库记录，过期回执不计入已同步设备。
  前台操作期间有文件事件时，后台会让路重试。重试队列清空并核实工作区后才显示确认状态。
- 新后台工作树的分支进度和草稿都存入私库，CodeSync 不会把这些分支推到正式远端。
  只提交部分文件时，新提交与剩下的草稿一起发送。两台设备各自提交产生分叉时，允许写入的同步会将独立版本另存到私库，等待人工核对。
  后台冲突备份使用短名称以兼容 Windows。设备和分支仍记录在未提交草稿中。
  已有后台分支时，CodeSync 会拦截可能连带推送这些分支的批量配置。普通 Git 命令仍由操作者控制。测试、集成和正式发布遵循原项目流程。
  未确认私库、已有同名目录、登记缺失或两端版本分叉时保留各自内容，不会自动强推、切换或合并。

### 从管理端手动快推

2.43.1 起，远程终端和已登录桌面的 GitHub 登录状态可能不同。在已启用影子同步的机器上，
运行 `codesync daemon request-flush` 可请当前用户正在运行的新版守护进程执行快推。
请求端只在本机创建一次性空标记，不读取或传递另一个会话的凭据。守护进程按已有配置处理受管
仓库的正式推送和私有草稿，继续执行版本与私库检查。此入口不发布新目录或同步根目录散落文件。
本地直接执行 `codesync daemon flush` 的行为保持不变。

只有退出码为零且返回 `{"flush":"ok"}` 才表示本次快推完成。收到 `busy` 时等当前同步结束后重试。
遇到 `expired`、`unavailable`、`failed` 或 `unconfirmed`，先查看守护进程状态和项目回执。
接收端的文件是否已经同步，需要单独核对。

多台机器可以同时登记相同的开发目录。若私库写入没有得到明确回执，CodeSync 会重新读取登记，逐一核实项目身份、目录、分支、基线和本地链接。无法核实的一批会保留待复核状态。

如果守护状态提示文件系统访问未完成，请用运行后台服务的账户检查项目目录的访问权限。恢复权限后，服务会在后续轮询重新校准。开发分支仍在另一台机器的主目录时，工具会提示待交接，并保留原目录供旧会话继续使用。

各机先配置上面的私有草稿，使用 `commit.mode = "shadow"` 并启用后台守护。
将下列选项合入已有的 `[daemon]` 段，然后重启守护进程。连续保存和自动接入工作树默认关闭。

```toml
[daemon]
continuous = true
quiet_seconds = 5
checkpoint_seconds = 30
linked_worktrees = true
```

1. 编辑器把文件写入磁盘后，守护进程在安静 5 秒后尝试保存。连续编辑时约每 30 秒尝试一次。
   它先固定本地 Git 快照，再向私库提交草稿。发现断网会保留本地快照并重试。
2. 离开前可用 `codesync daemon status` 核对文件监听、休眠通知和待处理数量。
   锁屏或休眠通知会催办等待中的保存。系统可能立即断网或停机，传输时间也取决于项目大小和网络。
   未写盘的编辑器内容、忽略文件以及跳过的项目不属于同步范围。
3. 在另一台机器的项目根目录运行 `codesync resume`，核对当前分支和私库并接收可安全应用的修改。
   命令仅作用于当前受管工作区。集成工具可读取 `codesync resume --json`，仅在退出码为零
   且状态为 `clean` 或 `saved` 时继续。若双方都有新编辑或版本无法核实，先检查本地文件和私库备份。
4. 要跨机使用开发分支，可用 `git worktree add ../myproject-feature feature` 创建同级工作树。
   正式项目必须能验证该分支的基线。目录名和分支登记在私库，其他机器仅在目录及本地分支
   都未被占用时自动创建。已有目录不会被自动改名、切换或删除。请勿把私密信息写进目录名或分支名。

如需为交接工具提供会话提示，可在安装 CodeSync 的同一 Python 环境安装可选的
`sessions` 依赖组，再在 `[daemon]` 中设置 `session_watch = true`。默认关闭。
开启后每 20 秒检查当前用户的 Codex 和 Claude Code 进程，按进程工作目录匹配受管项目。
本机回执仅包含项目目录名、工具类别、检测时间与可用状态。不会读取终端内容或对话。
工具以其他进程名运行、工作目录在项目之外或权限不足时，可能检测不到会话。
检测到进程只能说明工具尚在运行，无法判定窗口数量、最近是否输入或是否存在未保存的编辑。

远端变动提示用于加快接收。常规定期核对仍会运行，原生监听不可用时由轮询补充。
本机保存、私库确认、另一台已接收是三个不同阶段。换机前需要确认最新进度时，请在源端检查私库回执，
并在目标端核对分支、提交和暂存区。未完成的草稿保持为工作区改动。

## 安装

**macOS / Linux / WSL**:

```bash
curl -fsSL https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.sh | bash
```

**Windows (PowerShell)**:

```powershell
irm https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.ps1 | iex
```

需要 Python ≥ 3.11 + git。零 Python 第三方依赖（v2.2.0 起）。`auto_clone` 功能额外需要 `gh` CLI（首次跑时会自动调 `gh auth login`，浏览器登 GitHub，之后不再问）。

macOS Homebrew Python 和近代 Debian/Ubuntu/麒麟系统 Python 都是 PEP 668 externally-managed，`install.sh` 自动检测：

- 系统已有 **现代 pipx（≥ 1.0）** → 走 pipx 分支（每个工具单独 venv）
- 否则 → **自建一个专用 venv** 装 codesync，软链到 `~/.local/bin/codesync`（v2.6.0 起，无需 sudo、无需先装 pipx）

> **v2.6.0 起不再自动 apt 装 pipx**：部分发行版（如麒麟）apt 里的 pipx 是 0.12.x 老版本，**不支持从 git URL 安装**（报 `Package cannot be a url`），自带的 pip 也太旧建不了现代 pyproject。自建 venv 绕开了这些坑。若自建 venv 时报缺 `venv` 模块，按提示 `sudo apt install python3-venv`（或 `python3.11-venv`）后重跑即可。

所以**普通情况下你只需要那一行 curl 就够了。**

### 启动配置检查与修复

从 v2.27.0 起，`sync`、`pull`、`push`、`fork-setup`、`rename`、`delete` 和
`trash` 会在访问 Git、SSH 或 GitHub 之前检查全部 `code_roots`。如果磁盘未挂载、目录已经迁移、
路径指向普通文件，或者没有配置任何目录，Codesync 会停止当前命令，不再把配置问题显示成
“发现 0 个 repo”。

从 v2.35.0 起，`sync`、`pull`、`push` 还会检查**已配置目录内是否存在项目候选**。
目录存在但没有可同步项目时，同样列出配置路径并引导修改；不会自动改为当前运行目录。
`sync` 将可发布的非空普通项目目录也计入候选；`pull`、`push` 和 `sync --no-publish`
只计入带 `.git` 的目录。隐藏/构建/发布排除目录和空的未建仓库目录不计入发布候选。
多个有效根目录中只要有一个存在候选，就不会因为其他目录为空而阻止运行。
检查只读取本地目录；损坏仓库仍交给后续仓库诊断，不把它们当作空目录。

在交互式终端中，可以按提示输入实际代码目录；多个目录使用分号分隔：

```text
是否现在修改已配置的同步目录（code_roots）？[y/N] y
新的 code_roots: H:\SyncRepos
```

确认后，原配置会备份为 `config.toml.bak`（已存在时使用递增编号），新配置以原子方式写入。
除了失效或无项目的 `code_roots`，指向问题路径或本身失效的 `auto_clone.target` 会跟随第一个新目录修正，其他设置保持
不变。计划任务、重定向等非交互运行不会擅自修改配置，而是返回退出码 2，并打印
`codesync config-path` 对应的文件位置供手动处理。

#### 新机器首次同步（v2.39.0）

新机器上直接运行 `codesync sync` 即可。当所有配置目录都存在、可读但还没有任何项目，
并且已配置 `[auto_clone]`、`auto_clone.target` 是其中一个 `code_roots`、已安装 `gh` 时，
交互终端会询问：

```text
▸ 新机器首次同步
  要从 GitHub 克隆 <owner> 的仓库到 H:\SyncRepos 吗？[y/N] y
```

只有 `y` / `yes` / `是` 会继续，回车或其他输入回到上面的目录修复流程；按 Ctrl+C 直接退出。继续后仍有版本检查
和安全倒计时。若本机留有旧的仓库清单（`known-repos.json` 中仍有仓库名），提示会显示数量并说明
“盘没挂载请选 N”；选 y 时自动按 `--rebaseline` 处理，保证本轮不会归档 GitHub 上的任何仓库。
`pull` / `push` 只处理本机已有仓库，不会克隆新仓库；新机器请先运行 `codesync sync`。
`pull` 默认仍会初始化 / 更新已有仓库的子模块（`[submodules] recurse = false` 可关）；`push` 不拉取，
也不碰子模块。

脚本、计划任务等非交互环境不会询问，可显式使用下面两个参数：

新机器确实需要向空目录首次克隆时，显式使用 `codesync sync --allow-empty`。
这只允许“目录存在但没有项目”，不会绕过路径有效性或写操作版本检查。
若新机器 / 新盘带着旧 `known-repos.json`，使用 `codesync sync --rebaseline`：只从 Known
移除本地缺失名字并按现有排除规则重新 clone，保留 tombstone、垃圾箱和删除日志记录，本轮不归档。
它也允许有效的空根目录；扫描退化时拒绝重建。批量缺失保护触发时，交互终端可显式输入
`y` / `yes` / `是` 执行同样操作，其他输入均退出。
未带参数的 `codesync` 仍显示帮助；日常同步使用 `codesync sync`。

### dev-tools 的位置与自更新

`dev-tools` 可以继续作为项目放在 `H:\SyncRepos\dev-tools`，不必移动到上一级。
正常 pip 安装（非 `-e` 开发安装）的 `codesync` 运行于 Python 的安装目录；
移动源码仓库不会移动或损坏已安装命令。同步源码和升级已安装工具是两件独立的事：
`codesync --update` 从 GitHub `main` 安装新版，不依赖原来的本地源码路径。
Windows 默认后台更新，以便启动器退出后替换 `codesync.exe`；完成后用
`codesync --version` 核验。默认 `[commit].skip` 包含 `dev-tools`，其源码修改需手动提交。可按上文启用私有草稿。

`codesync --version`、`codesync --update`、`codesync config-path`、`codesync init` 和帮助命令不依赖
代码目录，因此不会被这项检查阻断。

### Linux / Rocky 新机器准备

安装脚本会先检查 Python 和 git。Rocky 最小化系统常见缺口是 **没有 Python 3.11+** 或 **没有 git**：

```bash
dnf install -y python3.11 python3.11-pip git
python3.11 --version
git --version
```

如果 `python3.11` 包找不到，先启用 CRB / EPEL 后再装：

```bash
dnf install -y dnf-plugins-core
dnf config-manager --set-enabled crb
dnf install -y epel-release
dnf install -y python3.11 python3.11-pip git
```

`codesync` 本体安装不强制要求 GitHub CLI，但要让首次 `codesync sync` 自动 clone GitHub repo，建议提前装 `gh`：

```bash
dnf install -y 'dnf-command(config-manager)'
dnf config-manager --add-repo https://cli.github.com/packages/rpm/gh-cli.repo
dnf install -y gh
gh auth login
```

`gh auth login` 交互建议：

- GitHub host 选 `GitHub.com`
- Git protocol 选 `SSH`
- 新机器通常选择生成新的 SSH key 并添加到 GitHub
- SSH key passphrase 是私钥密码；想让 `codesync sync` 自动化不被打断，可以直接回车留空

然后重新跑安装脚本：

```bash
curl -fsSL https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.sh | bash
```

### 国内 / GitHub 被墙的网络（v2.6.0 起）

安装脚本会**自动探测 github.com**；连不上时自动改走国内镜像（ghfast.top / gh-proxy.com / mirror.ghproxy.com 里第一个通的），并把 pip 构建依赖切到清华 PyPI 镜像。**装完后 `codesync --update` 也走同样的自动探测。**

但**那一行 `curl`/`irm` 本身**是从 `raw.githubusercontent.com` 拉脚本的，这个域名在国内常被墙。所以第一步要用镜像地址拉脚本（脚本拉下来后，后面的 pip clone 它会自己处理）：

**麒麟 / Linux / macOS / WSL**:

```bash
bash -c "$(curl -fsSL https://ghfast.top/https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.sh)"
```

**Windows (PowerShell)**:

```powershell
irm https://ghfast.top/https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.ps1 | iex
```

镜像前缀可换（`https://gh-proxy.com` / `https://mirror.ghproxy.com`，失效了换一个就行）。想强制指定镜像、或自动探测没选对，可设环境变量后再跑安装命令：

```bash
export CODESYNC_GH_MIRROR=https://ghfast.top      # GitHub 走这个镜像
export CODESYNC_PIP_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple   # 可选，覆盖 pip index
```

```powershell
$env:CODESYNC_GH_MIRROR='https://ghfast.top'
$env:CODESYNC_PIP_INDEX='https://pypi.tuna.tsinghua.edu.cn/simple'   # 可选
```

`codesync --update` 同样读这两个环境变量（不设则自动探测）。

## 状态符号说明

`codesync sync --status` 用文字标签代替 `gita ll` 的 cryptic 字符：

| 标签 | 含义 |
|---|---|
| `clean` | 工作区干净，与远端同步 |
| `modified` | 工作区有已跟踪文件的改动（未 commit） |
| `untracked` | 有未跟踪的新文件 |
| `mixed` | 既 modified 又 untracked |
| `stash` | 有 `git stash` 里的暂存内容 |
| `ahead N` | 本地比 upstream 多 N 个提交（待 push） |
| `behind N` | 本地比 upstream 少 N 个提交（待 pull） |
| `diverged` | 本地与 upstream 已分叉（既 ahead 又 behind） |
| `no upstream` | 本分支没有配 upstream（如新建本地 repo 还没 push） |
| `error` | 探测 status 出错（如 timeout） |

带 `--problems` 时只显示非 clean 行，clean 的全部隐藏。

只要最终状态中存在非 clean 仓库，状态表末尾会自动出现“非 clean 仓库处理指引”：列出对应
完整目录，并按 modified/untracked/mixed、stash、ahead、behind、diverged、no upstream 或 error
给出中文含义和安全命令。这个收尾不仅用于 `sync --status`，完整 `codesync sync`、
`codesync pull` 和 `codesync push` 执行后的最终状态也会显示。

在 `sync --status` 中，指引完全只读，不会替你 add、commit、stash、pull、push 或删除 stash。
完整 `sync` / `pull` / `push` 结束后，同一区域会根据本轮执行结果说明残留原因，例如
`[commit].skip`、第三方 pull-only、pull/push 失败或 stash 需要人工决定。建议先复制列出的
完整路径运行 `git -C "<仓库完整路径>" status --short --branch`；处理完再运行
`codesync sync --status --problems` 复查。

从 v2.34.0 起，带 stash 的仓库会在指引中附加“最新 stash 只读诊断”：显示本地时间、
来源/说明以及包含 untracked 在内的文件清单，并把 stash 的 tracked、index、untracked
内容快照逐项与当前 `HEAD` 比较。`## main...origin/main` 且没有文件行只表示当前工作区干净，
stash 仍可独立存在。若 stash 仍有当前 `HEAD` 不同或不存在的内容，指引明确要求不要 drop；
只有全部内容已与 `HEAD` 相同且检查期间 stash 对象 ID 未变化，才给出完整路径的删除候选命令，
执行前仍须人工核对对象 ID。Codesync 永远不会自动 apply/pop/drop。

## 用法

全部命令和参数都有中文说明：

```bash
codesync help                  # 总览：全部命令 + 常用场景
codesync help sync             # 某个命令的完整参数（等同 codesync sync --help）
codesync help trash purge      # 子命令的完整参数
codesync help all              # 一次列出全部命令和参数
```

参数必须写全称：v2.39.0 起不再接受前缀缩写（例如 `--wor 3` 不再被当成 `--workers 3`）。

```bash
codesync sync                  # 一条命令做完：clone 缺失 + 发布新目录（含空目录）+ 影子同步未提交草稿 + pull + push
codesync sync --commit         # 单次强制把脏工作区打包为正式 Git commit（覆盖默认 shadow 影子同步）
codesync sync --no-push        # 不执行 push
codesync sync --no-publish     # 跳过"自动发布本地孤儿目录"步骤
codesync sync --no-commit      # 不同步未提交工作区草稿，也不自动生成提交
codesync sync --status         # 只看 repo 状态，不操作
codesync sync --status --problems  # 只显示需要关注的 repo（隐藏 clean）
codesync sync --workers 4      # 覆盖网络 Git 并发数
codesync sync --local-workers 16  # 覆盖本地元数据扫描并发数

codesync daemon install        # 注册开机后台自启 + 锁屏自动快推钩子并立即启动
codesync daemon status         # 查看守护进程、锁屏钩子状态、最近心跳与防抖队列
codesync daemon uninstall      # 停止并移除开机自启与锁屏守护任务

codesync pull                  # 只拉：拉取远端正式提交与影子草稿，不 push / 不 clone / 不发布
codesync push                  # 只推：上传影子草稿与待推送提交，不 pull
codesync pull --no-commit      # 不处理脏工作区草稿（pull / push 都支持）

codesync init                  # 重新跑首次配置向导（gh 自动检测 + 写 TOML）
codesync fork-setup            # 给所有本地 fork 自动配 upstream remote（一次性 backfill）
codesync rename foo bar        # 本地目录 + GitHub repo 一起改名
codesync rename bar --local-only   # 只改本地目录名，GitHub 和 origin 不动
codesync delete foo            # 本地完整目录 + GitHub repo 一起移入垃圾箱
codesync delete foo --local-only   # 只把本地目录移入垃圾箱，GitHub repo 不改名不归档（删除前仍会提交并推送）
codesync trash list            # 查看本机 .codesync-trash
codesync trash restore foo     # 本地和 GitHub 一起恢复
codesync trash purge foo       # 输入名称确认后先写删除日志，再永久清理本地和 GitHub 垃圾
codesync migrate-config        # 一次性把 V1 config.local.ps1 迁移成 TOML

codesync --update              # 自更新（Windows 默认后台跑，日志在 ~/.config/codesync/update.log）
codesync --update --foreground # 同步跑，实时看 pip 输出（排查用）
codesync -U                    # short form of --update
codesync --version
codesync config-path           # 打印配置文件路径
```

### PortableCodex：Codex 状态与移动工作区

Codex sessions、memory、SQLite、移动盘迁移和 `codexv` 已拆分为同一仓库中的独立工具
[`portablecodex`](tools/portablecodex/README.md)。`codesync` 不再读取或修改这些数据。

```powershell
python -m pip install --user `
  'git+https://github.com/tinyvane/dev-tools.git#subdirectory=tools/portablecodex'
portablecodex onboard
```

已有命令的映射是：`codesync context ...` 改为 `portablecodex context ...`；
`codesync portable <action>` 改为 `portablecodex <action>`。现有 `V:\CodexPortable` 无需重新迁移。

portablecodex 0.1.1 将加密凭据文件隔离在每台 PC 的 LocalApplicationData，V: 继续共用会话和 memory。
已有用户退出 V: Codex 后运行 `portablecodex alias --execute` 更新启动器；旧加密凭据保留备份，
回原电脑时按机器身份恢复，不会被另一台电脑的新登录覆盖。

从 v2.19.0 起，push 阶段只连接真正比 upstream ahead 的仓库；已同步仓库跳过网络连接，
v2.33.0 起只汇总显示跳过数量。有提交但尚无 upstream 的新分支，仅在 `origin` 明确存在且
没有既有 branch remote/merge 配置时，显式使用 `--set-upstream origin <branch>` 完成首推。

### `sync` / `pull` / `push` 怎么选

`codesync sync` 是**唯一会做完整协调**的命令：clone 别的机器新建的 repo、发布本地孤儿目录、
按 Repository ID 处理垃圾箱信号、跟进跨机改名。`pull` 和 `push` 是它的两个子集预设，只搬运
已有仓库的提交，**不 clone、不发布、不归档**。

- `codesync pull` = 自动 commit → rebase pull。**仍然会先 commit**：整条流水线的顺序
  （commit → rebase pull → push）就是为了让你的改动先进 Git 再动历史，`--autostash` 只是兜底。
  不想提交用 `--no-commit`。
- `codesync push` = 自动 commit → push。**不 pull**，所以一个已经和远端分叉的仓库会被 git
  直接拒绝，而不是被"想办法"合并 —— 这是有意的。待办会明确说明没有执行 rebase、工作区仍保持
  push 前状态；**要收敛分叉请用 `codesync sync`**。
  codesync 永远不会 force push，也不会引入第三种合并策略。

v2.22.0 起核心顺序是“自动 commit → `git pull --rebase --autostash` → push”。这会把尚未推送的
本地 commit 重放到远端最新之上，让多机同时 auto-commit 产生的分叉能自动收敛。已有未完成的
rebase / merge / cherry-pick / revert 会被跳过，不会自动 abort；codesync 自己发起的 rebase
若冲突则自动回滚。autostash 应用冲突时改动仍在 stash，依提示手动处理。任何仍需人工处理的
分叉、clone 目录冲突、损坏残骸、远端异常和脏 submodule 会在最后的“需要你处理的事项”中再次
集中列出，并附可复制执行的命令，不必从大量 repo 的滚动输出中回找警告。

从 v2.33.0 起，某 repo 的 pull 失败后，完整 sync 会跳过该 repo 的后续 submodule update
和 push，不会对同一认证/网络故障重复卡住，也不会在未获得远端最新状态时继续推送。

从 v2.33.1 起，auto-clone 已因现有目标目录而拒绝覆盖时，同一轮 publish 会跳过该路径，
不会紧接着把它当成“孤儿目录”创建远端。如果目标目录唯一包含一个完整 Git 子仓库，且该
子仓库 origin 的 GitHub owner/name 与待 clone 仓库完全一致，Codesync 会明确报告
“仓库多嵌套一层”并给出先检查、再保留外层备份和提升子仓库的命令。此识别只提供指引，
不会自动移动或删除目录；多一个文件、origin 不匹配或任何探测不确定都会按普通冲突保留原位。

Windows 上 bash 的 `>nul` 误建的保留名文件会在暂存失败重试或首次发布时被排除；只有这类
垃圾的目录不会自动发布，codesync 保留文件并提供人工清理命令。clone 可直接进入完全空目录，
普通目录冲突建议备份到隐藏的 `.项目名-local`，避免下轮误发布备份。

GitHub SSH remote（如 `git@github.com:owner/repo.git`）在 codesync 进程内会透明走 GitHub 官方
`ssh.github.com:443` 端点，避免批量同步直连 TCP 22。这个设置只传给 codesync 启动的 Git/gh
子进程，不改仓库 remote、不改 `~/.ssh/config`，也不影响 codesync 之外的手动 Git 命令。

443 端点在 OpenSSH 中有独立的 `[ssh.github.com]:443` host key。codesync 会把可信 key 放在只含
这个端点的 `~/.config/codesync/known_hosts`：优先从用户已信任的 `github.com` 条目（含 hashed
known_hosts）派生 —— 这样 GitHub 轮换 host key 时能自愈；派生不到才用既有缓存，新机器再通过
TLS 校验的 GitHub meta API 获取。它不会写
`~/.ssh/known_hosts`，也不会降低 `StrictHostKeyChecking`；要完全自行管理可设
`[sync] github_known_hosts = false`。

实际写同步开始前会显示上述连接保护和本次 worker 数，并倒计时 10 秒。倒计时期间按 `Ctrl+C`
会在 clone、publish、commit、pull、push 之前安全取消；`codesync sync --status` 不倒计时。
POSIX 默认启用 SSH ControlMaster，让并发 GitHub 操作共享一条 TCP 连接，此时网络默认 8 workers；
Windows 或复用不可用时网络默认 4（v2.25.0 之前是 1，导致 Windows 上每个仓库串行握手）。
纯本地元数据扫描按 CPU 自动扩展（最多 32），可分别用 `--workers N` 和 `--local-workers N` 覆盖。

v2.20.0 起所有非交互 git/gh/pip 子进程都有分层 timeout，超时会作为“不确定”处理，不会误判为
repo 不存在或工作区干净。慢网络可在启动前设置 `CODESYNC_TIMEOUT_SCALE=2` 同比放大全部档位；
交互式 `gh auth login --web` 不受 timeout 限制。v2.33.0 起 Codesync 启动的 Git 命令强制非交互凭据模式；
凭据缺失直接报错，不弹 Git Credential Manager UI。Git 网络传输超时时会终止完整子进程树，
避免后代继续持有输出 pipe 而让命令在显示 timeout 后仍卡住。

**第一次跑** `codesync sync`（v2.2.6 起）：如果配置文件不存在，自动跑 first-run wizard ——
检测 gh 登录（没登就弹浏览器走 OAuth Device Flow）、读出你的 GitHub 用户名、写好 TOML
（默认 `auto_clone.owner = <你的 gh login>`、`target = ~/SyncRepos`）、确认后立刻开 sync
把你 GitHub 名下所有 repo 自动 clone 下来。**装完 codesync 后只需 `codesync sync` 一条命令，
不需要手动编辑任何文件。**

### Repo 垃圾箱（v2.17.0）

若本地 origin 指向的 GitHub repo 已明确返回 404，可运行
`codesync delete <名> --local-only` 把完整目录（含 `.git`）移入本地垃圾箱。因为远端不存在，
此路径拿不到 Repository ID、不会写 tombstone，也不会尝试 push；若 404 实际来自账号不可见或转移，
会从本机 `Known` 中摘名，让下次 sync 重新 clone，而不是把重新可见的真实远端误判为本地删除后归档。
`Known` 摘名会在移动前原子落盘；普通 `--local-only` 也会先写 Repository ID tombstone，再移动并记录
完整 Trash 状态，因此进程中断或最终状态写入失败不会把仍存活的远端留给下轮误归档。只有明确的
repository 404 才算不存在；DNS、TLS、网络超时、403、缺少命令或其他不确定结果都不会放行。
`--local-only` 后 sync 会保留本机删除意图，不会因远端仍存活而自动恢复目录或提示 repo 重新出现。

`codesync delete foo` 不再执行不可恢复的删除：GitHub 上把 repo 改为
`zz-trash--v1--<时间>--<ID摘要>--foo` 后 archive，本地把整个目录原样移动到
`<code_root>/.codesync-trash/`。原 GitHub 名称 `foo` 随即可以复用；`.env`、ignored 文件、
stash、本地分支和 `.git` 历史都留在垃圾箱中。

另一台运行 **同一最新版** codesync 的机器下次 sync 会按不可变 Repository ID 识别旧 repo，
先把旧本地目录移入自己的 `.codesync-trash`，再处理可能出现的新同名 repo。GitHub repo 转移、
权限变化或列表异常不会被当成删除信号。恢复用 `codesync trash restore foo`；只有
`codesync trash purge foo` 会永久删除。恢复时先完成同一 code root 内的目录 rename，成功后才移除
manifest；失败的条目仍可被 `trash list` / `trash restore` 发现，越出对应 root 的路径会被拒绝。

v2.36.0 起，删除事件还会写入私有 GitHub 仓库 `<owner>/codesync-journal`，需要 `gh` 的
`repo` 权限；首次写入时自动创建，codesync 自动同步会排除它。日志写入成功后，即使远端垃圾仓库
被网页、`gh repo delete` 或 `trash purge` 永久删除，其他机器上线 sync 仍会按 Repository ID
把旧本地副本移入 `.codesync-trash`；仍 active 的 ID 永远不会被日志移走。
**不要手动 clone 或删除 `codesync-journal`**，它保存尚未上线机器需要的删除信号。
日志暂时不可用时，delete 会提示并由下次可推送的 sync 自动补发，其余同步照常；purge 必须先
确保日志条目存在，否则保留本地垃圾并拒绝永久删除。远端已明确 404 时，确保日志后仍可清理本地。
`--local-only` 条目的 purge 只清理本地，不访问 GitHub 或日志。

未完成 clone 只有在 HEAD 存在、loose/packed branch refs 明确不存在且工作区为空时才会被识别；
refs 权限或 IO 错误属于“不确定”，目录保持原位，不会被自动移入垃圾箱。合法但尚无任何 commit 的
空远端与这个指纹相同；v2.33.0 起只在 `git clone` 成功返回后写入严格格式标记，使它保持可操作；
无标记或格式错误的目录仍作为中断 clone 处理。

删除保护和恢复都按不可变 Repository ID 记录。旧 ID 的 tombstone 不会阻止后来复用同名的新 repo；
远端 `zz-trash--v1--...` 名称无论本机是否见过对应 tombstone 都不会被自动 clone。

除 `sync --status` 外，所有 sync 每次都 fresh 检查 main 上的版本。网络不可用、版本未知或本机
落后时 fail closed，只允许只读 status，避免旧客户端误解垃圾箱协议。

## 配置

`~/.config/codesync/config.toml`（所有平台同路径）：

```toml
# 哪些目录下放着 git repo（递归一层）
code_roots = [
    "~/SyncRepos",
    # "~/code",
    # "D:/projects",
]

# 可选：GitHub repo 自动同步
# - 远端有、本地没 → clone
# - 远端进入 codesync trash → 本地目录移入 .codesync-trash
# - 本地目录删了 + push → 远端改垃圾箱名并 archive
[auto_clone]
owner               = "your-github-username"
target              = "~/SyncRepos"
skip                = []
skip_confirmation   = false
abort_if_shrink_pct = 20   # GitHub 列表骤减保护阈值（防 API 异常误删）

[sync]
# net_workers = 4          # 省略则按 SSH 复用是否生效选择 8 或 4
# local_workers = 16       # 省略则按 CPU 推导，最多 32
countdown_seconds = 10     # 设 0 可跳过倒计时（仍显示同步安全说明）
ssh_multiplex = true
github_known_hosts = true  # false：完全由你管理 ssh.github.com:443 信任
stall_bytes_per_sec = 1000 # HTTP 低于此速度持续 stall_seconds 即中止
stall_seconds = 300        # 设 0 关闭 HTTP/SSH 停滞检测，退回纯时长 timeout
cleanup_stale_packs = true # 清理超过 24 小时的中断传输 tmp_pack_* 残留

[pull]
rebase = true              # false：退回 v2.20.0 的 --ff-only

```

pull / push 这类增量传输用 900 秒兜底，`git clone` 和首次 `gh repo create --push`
用 3600 秒（传的是整个历史，且被杀掉会留下需要人工清理的半成品目录）；真正不再推进的 HTTP/SSH 连接由
low-speed / ServerAlive 在 300 秒内中止 —— 也就是说停滞检测总是先于超时开火，超时只是最后一道网。
（v2.25.0 之前 pull/push 用的是 120 秒，反而比 300 秒的停滞窗口更早，导致停滞检测在这条路径上从未生效，
而且任何超过约 1.8 MB 的传输每轮必然超时。）清理只触碰超过 24 小时的临时 pack，不会删除正在进行的
fetch/clone 文件。

并发默认值：网络操作在有 SSH 连接复用时 8、没有时 4；本地元数据扫描按 CPU 数推导（上限 32）。
Windows OpenSSH 不支持 ControlMaster，所以网络并发在 Windows 上恒为 4（v2.25.0 之前是 1，
141 个仓库要串行握手 15-24 分钟）。用 `--workers N` 或 `[sync].net_workers` 可以覆盖。

> 注：V2.13.0 起移除了 V1 的 Docker MySQL 跨机同步功能 —— codesync 现在是纯 git repo 同步工具。

## 技术路径（简述）

> 详见 [`plan.md`](./plan.md) 和 [`CLAUDE.md`](./CLAUDE.md)

| 决策 | 选择 | 理由 |
|---|---|---|
| 语言 | Python ≥ 3.11 | gita 本来就是 Python 包，依赖谱系一致；TOML 标准库可读 |
| 分发 | `pip install --user git+https://...@main` | 不上 PyPI，少一个信任 hop，少一份发版纪律 |
| 配置 | TOML（`~/.config/codesync/config.toml`） | 无代码执行风险，跨平台路径一致 |
| 认证 | 复用 `gh auth login` | Device Flow UX 等价 `claude auth login`，顺带搞定 SSH key |
| 自更新 | `pip install --upgrade` 内部包装 | Windows 上用 detached subprocess 绕过自我覆盖问题 |
| 版本管理 | git tag + GitHub Release | 工业标准，V1 永久可回溯（`v1.0.0`） |
| 跨平台 shell | `proc.run(list)` 统一 UTF-8、timeout，永不用 shell=True | 避免挂死、locale 乱码、cmd 特殊字符和 shell injection |

## 从 V1 升级

```bash
# 1. 装 V2（不会动你的 V1 文件）
curl -fsSL https://raw.githubusercontent.com/tinyvane/dev-tools/main/install.sh | bash
# 或 irm .../install.ps1 | iex

# 2. 一次性迁移配置
codesync migrate-config        # 读 ~/dev-tools/config.local.ps1 → ~/.config/codesync/config.toml

# 3. 跑一次确认
codesync sync --status

# 4. 用着没问题后可以删掉 V1（仓库和你 PROFILE 里的 sync/syncp/syncs alias）
```

V1 release 永远可以 `git checkout v1.0.0` 拿回。

## 开发

```bash
git clone git@github.com:tinyvane/dev-tools.git
cd dev-tools
pip install --user -e ".[dev]"
pytest tests/
```

## License

MIT
