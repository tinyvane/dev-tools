# Changelog

本文件记录 codesync 的用户可见版本变化。日期使用北京时间。

## [Unreleased]

## [2.44.0] - 2026-12-24

- 新增 `codesync workspace create --json`。工具可从已核实的默认分支创建独立工作树，保留用户熟悉的主目录。
- 后台工作树的登记、开发提交和未提交修改只通过私库传输。其他设备能从原项目接收，正式远端保持原样。
- 新增 `codesync workspace refresh --json`。换机时核对本项目登记和最新进度，按需补建新目录。已有文件由选定任务的 `resume` 单独核对和接收。
- 修复频繁前台同步推迟后台完整巡检的问题。接续闲置项目时重新核对本地文件和私库，保留已有空目录。
- 前台创建工作树时，后台事件先显示待重试。重新检查主目录未变化后，保留原回执和原核验时间。
- 后台工作树只提交部分文件时，新提交和剩余草稿一起传输。发生分叉时，保存操作将独立版本另存到私库。
- 缩短后台工作树分叉时的备份名称，避免 Windows 长路径导致 Git 无法写入私库。
- 连续保存、手动快推、会话检测和定期同步覆盖已验证的后台工作树。已有同级工作树继续使用原位置。

## [2.43.1] - 2026-12-24

- 新增 `codesync daemon request-flush`，让已运行的本机守护进程在自己的登录环境快推受管仓库。
  命令只接收本次请求的结果。忙碌、未确认、冲突和失败均返回非零退出码，原有 `daemon flush` 入口保持不变。

## [2.43.0] - 2026-12-24

- 原机正式推送后即使休眠，另一台也可接续已确认的同一份草稿。仅接受从原基线直接前进、文件树完全一致且暂存区没有独立版本的提交。接收命令不会改远端，后续私有草稿保留旧快照。
- 新增可选的 `[commit].private_drafts`。在影子模式下可为手工提交的仓库单独启用私有草稿，默认不启用。自动提交继续遵守原跳过名单，包括同仓库的附加工作树。
- `codesync resume --json` 分别报告是否接收了草稿和正式提交是否前进，帮助编辑器重新读取变更。

## [2.42.2] - 2026-12-24

- 多台设备同时首次登记同一开发目录时，推送结果不明确的一端会重新读取私库。仅在整批登记与本地一致时确认，避免将重复登记误报为同步失败。
- 登记缺失、内容不同或工作树链接有变化时保留现场，不重复推送。

## [2.42.1] - 2026-12-24

- 某个目录暂时不能访问时，守护进程保留待处理状态并在后续轮询重试，避免后台进程退出。
- 其他机器登记的开发分支仍在本机主目录使用时，提示待交接，保留原会话和未提交工作。

## [2.42.0] - 2026-12-24

- 支持可选的按项目会话检测，为交接工具提供当前用户的 Codex 和 Claude Code 进程状态。
- 在不支持文件执行位的工作区，保留已接收草稿的脚本权限，避免跨系统往返时产生虚假改动。
- 新增可选的连续私有草稿保存。监听文件变化和系统休眠提示，离线先保存本地恢复点，联网后重试。
- 新增 `codesync resume [--json]`。换机时仅检查当前项目，支持分开接收已暂存和未暂存的修改。
- 可在私库登记同级 Git 工作树。其他设备仅补建尚未占用且基线可验证的目录。
- 接收前复查文件、暂存区、分支和忽略文件冲突。另一端放弃草稿时保留可核验的私有备份。
- 守护状态显示监听、待保存和待核对数量。修复只读检查刷新真实 Git 索引导致的重复触发。

## [2.41.0] - 2026-12-24

- 公开 GitHub 项目的影子草稿与冲突备份改存同账号的私有库 `codesync-private-wip`，按仓库 ID 隔离。
  请先准备私库并单独核查旧引用。私有项目继续使用原库。
- 每次写入前核实目标与权限。远端变更、地址重写到其他库或私库不可用时停止写入。
  守护进程报告失败，锁屏快推不再用旧草稿覆盖其他机器的新版本。

## [2.40.7] - 2026-12-01

### Fixed

- **只含空目录的工作区不再被当作“未同步草稿”**：此前空目录计入 `is_clean` 判定，工作区相对 HEAD
  只多出空目录（如 `theme/assets/images`、`.claude/.plans`）就会被视为本机有未同步修改。后果有二：
  其他机器的真实草稿到来时被判成“双机离线冲突”，推送 `wip-conflict` 并拒绝铺回（实测 Mac mini 上
  `mypersonalweb`、`WechatBackup` 因此长期拿不到其他机器的草稿）；只含空目录的草稿在四台机器间
  反复发布 / 铺回 / 清理，每轮同步都产生无意义的状态变化。现在空目录单独存在时一律视为干净：不发布、
  不触发冲突、不阻止铺回远端草稿；空目录仍会随包含真实文件改动的草稿一起同步。
- **自动清退旧版遗留的纯空目录远端草稿**：≤ v2.40.6 发布的、相对基线没有任何文件改动的影子快照
  不再被铺回；干净机器同步时直接删除该远端 ref，有真实草稿的机器则正常覆盖它。

## [2.40.6] - 2026-12-01

### Fixed

- **影子同步空目录扫描不再遍历被 .gitignore 整体忽略的目录**：`_find_empty_subdirs` 此前对整个工作区
  `os.walk` 并逐个 `lstat`，只跳过一组写死的目录名；仓库内置的 `.runtime/` Python 运行时、数据转储等
  被忽略的大目录也会被完整遍历。在慢速外接盘（i512400 的 `H:\SyncRepos`）上单仓耗时超过 1 小时，
  守护进程首轮对齐与排队的前台 `codesync sync` 被一并拖住。现先用一次
  `git ls-files -o -i --directory`（git 不会进入被忽略目录）取得整体忽略的目录并在遍历时剪枝；
  这些目录里的空目录原本就会被随后的 `check-ignore` 过滤，结果不变。
- **影子快照 `git add` 失败时附带 git 原始报错**：此前只显示“临时索引 git add 失败”，无法定位原因。

## [2.40.5] - 2026-12-01

### Fixed

- **后台守护进程不再因 gh token 失效而永久挂起**：此前 `ensure_gh_authenticated()` 在 token 失效时
  无条件启动交互式 `gh auth login --web`；守护进程（Windows pythonw / macOS launchd）无人能完成浏览器
  授权，首轮对齐因此无限阻塞（实测 i512400 卡在“GitHub 认证”4.5 小时）。现仅在真实 TTY 且未设置
  `CODESYNC_HEADLESS` 时才发起登录；否则立即报错并给出 `gh auth login` 修复命令，本轮跳过 GitHub 操作。
  守护进程现在在所有平台（不再仅 Windows）设置 `CODESYNC_HEADLESS=1`。
- **代码目录无响应时守护进程保持可控**：macOS 首次让 launchd 下的 Python 访问外接卷（如
  `~/SyncRepos -> /Volumes/DevSSD`）时，`opendir` 会一直阻塞到用户点击 TCC 授权弹窗，守护进程随之
  冻结：不响应 `daemon.stop`、`daemon status` 也看不出原因。现每轮先在后台线程探测 code roots，
  20 秒无响应即标记为 `waiting`、写日志并发一次桌面通知（说明需在“隐私与安全性”中授权），
  授权或挂载恢复后自动执行首轮全量对齐；仍被阻塞的探测不会重复派生线程。

## [2.40.4] - 2026-11-30

### Fixed

- **修复守护进程执行后台同步期间运行 `codesync sync` 无输出卡住及 `daemon status` 无运行记录问题**：
  - **前台立即提示与秒级抢占接管（`daemon.yield`）**：此前后台守护在慢速磁盘（如外挂移动硬盘 `H:\SyncRepos`）执行百仓全量同步时，前台 `codesync sync` 在打印任何内容前静默阻塞等待 `daemon-sync.lock`（最长 300s 无任何输出，且超时未做互斥失败拦截）。现改为前台检测到锁占用时立即打印当前后台任务与 PID，并写入 `daemon.yield` 通知后台在当前单仓 Git 操作收尾后立即让出同步锁（无需等完整轮百仓扫完）；前台完成后后台自动对齐本地基线，不重复全量重扫。
  - **启动即持久化运行状态**：`daemon run` 获取单实例锁后立即写入 `daemon-state.json`（含 `pid` 与实时 `active_sync` 当前任务描述），修复刚启动首轮全量同步期间执行 `codesync daemon status` 显示“当前进程: 运行中”却提示“尚无守护进程运行记录”的割裂提示。
  - **增强 Windows 守护进程热重启**：`daemon install` / `uninstall` 停止旧进程时若优雅退出超时，自动定位并清理残留 `run_daemon.pyw` 进程，确保版本升级后新守护进程 100% 生效。

## [2.40.3] - 2026-11-30

### Fixed

- **修复 Windows 后台守护执行 `git.exe` / `gh.exe` 时闪烁弹出黑框窗口**：`pythonw.exe` 本身无控制台，
  此前派生控制台子进程时未携带 `CREATE_NO_WINDOW`（`0x08000000`），导致 Windows 为每个 `git.exe`
  单独分配可见控制台窗口一闪而过。现已在 `proc.run` 对所有捕获及无头后台子进程（含 `capture=False` 的后台
  `git clone`）强制注入 `CREATE_NO_WINDOW` 与静默句柄，实现后台 100% 零窗口无感同步。

## [2.40.2] - 2026-11-30

### Fixed

- **修复 Windows 无控制台 `pythonw.exe` 后台启动秒退**：在无控制台子进程（`pythonw.exe`）下
  `sys.stdout` / `sys.stderr` 为 `None`，此前导入 `codesync.output` 时调用 `sys.stdout.isatty()`
  会抛出 `AttributeError` 导致守护进程静默退出，进而使 `codesync daemon status` 显示“已安装”但“当前进程: 未运行”。
  现已在 `output.py` 安全兼容 `None` 流、将 `.pyw` 启动器的空标准流自动挂载至 `daemon.log`，并在
  `daemon install` 拉起后台进程后轮询校验 `daemon.lock` 存活状态。

## [2.40.1] - 2026-11-30

### Fixed

- **Windows `daemon install` 免管理员权限注册自启**：改用当前用户注册表
  `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\CodesyncDaemon` + `Start-Process -WindowStyle Hidden`
  拉起 `pythonw.exe`，彻底消除普通权限 PowerShell 下 `schtasks /SC ONLOGON` 报
  `ERROR: Access is denied.` 的问题；`Win+L` 锁屏即时快推由常驻进程内 `WTSRegisterSessionNotification`
  免权限实时响应（计划任务锁屏钩子仅作为可选增强，无权限不报错）。
- **外挂移动硬盘（如 `H:\SyncRepos`）热插拔支持**：`daemon install`、`daemon run` 与 `daemon flush`
  在已配置代码目录尚未挂载时不再启动失败退出；后台守护以 `waiting` 状态静默待机（仅状态变化时记录一行日志），
  检测到移动硬盘插入挂载后自动执行全量同步对齐。

## [2.40.0] - 2026-11-30

### Added

- **Shadow WIP 零感影子同步（默认 `commit.mode = "shadow"`）**：无论后台自动同步还是手动运行
  `codesync sync` / `pull` / `push`，未提交工作区草稿（含已暂存、未暂存、未跟踪文件与项目内空子目录）
  均打包至远端隐藏引用 `refs/codesync/wip/<branch_key>`，不再向正式分支制造 `chore: auto-commit`，
  跨机完整还原 `git status` 编辑现场。需要旧版自动正式提交时可用 `--commit` 或 `[commit] mode = "commit"`。
- **跨机草稿消融与防冲突机制**：本机通过 `~/.config/codesync/wip-state.json` 记录已同步草稿指纹；
  另一台电脑继续改写草稿或完成正式 `git commit` 后，原电脑下次同步会自动把旧草稿留存至
  `refs/codesync/local-backup/<ts>` 并平滑推进，不触发假冲突。主动 `git restore` 放弃草稿会自动清理远端
  WIP 引用；真正的双机离线冲突保留本地文件并将本机草稿推至 `refs/codesync/wip-conflict/*`。
- **Dropbox 风格全目录语义**：
  - 顶层空目录自动建库同步（`git commit --allow-empty`，不向用户目录注入 `.gitignore` 或 `.gitkeep`）；
  - 新建非空目录在 `shadow` 模式下同样零文件污染建库，目录内未提交文件直接进入 Shadow WIP；
  - 根目录散落单文件（含 `.codesyncignore`）通过隔离工作区镜像至私有 `<owner>/codesync-root-files`，
    远端删除本地文件时移入 `.codesync-trash/root-files/`，双机冲突自动保留双份；
  - 支持在 `<code_root>/.codesyncignore` 声明忽略规则；
  - 支持在资源管理器 / Finder 直接重命名已纳管项目目录后自动联动修改 GitHub 仓库名与 `origin`。
- **跨平台零依赖后台守护进程（`codesync daemon`）**：新增 `install` / `uninstall` / `status` /
  `run [--once]` / `flush` 子命令，支持本地停笔防抖静默上传、**锁屏（如 Windows `Win+L`）跳过防抖即时快推**、
  解锁 / 系统休眠唤醒即时拉取追平、GitHub 远端增量轮询，以及冲突 / 超大文件（`>95 MiB`）桌面通知；
  守护模式下默认不自动归档远端仓库（防无人值守误删）。

### Changed

- **手动同步零等待立即启动**：`[sync].countdown_seconds` 默认由 `10` 调整为 `0`（仍打印安全说明，不再默认倒计时等待 10 秒），
  `[publish].skip_confirmation` 默认调整为 `true`，使手动 `codesync sync` 立即触发执行。

### Fixed

- 修复 Windows 10 上 `reserved_names` 扫描名为 `nul`/`con` 等保留设备名的符号链接时误判为普通保留文件的问题。
- 修复 `codesync rename` 后未即时刷新 `known-repos.json`，以及同名新建仓库复用旧名时可能误入归档候选的问题。

## [2.39.0] - 2026-11-04

### Added

- 新机器首次同步：交互终端运行 `codesync sync` 且配置的目录都为空时，直接询问是否从 GitHub
  首次克隆（只认 `y` / `yes` / `是`）；本机留有旧仓库清单时自动按 `--rebaseline` 处理，本轮不归档。
  按 Ctrl+C 直接取消（退出码 130）。`sync --no-publish` 下目录里有未发布项目时不询问。
- 帮助全中文：所有命令和参数都有中文说明，新增 `codesync help [命令|all]`（免配置、不联网）。

### Changed

- **不再接受参数前缀缩写**：`sync --wor 3` 之前会被当成 `--workers 3` 直接执行，现在报
  “无法识别的参数”。脚本里如有缩写参数请改为全称。
- 帮助明确：`pull` 不克隆新仓库，但默认仍会初始化 / 更新已有仓库的子模块；
  `delete --local-only` 不改名、不归档 GitHub 仓库，但删除前仍会自动提交并推送。

## [2.38.0] - 2026-10-26

### Added

- `codesync sync --rebaseline` 可在新机器 / 新盘沿用旧状态时重建本机 baseline：仅从 Known
  移除本地缺失名字，按现有排除规则重新 clone，本轮不归档，保留 tombstone、垃圾箱和删除日志记录。
- 批量缺失保护显示已有数据推测的机器状态、同步根目录和计数；交互终端仅显式输入
  `y` / `yes` / `是` 才重建，其他输入及非交互运行保持退出并提示显式命令。
- 重建允许有效的空根目录，但不绕过路径有效性和 GitHub 列表骤减保护；扫描退化时拒绝重建。

### Fixed

- Windows 上 `nul` 等保留名未跟踪文件不再阻断整个 repo 的 auto-commit：仅在普通暂存失败后
  探测并排除这些路径重试，不增加正常路径的子进程；文件保留原位，提供人工清理命令。
- publish 初始提交排除 Windows 保留名文件；只有此类垃圾的目录不作为发布或项目预检候选，
  发布扫描仍给出提示，无候选时不调用 gh 认证。
- clone 目标是完全空的普通目录时先移除再由 git 新建并 clone（不 clone 进已存在目录）；Windows 保留名垃圾导致的冲突给出精确诊断和
  `\\?\` 清理命令，不自动删除。普通冲突的备份建议改为隐藏目录，避免下轮误发布备份。

## [2.36.1] - 2026-10-25

### Fixed

- 修复 `delete --local-only` 后下次 sync 自动把本地目录从垃圾箱移回的问题：现在保留本机删除意图，
  不再把正常存活的远端误报为“曾被删除的 repo 又出现在 GitHub 上”；普通垃圾箱恢复不受影响。
- 修复本地目录名与 GitHub 名不同（例如 `rename --local-only` 后）时，`delete --local-only` 未摘除
  `Known` 中的 GitHub 名，导致下次 sync 反而 archive 远端；sync 也不再对有 tombstone 的 ID 发起 archive。

## [2.36.0] - 2026-10-24

### Added

- 新增独立于垃圾仓库的跨机删除日志：私有 `<owner>/codesync-journal` 自动创建且不参与同步。
  日志发布后，即使远端 repo 被永久删除，其他机器下次上线仍按 Repository ID 将本地副本移入垃圾箱。
- 本机记录已处理日志，避免重复读取；可推送的 sync 自动补发符合条件的历史 Trash 记录。
  仍 active 的 ID、用户 skip 和退化扫描均受保护；日志不可用不阻断其余同步。

### Safety

- `trash purge` 先确保删除日志条目，再验证远端身份并永久清理；日志不可用时拒绝操作并保留本地垃圾。
- 修复 local-only 垃圾记录 purge 误删仍在使用的远端 repo：现在完全不访问 GitHub 和日志。
- 远端已明确返回 404 时，purge 在确保日志后可继续清理本地；其他身份不确定仍拒绝。
- restore 成功后清理该 ID 的日志；清理失败只警告，其他机器仍受 active ID 门禁保护。

## [2.35.0] - 2026-10-23

### Changed

- `sync`、`pull`、`push` 启动时检查已配置根目录是否存在可同步项目候选；空目录也给出明确提示，
  交互式终端引导修改同步目录、备份配置，并在修复后重新检查。不以当前工作目录替换配置路径。
- 路径存在但不可读取时提前停止；多个有效根目录不要求每个都有项目。发布开启时计入普通非空
  项目目录，排除隐藏/构建/用户排除目录；损坏 `.git` 仍保留给后续仓库诊断。
- 新增 `codesync sync --allow-empty`，供新机器向已存在的空目录首次克隆；不绕过无效路径、
  版本门禁或 GitHub 同步安全规则。非交互运行不会自动改目录。
- 文档说明 `dev-tools` 可留在项目目录内，pip 安装副本及自更新独立于源码仓库位置。

## portablecodex [0.1.2] - 2026-09-11

- 修复 CLI 自升级后 `codexv` 被旧版本常量拦截：以 portable.json 为版本单源，
  对更新的稳定版校验 OpenAI 签名和文件稳定性后，带备份原子更新登记；拒绝降级和无效签名。
- dual launcher 启动和退出时仅清理用户 PATH 中的 portable bin，保留其他工具新增项，
  防止官方安装器把普通 `codex` 指向 V:；下次启动也能恢复异常退出遗留的 PATH。
- Windows 隔离回归覆盖连续升级、登记保留、失败恢复、PATH、CLI 参数/环境和退出码。
  codesync 版本保持 2.34.0。

## portablecodex [0.1.1] - 2026-09-07

- 独立子包修复多 PC 使用 V: 时 `failed to decrypt secrets file`：加密凭据文件本机隔离，
  原凭据归档并按原机器/用户恢复，V: 对话与 memory 不变；codesync 版本保持 2.34.0。
- launcher 增加活跃凭据租约、旧进程/未知链接阻塞及恢复测试，并修复 `-c` 参数透传。

## [2.34.0] - 2026-09-05

### Added

- 非 clean 指引现在只读检查每个 stash 仓库的最新一份备份，直接显示本地时间、来源/说明、
  涉及的文件名与数量；文件清单包含 stash 时一并保存的 untracked 文件。
- 指引会解释为什么 `git status --short --branch` 可以显示工作区 clean 而仓库仍有 stash，
  并区分“内容仍与 HEAD 不同”“已与 HEAD 逐项相同”“无法可靠判断”三种结果。
- 只有最新 stash 的 tracked、index、untracked 内容快照均已存在于当前 `HEAD` 时，才显示
  带完整仓库路径的 `stash drop` 候选命令；执行前还会要求核对稳定的 stash 对象 ID。

### Safety

- stash 诊断固定使用检查开始时捕获的不可变对象 ID，并在结尾复核 `refs/stash` 未变化；
  并发修改、异常提交形态、超时、超量路径或任何 Git 读取失败都降级为“不建议 drop”。
- Codesync 仍不会自动 apply、pop 或 drop stash；新增检查全部是本地只读操作且仅对确有
  stash 的仓库运行。

## [2.33.1] - 2026-09-05

### Fixed

- `codesync sync` 的 auto-clone 若发现目标目录已存在、损坏、归属冲突或 clone 失败，
  publish 阶段会显式排除同一路径；不再把刚刚拒绝覆盖的目录又当成本地孤儿发布，
  也不会出现重复的发布倒计时。
- 严格识别“clone 目标的唯一子目录才是同 owner/name 仓库”的多嵌套布局，输出实际 repo
  和可回退的布局整理命令，不再给出错误的“可作为孤儿发布”建议。

### Safety

- 嵌套识别要求父目录只有一个子项、子项是完整 Git 仓库且 GitHub origin 的 owner/name
  全部匹配；Codesync 只诊断和阻断本轮 clone/publish，不自动移动或删除用户目录。

## [2.33.0] - 2026-09-05

### Changed

- `codesync sync` 现在会按本轮真实执行结果解释最终非 clean 状态：区分
  `[commit].skip`、第三方 pull-only、已尝试但失败和 stash 人工决策边界。
  `sync --status` 仍是纯只读状态与手工指引，不执行针对性处理。
- 完整 sync 中，pull 失败的 repo 不再继续 submodule update 或 push；避免重复认证/网络
  卡死，也避免在没取得远端最新状态时继续推送。
- 无 upstream 但已有 commit 的新分支，在 `origin` 明确存在且本分支没有任何既有
  remote/merge 配置时，首次 push 会显式建立 upstream；部分配置或探测不确定时
  不覆盖用户意图。
- push 阶段的大量“无待推送提交”改为一条汇总，仍保留实际推送与失败的逐 repo 输出。

### Fixed

- Codesync 启动的 Git 命令强制 `GIT_TERMINAL_PROMPT=0` 和 `GCM_INTERACTIVE=Never`；
  HTTPS 凭据缺失现在快速失败，不再弹出 Git Credential Manager 并无人值守等待。
- 需网络传输的 Git clone/fetch/pull/push/submodule/ls-remote 超时时，Windows 按精确 PID
  终止整棵子进程树，POSIX 终止独立 process group；后代不再持有输出 pipe 使 rc 124
  之后继续卡死。
- 成功 clone 的合法空 GitHub repo 会在 `.git` 中记录严格格式的 Codesync 证明，
  不再被误判为中断 clone 残骸；无标记、格式错误或不可读仍按原 fail-closed 协议处理。

### Safety

- 不自动 apply/pop/drop stash，不对第三方仓库 commit/push，不 force-push；
  中断 clone 仍须通过紧邻 TOCTOU 复核并整目录移入可恢复垃圾箱。

## [2.32.1] - 2026-09-05

### Added

- 所有 repo 状态表只要存在非 clean 仓库，末尾都会按真实状态维度输出中文处理指引；不仅覆盖
  `codesync sync --status`，也覆盖完整 `sync`、`pull`、`push` 的最终状态。
- 指引列出受影响仓库的完整路径，并分别解释 modified/untracked/mixed、stash、ahead、behind、
  diverged、附加 no-upstream 和 error 的检查、保留、暂存或同步命令；被 primary label 遮住的
  stash/no-upstream 等附加状态也不会漏报。

### Safety

- 状态指引只渲染已经采集的结果，不增加 Git 探测，也不自动执行 add/commit/stash/pull/push、
  stash drop 或 reset。stash 恢复默认建议 `apply` 而非 `pop`，保留回退副本。

## [2.32.0] - 2026-09-05

### Changed

- `codesync` 回归 Git/代码同步职责；Codex `context` 与 `portable` 命令迁移到同一 `dev-tools` 仓库内
  独立安装、独立版本的 `tools/portablecodex` 包。
- 命令映射为 `codesync context ...` → `portablecodex context ...`，以及
  `codesync portable <action>` → `portablecodex <action>`。现有 V: schema-v1 manifest 和数据原位
  兼容，不需要重新迁移。

## [2.31.1] - 2026-09-05

### Fixed

- 修复生成的 `Start-Codex.ps1` 使用 `$home` 与 PowerShell 只读自动变量 `$HOME`（变量名不区分大小写）
  冲突，导致 `codexv` 启动前立即退出；launcher 现在使用专用的 `$portableHome` 等变量。
- `portable alias --execute` 会按 complete dual registration 中的 Volume GUID 和 CLI 版本刷新 launcher，
  因而升级 codesync 后重复执行同一命令即可修复旧 launcher，无需重新迁移任何数据。

## [2.31.0] - 2026-09-05

### Added

- 新增 `codesync portable alias [--execute]`：在当前 PC 已加入 PATH 的 codesync 命令目录中原子安装
  `codexv.cmd`，从任意项目目录用 `codexv` 启动 V: portable workspace，同时普通 `codex` 继续使用
  本机 C: fallback。命令默认 dry run，可重复执行更新。
- 新增 `codesync portable alias --remove --execute`。只移除带 codesync 管理标记的 shim；已有同名用户
  命令、PATH 中更早的同名命令、错误 Volume GUID、未完成或非 dual migration 均 fail closed。

### Safety

- `codexv` 不把 portable `bin` 或 `CODEX_*` 写入用户环境；它通过独立 Windows PowerShell 子进程调用
  `Start-Codex.ps1`，保留调用目录、参数和退出码，并继续由 launcher 校验 Volume GUID、目录和 CLI。

## [2.30.1] - 2026-09-05

### Fixed

- Windows `LongPathsEnabled=0` 时，portable dual staging 的目录创建和文件复制现在使用
  extended-length path；`V:\CodexPortable\.dual-staging-*` 下达到或超过 260 字符的插件资源不再
  误报 `[WinError 3] 系统找不到指定的路径`。逻辑路径、Volume GUID、manifest 和 fail-closed
  校验保持不变，也不要求修改系统注册表。
- 保留并验证 `dual-stage-pending` 恢复协议：失败的 staging 会在下次无 writer 重试时整体归档到
  `backups\incomplete-dual-stage-*`，随后从当前 C: 权威源重新建立快照，不复用半成品。

## [2.30.0] - 2026-09-04

### Added

- `portable migrate` 默认采用 `dual` workspace：保留每台 PC 的 C: 本机 Codex 作为无 V 盘时的
  fallback，V: 上的主要 memory/对话只通过 `Start-Codex.ps1` 以进程级环境启动；本机临时会话
  不自动回灌 V:，代码仍通过 Git/codesync 收敛。旧的唯一 live-home 行为保留为显式
  `--mode exclusive`。
- 旧 v2.29 迁移停在 `prepared/data-ready/cli-ready` 时可直接转换为 dual：每次恢复都会从当前 C:
  权威源重新建立静止快照，将旧 V: `home/sqlite/bin` 整体移动到带时间戳 backup 后再换入；目录
  切换意图先写 manifest，中断后可判定并续跑。

### Fixed

- portable 调用官方 Windows installer 时强制 `CODEX_NON_INTERACTIVE=1`，不再在安装成功后等待
  `Start Codex now?` 直至 900 秒超时；真正超时现在明确报告秒数，不再伪装成 installer exit 124。
- dual 完成后删除 installer 写入用户 PATH 的 portable bin，并只在用户变量恰好指向 V: 时清除
  `CODEX_HOME/CODEX_SQLITE_HOME/CODEX_INSTALL_DIR`，不会覆盖其他本机配置。
- `status/verify` 识别 dual mode：C: 与 V: home 同时存在是正常状态，持久化的 V: 环境或 PATH
  反而报错；`attach/detach/rollback` 明确拒绝用于不做全局切换的 dual workspace。

## [2.29.2] - 2026-09-04

### Fixed

- `portable migrate --execute` 调用 OpenAI 官方 Windows 安装器时，现在启用 PowerShell 原生下载
  进度显示，可看到传输字节、总量和百分比，不再长时间只停留在 `Downloading Codex CLI`；官方
  安装器的下载源、SHA-256 校验和 fallback 流程保持不变，无法安全启用进度时会 fail closed。

## [2.29.1] - 2026-09-04

### Changed

- `portable migrate` dry run、执行前阻塞检查及 `portable status/verify` 的普通输出现在逐项显示
  Codex/ChatGPT 阻塞进程的 PID、进程名和可执行路径，并给出 `Stop-Process -Id <PID>` 提示；
  不显示可能含敏感参数的完整命令行，也不会自动终止进程。

## [2.29.0] - 2026-09-03

### Added

- 新增与 `sync/context` 隔离的 Windows `codesync portable` 命令族：`status`、`prepare`、
  `migrate`、`verify`、`attach`、`detach` 和 `rollback`。
- `prepare` 使用 Volume GUID 而非盘符登记移动 NVMe，逐行校验并 hash 全部 rollout，记录本机
  SQLite schema/coverage、CLI 来源与版本，然后生成 portable manifest 和 fail-closed
  `Start-Codex.ps1`。
- `migrate --execute` 在所有 Codex/ChatGPT/app-server 退出后才复制数据；使用 staging，按 UUID/hash/
  严格前缀合并 conversation，迁移单一 SQLite 权威源，重写本机 rollout 索引并运行
  `PRAGMA quick_check`，再通过 OpenAI 官方 standalone installer 安装 portable CLI。
- `attach/detach` 按 Windows MachineGuid 为每台 PC 单独保存和恢复用户级 `CODEX_HOME`、
  `CODEX_SQLITE_HOME`、`CODEX_INSTALL_DIR` 与 PATH；整体 rollback 只允许源机器执行。

### Safety

- portable config 强制 `cli_auth_credentials_store = "keyring"`，不迁移 `auth.json`、writer locks、
  sandbox secrets、`.env*` 或临时文件。
- `migrate` 和 `rollback` 默认只显示 dry run，必须显式给出 `--execute`；中间 phase 持久化，可在
  installer 或环境登记失败后安全续跑。rollback 保留 V: portable 数据为证据。
- `verify` 通过临时 SQLite 快照保持只读，并允许已迁移 rollout 后续合法追加，但要求迁移基线仍为
  严格前缀。Windows Store/ChatGPT app 是否继承 portable 环境必须实机验收，未作无依据保证。
- v2.28 `context` conversation transport 和 memory/LLM 合并继续冻结；现有 `sync/context` 参数与行为不变。

## [2.28.0] - 2026-09-03

### Added

- 新增与 Git `sync` 完全分离的 `codesync context status` 和 `codesync context doctor`：前者快速只读盘点
  Codex rollout、Dropbox junction/symlink 和本机 `/resume` 索引，后者逐行校验全部 JSONL 并运行
  SQLite `quick_check`。两者都支持 `--json`、`--sessions-dir` 和 `--transport-root`。
- 扫描器按 session UUID 检测重复与文件名不一致，核对 rollout 与 `threads.rollout_path`，并将
  SQLite/WAL/SHM、锁、认证、`.env*`、key 和 Dropbox 冲突副本视为禁止同步内容。
- 新增独立 `[context]` 配置段，可为每台机器设置 `sessions_dir` 和 `transport_root`；未配置时
  仍可从 `CODEX_HOME` 和现有 junction/symlink 只读自动检测。
- 读取 `thread-writer-locks` 并非阻塞地探测真正被持有的 session lock，为后续“目标 session 级静默
  判定”提供基线；不再把系统中其他 Codex/app-server 进程视为全局阻塞条件。
- SQLite 索引检查通过稳定的临时快照读取 live DB/WAL，避免只读诊断在 `.codex` 内创建或改动
  `-shm` 等 sidecar。

### Safety

- 2.28.0 只实现 D1 诊断，不复制、改写、合并或删除 conversation，也不读取/生成 memory。

## [2.27.0] - 2026-09-03

### Added

- 所有依赖仓库目录的命令现在先检查 `code_roots`：未配置、目录丢失、路径不是目录或不可访问时，
  会在 Git/SSH/GitHub 及任何仓库操作之前停止，不再把配置故障显示成“发现 0 个 repo”的假成功。
- 交互式终端可在启动检查中直接输入新的一个或多个代码目录；确认后原配置会先备份，再原子更新
  `code_roots`，并在旧 `auto_clone.target` 同样失效时一起修正。其他现有配置项保持不变。
- 非交互运行不会自动修改配置，失败时返回退出码 2，并打印配置文件路径和可执行的修复指引；
  `--version`、`--update`、`config-path`、`init` 和帮助仍不受目录检查影响。

## [2.26.2] - 2026-09-03

### Fixed

- non-fast-forward push 的待办现在明确说明尚未执行自动 rebase、仓库保持 push 前状态，不再复用 pull
  冲突路径的“自动 rebase 已回滚”文案。
- loose branch refs 扫描改为 `存在 / 不存在 / 无法读取` 三态；权限或 IO 错误会作为不确定状态
  fail closed，不再把不可读 repo 误判成可自动移动的 incomplete clone。
- 清零全仓 38 个 Ruff 告警，并将 `ruff check .` 加入 Windows、macOS、Ubuntu × Python 3.11–3.13
  的 GitHub Actions 矩阵，防止静态质量回退。

## [2.26.1] - 2026-09-03

### Fixed

- `delete --local-only` 先原子持久化 Repository ID tombstone 与 `Known` 摘名，再移动本地目录，
  最后写完整 Trash 记录；移动失败会在源目录仍存在时回滚保护意图，最终状态写入失败则保留远端保护并
  返回失败，不再误报成功，也不会留下下一轮误归档远端的崩溃窗口。无 Repository ID 的明确 404
  路径和无 GitHub origin 的本地目录同样在移动前持久化 `Known` 摘名。
- GitHub repo 不存在只接受明确的 repository 404；DNS 解析失败、缺少命令、403、TLS、超时及其他
  不确定错误一律归为 `unavailable` 并 fail closed，不再被宽泛的 `could not resolve` / `not found`
  子串误判为远端已删除。
- 本地垃圾箱恢复改为目录 rename 成功后才删除 manifest；rename 或 manifest 清理失败时保持或回滚
  可发现的垃圾箱条目，并拒绝从符号链接或对应 code root 之外恢复。
- held repo 的逐项 GitHub 探测会把本轮剩余秒数传入子进程，使整批 60 秒诊断预算成为硬上限，
  不再允许单个默认 120 秒调用越界。
- macOS ControlPath 测试固定使用短 `/tmp` 基址；Windows known-hosts 重试测试避开零 TTL 的时钟
  舍入边界，恢复 Python 3.11–3.13、Windows/macOS/Ubuntu 全矩阵的确定性。

## [2.26.0] - 2026-08-27

### Added

- `sync` 在状态总览之后聚合“需要你处理的事项”，把 rebase/push 分叉、脏 submodule、clone
  目录冲突、远端消失和残骸恢复命令集中到输出末尾，避免被大量 repo 的滚动日志刷走。
- GitHub active 列表中消失的本地 repo 会按本地 origin 逐个确诊 404、转移/改名、archive 或
  网络/权限异常；超过 20 个时停止逐项 API 探测，所有不确定状态仍保持本地不动。

### Changed

- 同 origin 的未完成 clone 空壳会在紧邻移动前再次复核，原子移入同 code root 的
  `.codesync-trash` 后自动重试 clone；不再永久删除可能含 refs、hooks 或自定义 Git 元数据的目录。
- rebase 冲突回滚后补充 ahead/behind 数量；non-fast-forward push 与脏 gitlink 现在给出可直接执行的
  排查、恢复命令。
- `codesync delete --local-only` 在 GitHub 明确返回 404 时允许无 Repository ID 地移入纯本地垃圾箱，
  同时从 `Known` 摘名，避免可见性恢复后错误归档真实远端；仍不写 tombstone，并报告可检测到的未推送
  提交。普通 delete 和网络/权限不确定仍拒绝执行。
- held repo 逐项确诊增加整批 60 秒预算；分叉诊断按当前 upstream fetch，并明确 hard reset 的干净
  工作区前提；脏 submodule 在整仓恢复到 HEAD 前先 stash 保底。
- 待办去重加入 repo 路径 identity，并移到 `run_sync` finally 打印，异常和安全 guard 不再丢结果。

## [2.25.0] - 2026-08-27

### Added

- 新增 `codesync pull` 和 `codesync push` 两个独立命令。`pull` = 自动 commit + rebase pull；
  `push` = 自动 commit + push。两者都**不** clone、不发布孤儿、不触碰归档路径，都支持
  `--no-commit` / `--workers` / `--local-workers` / `--problems`。要收敛已分叉的仓库仍然用
  `codesync sync`：`push` 不 pull，分叉会被 git 直接拒绝，codesync 永远不会 force push。
- **发布孤儿目录前检查超大文件**：目录里有超过 GitHub 单文件 100 MiB 硬上限的文件时，
  **不创建 repo** 并说明原因。此前 `gh repo create --source=. --push` 会先建远端、设好 origin
  再 push，于是留下一个空 GitHub repo + 没有 upstream 的本地 repo，此后每轮 sync 都失败 ——
  而症状显示为"传输超时"，指向网络而非真正原因。
- `codesync rename <新名> --local-only`：只改本地目录名，GitHub 和 origin 保持不变。
- `codesync delete <名> --local-only`：只把本地目录移入垃圾箱，GitHub repo 保持存活。仍会按
  Repository ID 记录 tombstone（因此仍需只读访问一次 GitHub），否则下次 sync 会重新 clone 回来。

### Changed

- **并发默认值提高**：网络操作在无 SSH 连接复用时从 1 提高到 4，有复用时从 4 提高到 8。
  Windows OpenSSH 不支持 ControlMaster，所以此前 Windows 上**每个仓库都是串行 pull** ——
  按实测 6.6-10.2s 的无复用握手，141 个仓库光握手就要 15-24 分钟。`--workers N` 与
  `[sync].net_workers` 仍可覆盖回旧行为。
- 超时分档从四档改为五档：新增 `T_NET_CLONE=3600s` 专供 `git clone` 与 `gh repo create --push`。
  clone 传的是整个历史而非增量，且被杀掉会留下需要人工清理的半成品目录；死链仍由 300 秒停滞策略
  正常捕获，所以放宽 clone 的墙钟兜底只放过"慢但在推进"的传输。
- `T_NET_LONG` 从 3600 秒收回 900 秒，且 **pull/push 从 `T_NET`（120 秒）移到该档**。此前
  pull/push 在 120 秒超时下运行，而停滞检测窗口是 300 秒 —— 死链在停滞策略开火前就被超时杀掉，
  整层检测在它本该服务的路径上从未生效；同时任何超过约 1.8 MB 的传输每轮必然超时。
- GitHub 443 主机密钥改为**派生优先**（用户 `~/.ssh/known_hosts` 的 `github.com` 条目），缓存降为
  兜底并加 30 天 TTL。此前缓存优先会在 GitHub 轮换 host key 后把过期 key 永久钉死。缓存过期而
  刷新失败时继续供应旧缓存并提示删除路径，绝不因网络错误禁用信任。
- SSH 配置改为按子命令门控：`--version`、`config-path`、`migrate-config`、`--help`、`trash list`
  不再触发 GitHub 主机密钥探测。探测失败写 1 小时负缓存，墙内不再每条命令都付一次超时。

### Fixed

- `git status` 失败的仓库不再显示成灰色 clean，也不再被 `--status --problems` 整行丢弃；
  `--show-stash` 能力探测只缓存确定结论，不再被单个损坏仓库带偏成整轮全红。
- 仓库身份判定改用 `git config --local`：此前"不是仓库"、"半删除残骸"和"仓库没有 origin"
  三者返回完全相同（rc 1、无 stderr），导致 `delete` / `rename` 的 fail-closed 闸门失效。
- 串行重试不再覆盖可操作的失败信息。rebase 冲突且自动回滚失败时，带具体恢复命令的提示会保留到
  最终汇总，而不是被重试路径的"存在未完成的 rebase"覆盖掉。
- `_prepare_control_dir` 先校验 symlink 与属主再 `chmod`，避免对被指向的目录误改权限。
- 测试套件现在跑工作树而非已安装副本（`pythonpath = ["src"]`），Windows 上不再有 13 个夹具报错。

## [2.24.0] - 2026-08-26

### Added

- 新增统一 GitHub remote URL 解析器，精确支持 HTTPS、SSH、SSH 端口、`ssh.github.com:443`
  与 ghproxy 前缀形态，并为跨协议重复 origin 检测生成同一身份键。
- `[sync]` 新增 `stall_bytes_per_sec`（默认 1000）、`stall_seconds`（默认 120）和
  `cleanup_stale_packs`（默认 `true`）；HTTP 使用 Git low-speed 检测，SSH 使用 ServerAlive。
- 扫描可识别 HEAD 已存在但没有 loose/packed 分支 ref 的未完成 clone，并清理超过 24 小时的
  `.git/objects/pack/tmp_pack_*`，保留仍可能在写入的文件。

### Changed

- 仓库身份判定统一读取 `git config --get remote.origin.url` 的原始值，不再读取会应用
  `insteadOf` 的 `git remote get-url`；无 origin 的 rc=1 与超时/启动失败保持严格区分。
- `T_NET_LONG` 从 900 秒提高到 3600 秒，作为大仓库传输的最终兜底；真正停滞由 HTTP low-speed
  与 SSH ServerAlive 在约两分钟内中止，`T_NET` 仍为 120 秒。

### Fixed

- 修复进程级 GitHub SSH-443 改写被身份扫描再次读回后把端口 `443` 当作 owner，导致 SSH 仓库
  对 auto-clone/Known 隐形、重复 clone、跨协议去重失效及 rename 错误降级为本地-only 的问题。
- 消除已在 `Known` 的 HTTPS 仓库改用 SSH 后被误判为本地删除、进而触发 GitHub 归档的风险。

## [2.23.0] - 2026-08-25

### Added

- `[sync].countdown_seconds` 配置同步开始前的安全倒计时；设为 `0` 时保留说明但立即开始。

### Changed

- repo 状态改用 porcelain v2 合并读取分支、上下游、ahead/behind、stash 与工作区状态，
  现代 Git 每个 repo 的状态探测从 5 个子进程降为 2 个；旧 Git 自动回退原路径。
- GitHub 本地 origin 重扫在每次调用内部按 `local_workers` 并行执行，保持归档门禁与确定性归并语义。
- sync 的 owner 推导与重复-origin 检测共享一次并行 origin 扫描，避免同轮重复启动 git。

## [2.22.0] - 2026-08-25

### Added

- `[pull].rebase` 配置（默认 `true`）；可显式退回 v2.20.0 的 `--ff-only` pull 策略。
- pull 前用纯文件系统标记检查未完成的 rebase / merge / cherry-pick / revert，
  包括 `.git` 为相对 gitdir 文件的 worktree 形态。

### Changed

- sync 核心顺序改为“自动 commit → `pull --rebase --autostash` → push”，本地未推送提交
  会重放到远端最新提交之上，多机同步不再因工具自动 commit 必然分叉。

### Fixed

- codesync 自己发起的 rebase 冲突会自动 `rebase --abort` 回滚；既有未完成操作一律跳过，
  绝不自动 abort 用户手工现场。
- autostash 重放工作区时冲突不再误尝试 abort，明确提示用户改动仍保留在 stash。
- 保留本地新分支尚未发布时的“新分支·待推送”良性降级，不计为 pull 失败。

## [2.21.0] - 2026-08-25

### Added

- codesync 自管仅含 `[ssh.github.com]:443` 的 known_hosts 缓存：优先沿用有效缓存，其次从用户已信任的
  明文或 hashed `github.com` 条目派生，最后通过 TLS 校验的 GitHub meta API 获取；不写用户 SSH 文件。
- `[sync]` 新增 `github_known_hosts`、`ssh_multiplex`、`net_workers`、`local_workers` 配置；
  `--local-workers` 可独立覆盖本地元数据扫描并发。
- POSIX GitHub SSH ControlMaster 连接复用，含 PID 隔离的 ControlPath、路径长度保护、预热和清理。

### Changed

- 本地元数据与网络 Git 操作分开调度；复用生效时网络默认 4 workers，否则保持保守的 1 worker，
  本地扫描按 CPU 自动扩展到最多 32 workers。
- known_hosts 与 ControlMaster 统一由一处组装 `GIT_SSH_COMMAND`；保留用户默认 known_hosts 在前，
  尊重用户自定义命令，Windows 仍启用 GitHub 443 known_hosts 但禁用 ControlMaster。

### Fixed

- 修复 v2.19.0 起 URL 改写到 `ssh.github.com:443` 后，非交互子进程无法确认独立 host key，导致所有
  pull/push 报 `Host key verification failed` 的现网问题。
- 跳过 `@revoked` 与 `@cert-authority` 条目，避免把撤销 key 或 CA 语义错误复制成普通 host key。

## [2.20.0] - 2026-08-05

### Added

- 新增统一 `proc.run` 子进程封装与 30/300/120/900 秒四档 timeout；可用
  `CODESYNC_TIMEOUT_SCALE` 为慢网络同比放大，timeout/命令缺失/OS 错误收敛为 124/127/126。
- 新增 AST 防回归测试，禁止未经审查的 raw `subprocess.run/Popen` 和 import 绕过。

### Changed

- 非交互子进程默认关闭 stdin；git hook/凭据助手不能再等待输入挂死，仍保留 hook 校验，不使用
  `--no-verify`。交互式 `gh auth login --web` 继续继承终端且不设 timeout。
- GitHub、本地 Git、publish、rename、fork setup、垃圾箱和前台 updater 操作全部使用分层 timeout；
  clone 仍显示进度，超时半成品不自动删除。

### Fixed

- 修复 delete 前置 push 失败读取不存在的 `OpResult.message` 而抛裸 traceback；现在返回 detail 并
  保持远端、本地原状。
- 修复 tombstone 写入用 Repository ID、读取却按 repo 名比较导致保护恒不生效；同名新 ID 不受旧
  tombstone 污染，垃圾箱前缀 repo 永不自动 clone，所有 restore 入口恢复完整状态。
- GitHub repo list 或本地 origin 扫描超时不再被解释为“远端/本地不存在”；危险动作 fail-closed，
  degraded 扫描禁止归档/本地移动/自动改名且 Known 只增不减。
- GitHub 存在性、origin、commit/staged/reset 等不确定检查不再放行 publish、rename、delete 或
  嵌套 gitlink commit。

## [2.19.1] - 2026-07-22

### Changed

- `codesync sync` 默认使用单 worker，降低短时间内并发建立 Git/SSH 连接的风险；仍可用 `--workers N` 显式调整。
- 写同步开始前显示 SSH 443、ahead-only push 和 worker 数提示，并倒计时 10 秒；期间按 `Ctrl+C` 会在 clone/publish/pull/commit/push 之前安全取消。只读 `sync --status` 不等待。

## [2.19.0] - 2026-07-22

### Security

- codesync 进程内把 GitHub SSH remote 透明改写到 GitHub 官方 `ssh.github.com:443` 端点，避免大量同步连接直连 TCP 22；不修改仓库 remote 或用户 `~/.ssh/config`。

### Changed

- push 阶段先比较当前分支与 upstream，只对真正 ahead 的仓库发起网络 push；有提交但尚无 upstream 的分支仍保留首次 push，空仓库和已同步仓库直接跳过。

## [2.18.1] - 2026-07-10

### Documentation

- 补充 Linux / Rocky 新机器安装提示：Python 3.11、git、GitHub CLI、SSH 登录选择和 SSH key passphrase 建议。

## [2.17.0] - 2026-06-20

### Added

- 仓库垃圾箱协议：GitHub repo 先重命名为 `zz-trash--v1--<时间>--<ID摘要>--<原名>` 再 archive，释放原名称。
- 本地完整目录移动到 `<code_root>/.codesync-trash/`，保留 `.env`、ignored 文件、stash、分支和完整 `.git`。
- 使用 GitHub Repository ID 跨机识别旧仓库；另一台最新版客户端下次 sync 自动执行相同移动。
- `codesync trash list|restore|purge`，恢复同样按 Repository ID 校验，永久清理要求明确确认。
- `known-repos.json` schema/protocol 版本、Repository ID/path baseline、pending archive 和 trash manifest。

### Changed

- `codesync delete` 不再永久删除；远端重命名+archive 与本地移动组成 fail-closed 事务。
- 写能力的 `sync`、`delete`、`trash restore/purge` 每次 fresh 检查版本；无法确认或不是最新版时禁止操作。
- GitHub 列表中“消失”不再等同 archive；只有明确 `isArchived=true` 才触发本地垃圾箱移动。
- 状态文件改为跨进程锁保护、同目录临时文件 + `fsync` + `os.replace` 原子更新。

### Fixed

- 拒绝 `delete ..`、绝对路径和带分隔符名称，封堵 code root 外路径穿越。
- archive 失败或 `--no-push` 不再丢失本地删除意图并错误重新 clone。
- canonical/Repository ID 无法确认时不再继续远端操作。
- `rmtree_repo` 不再吞掉只读重试失败，并验证删除后置条件。
- 损坏 repo、缺失 code root、权限变化和 API 列表异常不再被解释为删除授权。
- 冻结的 V1 `sync.ps1` 禁止旧式本地删除和远端归档，避免旧客户端误解 v2.17 协议。
- 修复长期 CI 隔离问题：测试不再篡改全局 `os.name`，临时 Git repo 明确配置本地提交身份。

## [2.16.0] - 2026-06-12

- 增加 `delete --purge` 和半删除 `.git` 残骸检测。`--purge` 已在 2.17.0 被安全的 `trash purge` 流程取代。

## [2.15.0] - 2026-06-11

- 增加 tombstone、dirty/ahead 删除保护和 GitHub 改名重定向防护。
