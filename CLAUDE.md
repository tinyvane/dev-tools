# CLAUDE.md

Notes for future Claude sessions working on this repo.

## 项目本质

### Private working copies (2.44.0)

- Keep the primary checkout unchanged. `workspace refresh` reads the private layout and may
  populate new links. Existing checkouts require a separate scoped receive after task selection.
- Never include the managed area in generic discovery, publishing, deletion or automatic commits.
  Require a plain owner marker, reciprocal Git links, matching source, immutable registration and
  an authenticated private destination. Keep the legacy sibling format readable.
- A managed tip and its registration are created atomically. A private branch can advance only by
  verified ancestry and an exact lease. Never fall back to an ordinary push or rebase on failure.
  When a private commit also changes the draft, push both refs with independent leases in one atomic
  transaction. Preserve both diverging tips in private storage, even for clean local commits. A read-only
  resume must leave remote refs alone. Guard matching and custom push ranges from the primary checkout. Verify with two clones, separate remotes and a mixed index.

- Bound conflict names for managed worktrees on Windows. Use the full digest of the layout key
  and commit ID for clean forks and the WIP OID for dirty forks. The latter already contains the
  host and branch in the commit. Keep existing conflict refs and ordinary branch naming intact.
- A foreground CLI sync cannot renew receipts in a running daemon. Keep its full sweep deadline.
  When rechecking idle entries, verify the current index, disk, branch, remote and acknowledged
  draft. Never refresh the dashboard timestamp from a foreground proof. Keep test profiles isolated.
- Pre-capture foreground contention leaves the last observation in memory. Export only retry or saving
  while queued. Reuse a receipt with its original age only after a matching fresh capture. Inspection
  and publication failures must still invalidate it.

### Manual flush requests (2.43.1)

- The relay only creates an exclusive, empty, local marker. The live daemon issues a fresh ticket per attempt.
  Never deserialize executable actions, paths or credentials. Treat missing, expired or unmatched receipts as failures.
- Keep the local direct flush path available. Requests to the daemon use shadow mode, preserve the existing version
  and private destination checks, and never publish orphan directories or synchronize loose files.

单一 `dev-tools` 仓库中的两个独立工具：跨平台 Git repo 同步工具 `codesync`，以及 Windows Codex
状态/移动工作区工具 `tools/portablecodex`。**V1 已 frozen，V2 在 main 分支开发中。**

- V1：`sync.ps1` + `config.local.ps1`（PowerShell only），tag `v1.0.0`。含 Docker MySQL 跨机同步。
- V2：`codesync` Python 包通过仓库根目录分发，跨平台且只负责代码；`portablecodex` 是同仓库下
  独立安装、独立版本的子项目。两者不得建立运行时 import 依赖。

## 关键不变量

1. **包名是 `codesync`，命令是 `codesync`，仓库名是 `dev-tools`** — 不要混淆。仓库名是历史遗留（V1 时叫 dev-tools），改名会破坏 V1 release URL，不要动。
2. **配置文件路径**：codesync 使用 `~/.config/codesync/config.toml`；portablecodex 使用
   `~/.config/portablecodex/config.toml`，只读兼容旧 codesync `[context]`。两者不得混写。
3. **写 TOML 字符串永远用 `_toml_str()` 工具函数**（`src/codesync/config.py`），不要手写 `f'"{value}"'`。原因：Windows 路径含 `\U`/`\y` 会被 TOML basic string 当成 escape 炸掉。
4. **subprocess 永远用 list-form**（`subprocess.run(["git", "-C", path, ...])`）。不要用 `shell=True`，不要用 `cmd /c`，不要用 `bash -c`。原因：跨平台、避免 shell injection、避免特殊字符解析。
   非交互调用统一走 `proc.run(list[str], ...)`；它是 list-form 约束的唯一实现点，禁止旁路重写一套。
5. **subprocess 捕获输出永远用 `encoding="utf-8", errors="replace"`，禁用 `text=True`**（v2.13.1
   全量替换）。`text=True` 按 locale 编码解码 —— 中文 Windows 是 GBK，git/gh 输出 UTF-8 路径名
   （中文 repo 名）会被解码成乱码甚至 UnicodeDecodeError。`cli.main()` 开头还把 stdout/stderr
   `reconfigure(encoding="utf-8", errors="replace")` —— 否则 `codesync sync > log.txt` 重定向时
   Python 按 locale 编码写文件，打 `✓▸⚠` 和中文直接 UnicodeEncodeError 崩（GBK Windows /
   POSIX-locale 麒麟都中招）。**别删这两处。**
   `proc.run` 是子进程 UTF-8/replace 的唯一实现点；调用处不要重复传编码，也不要退回 `text=True`。
6. **永久清理垃圾箱目录树永远用 `git_ops.rmtree_repo`，禁用 `shutil.rmtree(ignore_errors=True)`**。
   git 把 pack objects 标只读，Windows 拒删只读文件（WinError 5）——`ignore_errors=True` 会
   **静默留下半删的 repo**（`.git` 还在 → 下轮扫描仍算"存在"）。`rmtree_repo` 清只读位重试
   （3.12+ `onexc`），并先 `chdir` 出待删目录（Windows 不能删 CWD）。正常 `delete`/跨机同步
   只做 rename 到 `.codesync-trash`，只有显式 `trash purge` 使用 rmtree。
7. **`_url_ok` 把证书校验失败当"可达"**。`SSLCertVerificationError` 发生在 TLS 握手**完成后**，
   是可达的证据；GFW 是在握手**中途** reset。麒麟/老 Debian 的 CA 库常过期，按"异常=不可达"
   会让镜像探测和 `--update` 预检全误判。**别把这个分支改回 catch-all False。**
8. **output.py 启动时开 Windows VT**（`_enable_windows_vt`，`SetConsoleMode |0x0004`）。
   经典 conhost（PS 5.1/cmd 默认）不解释 ANSI，没有它颜色码会打成 `←[36m` 垃圾；开不了就
   自动降级纯文本。Windows Terminal 不受影响。
9. **依赖仓库目录的命令必须先通过 `cli._ensure_runtime_config`**。空、丢失、非目录或不可访问的
   `code_roots` 必须在 `_configure_ssh_if_needed` 和任何 repo 操作前 fail closed，不能退回“扫描 0 个
   repo 后成功”。交互修复必须显式输入 `y`，先备份再经 `config.save` 原子写入，并完整保留当前配置
   schema；非交互环境只报错并返回 2。`--version`、`--update`、`config-path`、`init` 和帮助不依赖
   code roots，禁止让它们承担检查或网络开销。
   v2.35.0：始终使用配置的 roots，禁止默认切换到 CWD。`sync`/`pull`/`push` 额外经
   `config.project_root_problems` 做无 Git/无网络的候选检查；全部根目录无候选时进入同一修复向导。
   仅完整 sync 且未 `--no-publish` 时计入可发布非空孤儿，排除隐藏/构建/发布 skip；`.git` marker
   即算候选（包含 worktree 文件和损坏仓库），避免遮蔽后续诊断。修复后必须重检候选；已有但为空的
   问题 root 对应 auto_clone.target 也随修复迁移。`sync --allow-empty` 只豁免候选检查，供首次克隆；
   `sync --rebaseline` 同样只豁免候选检查，供已有旧 Known 的新机器重新克隆；两者均
   不豁免根目录有效性、可读性或版本门禁。无参数仍显示帮助。保留配置备份与其他 schema 设置。
   v2.39.0：交互 `sync`（非 `--status`）在全部问题都是 `config.NO_PROJECTS_REASON`（根目录有效但都无候选）、
   已配 `[auto_clone]`、target 是某个 code_root、`auth.gh_available()`（仅 `shutil.which`）且
   `state.load_state()` 可读时，先由 `cli._first_clone_offer` 显式询问首次克隆（只认 y/yes/是）。
   确认即在预检里把 `args.allow_empty=True`；**Known 非空时同时 `args.rebaseline=True`**，原因见
   rebaseline 一节。拒绝回到 `repair_code_roots`。`pull`/`push` 永不询问克隆，只提示改用 `sync`；
   非交互仍返回 2。`help` 子命令与 `--help` 一样免配置、不联网，在预检之前处理。
   `sync --no-publish` 下候选检查不计未发布普通目录，询问前须用 `include_unpublished=True` 再 scandir
   一次，有候选就不当新机器；复查出现非 NO_PROJECTS 问题（目录变得不可读）同样不询问。
   克隆提示处 Ctrl+C 经 `cli._PreflightCancelled` 让 main 返回 130、不进 repair；EOF 仍算拒绝。
   target 与 root 比较用 `cli._same_path`（都存在时 `os.path.samefile`，覆盖大小写/软链/junction）。
10. **`portablecodex context` 与 Git `sync` 必须保持完全分离**。`context status/doctor` 不经 code-root preflight、
    GitHub 或 SSH，且不写 sessions、`state_*.sqlite` 或配置。禁止内容、UUID 重复、rollout 与 index
    不一致要 fail closed。活跃性以目标 `thread-writer-locks/<session-id>.lock` 及后续的文件稳定窗口判定，
    不得要求全系统所有 Codex/app-server 退出。memory/LLM 阶段在明确解冻前不实现。
11. **`portablecodex` 是同一块移动 NVMe 在多台 Windows PC 间轮换的独立协议**。默认 `dual`：V: 是
    三台 PC 共用的主要 memory/对话，C: home 始终保留为本机 fallback，C: 临时会话不回灌；只有
    `Start-Codex.ps1` 给子进程设置 V: 环境，禁止持久化 portable `CODEX_*` 或 PATH。旧的唯一
    live-home 协议只在显式 `--mode exclusive` 下保留。设备身份使用 Volume GUID，不能只信任盘符；
    整套 CODEX_HOME/SQLite 快照必须等待全部 Codex/ChatGPT/app-server 退出，与第 10 条的单 session
    reconcile 不混淆。conversation 按 UUID/hash/严格前缀合并，SQLite 只能复制一套权威源。
    `auth.json`、`secrets`、locks、sandbox secrets 和 `.env*` 不进入 portable。
    portablecodex 0.1.1：keyring 不等于无文件；CLI 0.153.4 的 `secrets/*.age` 依赖本机 OS 密钥。
    launcher 内嵌 `local_auth.ps1`，保持 CODEX_HOME/keyring namespace 不变，只将 home/secrets
    junction 指向当前用户 LocalApplicationData 下按 Volume GUID + root 散列隔离的目录。
    旧 secrets 整目录归档 backups/legacy-encrypted-secrets；仅原 MachineGuid + source_home
    匹配时恢复缺失的已知 .age，不能覆盖已有凭据，不能删除旧归档。原 keyring 密钥不随盘搬运。
    共享 FileStream 租约持有到 CLI 退出，切换要独占租约并检查旧 V: writer；未知 junction、schema、
    metadata reparse point 或已有冲突归档必须 fail closed。中断后可从已归档/未建链接阶段重试。
    各 PC 应使用 codexv，不直接运行 V: exe（直接运行不会重定位凭据）。PS helper 随 wheel 分发并
    内嵌到 launcher，不能依赖另一台 PC 的 Python 包版本。Windows 原生回归覆盖双 PC 往返与原凭据恢复。
    portablecodex 0.1.2：upgrade.ps1 以 registration 为版本单源；只自动接受更高稳定版本，
    验证 Windows Authenticode OpenAI OpCo, LLC 签名和二进制 SHA-256 稳定性后，独占锁内
    重读登记并 File.Replace 原子写入（带备份）。不重装 CLI、不迁移状态、不关闭活跃会话。
    dual PATH 在启动和 finally 退出时从最新注册表值精确移除 portable bin，保留其余项目；
    异常结束在下次启动自恢复。不可恢复整份旧 PATH 覆盖并发新增项，不得放宽降级/签名失败检查。
    Windows desktop app 是否跟随环境变量必须实测，不能从 CLI/app-server 文档外推。阻塞检查的
    普通输出必须给出 PID、进程名和可执行路径，便于用户确认后手动 `Stop-Process`；不得自动终止
    进程，也不得打印可能携带敏感参数的完整命令行。官方 Windows installer 自己把
    `$ProgressPreference` 设为 `SilentlyContinue`；`_installer_command` 只把这项改成 `Continue` 以
    显示原生下载进度，下载源、SHA-256 校验和 fallback 仍归官方脚本，marker 不匹配必须 fail closed。
    `_install_cli` 必须传 `CODEX_NON_INTERACTIVE=1`，否则末尾 `Start Codex now?` 会等到总超时。
    dual staging 的目标前缀会让原本可读的 C: 文件超过传统 `MAX_PATH`；目录创建与文件复制必须只在
    I/O 边界使用 Windows extended-length path，manifest/注册状态仍保存规范普通路径。不得要求用户
    开启系统级 `LongPathsEnabled`，也不得在失败后复用 `dual-stage-pending` 半成品；先整体归档再重建。
    dual 的日常快捷入口是每台 PC 本地的 `codexv.cmd`，由默认 dry-run 的 `portablecodex alias --execute`
    安装在当前 portablecodex 命令目录。不得把 V: bin 放入 PATH；shim 必须通过独立 Windows PowerShell
    调用 `Start-Codex.ps1`，保留 CWD、参数和退出码。安装、更新和删除只允许 codesync 管理标记文件，
    同名冲突、Volume GUID 不符、未完成或非 dual 状态必须 fail closed。

## 并发 git op 的重试（v2.3.3）

`git_ops.parallel_op` 第一遍并发跑完后，**失败的 op 自动串行重试一次**
（`max_workers=1` + `_RETRY_DELAY_SEC` 暂停）。原因：16 worker 并发 SSH 到 github.com 会被
**间歇限流**，失败连接报 "Repository not found / access rights"，但 repo 其实完全正常
（手动单推秒过）。串行重试清掉这类假失败；真失败（无权限/冲突）重试仍失败 → 才报。
**别去掉重试**，否则正常 repo 会随机报 push 失败。`_short_err` 优先 `fatal:`/`error:` 行，
别退回截最后一行（会截出 "and the repository exists." 这种废话）。

### GitHub SSH 固定走官方 443 + push 前置过滤（v2.19.0）

`cli.main()` 开头调用 `git_transport.configure_github_ssh_over_443()`，通过进程级
`GIT_CONFIG_COUNT/KEY_n/VALUE_n` 注入两条 `url.ssh://git@ssh.github.com:443/.insteadOf`，覆盖
`git@github.com:` 和 `ssh://git@github.com/`。所有 codesync 派生的 git/gh 子进程继承它，GitHub
SSH 因而走官方 `ssh.github.com:443`；**不要改仓库 remote 或用户 `~/.ssh/config`**，作用域必须只在
codesync 进程树内。新增配置必须保留既有 `GIT_CONFIG_*`，且 helper 必须幂等。

**身份判定必须读取 `git config --get remote.origin.url`，绝不能改回 `git remote get-url origin`。**
后者会应用 `insteadOf`，把 codesync 自己注入的 443 改写读回成
`ssh://git@ssh.github.com:443/<owner>/<repo>.git`。v2.19.0-v2.23.0 的旧正则因此把端口 `443`
当 owner：SSH 仓库对 `github_auto` 隐形，`Known` 只剩 HTTPS 仓库，clone 每轮重复失败，rename
还会误降级成只改本地。更危险的是，已在 `Known` 的 HTTPS 仓库一旦迁成 SSH，就会被误判成本地
删除并满足归档条件。原始 URL 读取与统一的精确-host URL 解析是两层独立防线，**别改回去**。

HTTP/SSH 停滞检测同样只注入进程树：`http.lowSpeedLimit=1000` + `http.lowSpeedTime=120`，以及
`GIT_SSH_COMMAND` 的 `ServerAliveInterval=30` / `ServerAliveCountMax=4`。这个阈值低于实测
12-15 KB/s 的慢链路，但能在约两分钟内断开真正不推进的连接；`[sync].stall_bytes_per_sec` /
`stall_seconds` 可调，任一设 0 即关闭。不得写用户 `~/.gitconfig` 或 `~/.ssh/config`。

#### GitHub 443 known_hosts 信任链（v2.21.0）

`ssh.github.com:443` 在 OpenSSH 看来是独立的 `[ssh.github.com]:443` known_hosts 身份，不能复用
`github.com` 这个 host pattern；而 `proc.run` 的 stdin 是 `DEVNULL`，`StrictHostKeyChecking=ask`
无法弹出首次确认。v2.19.0 只做 URL 改写、没配套这条信任材料，会让新装机器和只信任
`github.com` 的老机器全部报 `Host key verification failed`。

`known_hosts.ensure_github_443_known_hosts()` 只维护
`~/.config/codesync/known_hosts`，其中每一行必须以 `[ssh.github.com]:443` 开头。优先级是：

1. **从用户已经信任的 `github.com` 派生**（最优先）：GitHub 的 22/443 端点提供相同 host key
   （已实测逐字节一致）；同时支持明文 host pattern 和 OpenSSH `HashKnownHosts yes` 的
   HMAC-SHA1 hashed pattern。**它必须排在缓存之前**：派生只是一次本地文件读取，却能自愈 ——
   GitHub 若轮换 host key（2023 年发生过），用户更新自己的 `github.com` 条目后下一轮 sync 就跟上；
   缓存优先则会把过期 key 永久钉死，每次 pull 全红且除了手删文件无法恢复。内容没变就不重写文件。
2. **有效缓存**：用户自己都没有 `github.com` 条目时的兜底，此路径**不得联网**。带 30 天
   mtime TTL（`_CACHE_TTL_SEC`）—— 只有"无可派生来源"的用户会走到这里；有 `github.com` 条目的人
   每轮都重新派生并重新打 mtime，永远碰不到 TTL。
3. **GitHub HTTPS meta 兜底**：新机器没有任何 known_hosts 时，从 `https://api.github.com/meta`
   的 `ssh_keys` 取；这里 TLS 证书校验就是信任根，任何网络、解析或证书异常都算失败，绝不能复用
   updater `_url_ok` 那套“证书失败也算可达”的探测语义。**探测失败会写 1 小时负缓存**
   （`known-hosts-probe.json` + `_meta_fetch_allowed()`），否则墙内每条命令都要付一次超时；
   标记损坏/不可读一律当"没有抑制"，绝不能让坏缓存永久关掉一个信任来源。

**v2.24.0 修正：代码曾经是缓存优先，和上面第 1 条自相矛盾**（`git log -S` 显示文档段落和
缓存优先的实现是**同一个提交 `15e9ee2`** 引入的，从出生就打架）。后果正是文档警告的那件事：
GitHub 轮换 host key 后旧 key 被永久钉死，每次 pull 全红，且唯一出路是手删文件 —— 而报错信息
从不提这一点。现已改为派生优先。

**缓存过期但刷新失败时必须继续供应旧缓存**（`source="cached-stale"`，`enabled=True`，reason 里
点名"删掉 `<path>` 重试"）。因为一次**刷新**失败就禁用信任，会把"可能过期但仍能用"变成
"每个 repo 都 Host key verification failed"，严格更糟。**永远不要因为网络错误降级一个正在工作的状态。**

host pattern **只做精确字面匹配，绝不能用 fnmatch/通配符**：用户 known_hosts 里一条 `*` 会匹配上
`github.com`，于是那把 key 被复制成 `[ssh.github.com]:443` 的可信 key —— 而 ssh 只要服务端 key 命中
列表中**任意一条**就放行，等于给持有该 key 的中间人开门。GitHub 的条目永远是字面量，精确匹配零代价。

`@revoked` 条目必须跳过，否则等于把已撤销的 key 重新授信；`@cert-authority` 也必须跳过，因为 CA
条目与普通 host key 的验证语义不同，直接复制会改变含义。三条来源都失败时只提示用户手动
`ssh-keyscan`，绝不设 `StrictHostKeyChecking=no/accept-new`。

`git_transport.configure_ssh_command()` 是 `GIT_SSH_COMMAND` 的唯一组装点：所有平台追加 codesync
known_hosts 与 ServerAlive，POSIX 再按配置追加 ControlMaster。`UserKnownHostsFile` 列表始终保留用户默认的
`~/.ssh/known_hosts` / `known_hosts2` 在前、codesync 文件在最后，因此正常 TOFU 仍写用户默认的第一个
文件。**codesync 永远不写用户的 `~/.ssh/known_hosts` 或 `~/.ssh/config`**；
`[sync] github_known_hosts=false` 可完整退出这套管理。用户自定义 `GIT_SSH_COMMAND` 时三项功能一起降级，
只允许覆盖模块记录的 codesync 自己上一轮生成值，避免参数叠加。

push 前 `_needs_push(repo)` 比较 `@{upstream}..HEAD`：ahead > 0 才真正执行 `git push`，同步仓库
返回 skipped（`无待推送提交`），避免每轮对所有 repo 建立无意义连接；进度只汇总这类
无操作 repo，真实 push/失败仍逐个显示。无 upstream 但 HEAD 存在时，`_push_command`
只在当前分支的 remote/merge 两项都明确未配置、且 `origin` 明确存在时执行
`push --set-upstream origin <branch>`。任何一项已配置、部分配置或探测不确定都退回
普通 push，不覆盖用户意图；unborn 空仓库才跳过。
检测 timeout、git 缺失或无法可靠分类时也必须 fail-open，不能把故障静默成“无需推送”。并发失败
串行重试机制仍保留，只会作用于真正发起过且失败的 push。

所有非 `--status` 的 sync 在 auto-clone/publish 等任何写操作之前调用 `sync._safety_countdown(...)`：
说明 SSH 443、ahead-only push、两档 worker 数和连接复用状态；倒计时由
`[sync].countdown_seconds` 配置（默认 10，0 = 只打印说明不等待）。`Ctrl+C` 返回 130，且必须保证
clone/publish/commit/pull/push 均尚未开始。只读 status 不等待。

### worker 分两档：本地元数据 vs 网络（v2.21.0，取代 v2.19.1 的单一 `default_workers`）

v2.19.1 的 `default_workers()` 固定返回 1 是为了"避免 VPS 短时间并发建立大量 Git/SSH 外连"。
问题在于它是**唯一**的并发旋钮，于是把大量**纯本地、从不联网**的操作一起拖成串行：
`find_duplicate_origins`（每 repo 一次 `config --get remote.origin.url`）、`auto_commit_dirty` 的脏检测
（`status --porcelain`）、`status.print_status`（v2.23.0 前每 repo 5 个 git 调用，且 sync 末尾还要再跑一遍）。
当时实测 122 repo 的 `compute_status`：workers=1 要 2.91s，workers=16 只要 0.72s；Windows 进程创建
慢 5-10 倍，差距更大。**限制 SSH 外连速率是对的，但读取本地 Git config 从来不联网。**

所以拆成两个函数，`default_workers` 已删除：

- `default_local_workers()` → `min(32, cpu*4)`。管 origin 扫描 / 脏检测 / status。I/O bound，可超订。
- `default_net_workers(multiplexed=)` → 复用生效时 8，否则 4。
  管 pull / push / submodule update。

`--workers N` 语义已收窄为**只覆盖 net**，新增 `--local-workers N` 覆盖 local；配置见 `[sync]`
（`net_workers` / `local_workers` / `countdown_seconds` / `ssh_multiplex` /
`github_known_hosts` / `stall_bytes_per_sec` / `stall_seconds` / `cleanup_stale_packs`；非法数值 warn 后
回落默认，绝不因配置写错而拒跑）。
优先级：CLI > 配置 > 代码默认。`delete.py` / `rename.py` 的单 repo 操作显式传 1，**别改**。

### 本地 git 元数据去重（v2.23.0，别改回逐项/重复扫描）

`status.compute_status` 在现代 Git 上每个 repo 只跑两条命令：
`git status --porcelain=v2 --branch --show-stash` 一次给出 branch、upstream、ahead/behind、stash、
tracked dirty 与 untracked，再用 `git log -1` 取最后提交。旧实现分别跑 5 条，且 sync 末尾还会
再做一次完整状态总览，Windows 的进程创建成本会把重复调用成倍放大。porcelain v2 的 `! ` 与 v1
的 `!!` 一样是 ignored，绝不能算 dirty，否则 `label` / `is_clean` 会变。

较老 Git 不认识 `--show-stash` 时会让整条命令失败，不会忽略未知选项。因此原 5-call 路径保留为
`_compute_status_legacy`：进程内首个 repo 探测一次，stderr 命中 `unknown option` / `unrecognized`
就缓存为不支持，后续 repo 直接走 legacy。**别改成每个 repo 都先试再回退**，否则旧 Git 每轮会
平白增加 N 个失败子进程；并发探测必须用锁，但锁只包能力发现，不能把其余 repo 的 status 串行化。

`github_auto._local_repos_by_owner` 的每一次调用内部按 `local_workers` 并发读取 origin，结果仍按原始
root/目录扫描顺序串行归并，保持同名冲突的确定性覆盖语义；任何 timeout、git 缺失或 OS 启动失败
仍聚合为 `degraded=True`。这里**只并行、不跨调用缓存**：四次重扫分别位于垃圾箱移动、自动改名、
clone 等本地状态变化的前后，归档事故史要求每次都重新读取，绝不能拿旧快照喂破坏性判定。

`sync.py` 在 publish 后得到最终顶层 repo 列表时只做一次 `git_ops.scan_origins`，同一映射仅共享给
`my_owners` 与 `find_duplicate_origins`。**不要把它喂给 `github_auto`**（上述归档边界要求重扫），
也不要喂给 `publish.find_orphan_candidates`（它扫描的是非 repo/无 origin 候选，集合与时点都不同）。

`[sync].countdown_seconds` 默认 10，设 0 只跳过 sleep、安全说明仍打印。倒计时的位置仍必须在
clone / publish / commit / pull / push 全部开始之前；不要根据后来才知道的破坏性动作动态后移。

**为什么复用生效时 net 是 8**：见下一节 —— ControlMaster 让 N 个并发 git 共用**一条**
TCP 连接，v2.19.1 担心的"大量外连"在物理上不再发生。

**为什么 v2.25.0 把「没有复用」那一档从 1 提到 4**：v2.19.1 取 1 是为了"避免 VPS 短时间并发
建立大量 Git/SSH 外连"，但这条理由悄悄变成了严重成本 —— **Windows OpenSSH 根本没有 ControlMaster，
所以 `multiplexed` 在那台机器上恒为 False，每个 repo 严格串行 pull**。按本节实测的
6.6-10.2s 无复用握手，141 个 repo 光握手就是 15-24 分钟纯串行，正是"太长就失去意义"的成因。
4 条并发连接算不上"大量外连"（等同于在几个终端里各跑一次 `git fetch`），而 v2.19.1 真正担心的
GitHub 间歇限流（表现为假的 "Repository not found"）**下游已经有 `parallel_op` 的串行重试兜底**，
那个机制就是为这件事写的。要退回旧行为用 `--workers 1` 或 `[sync].net_workers`；
`delete.py` / `rename.py` 的单 repo 操作仍显式传 1。

### GitHub SSH 连接复用 ControlMaster（v2.21.0，`git_transport.configure_ssh_command`）

和 `configure_github_ssh_over_443` 同一哲学：**只设进程级环境变量**（这里是 `GIT_SSH_COMMAND`），
绝不改仓库 remote，绝不碰用户 `~/.ssh/config`。实测本机到 `ssh.github.com:443` 一次握手 6.6-10.2s，
复用后同样的操作降到 2.2-2.6s。

**三条铁律，别破**：

1. **prewarm / close 必须显式带 `-p 443`。** ssh 的 `%C` 是 `%l%h%p%r` 的 SHA1，**含端口**。
   codesync 把 GitHub SSH 全改写到 `ssh://git@ssh.github.com:443/`，所以 git 建的 socket 哈希是
   443 那个（实测 `5a52d096…`）；用默认 22 端口去 prewarm 会建出**另一个** socket（`75a60e97…`），
   git 永远用不到 —— 预热白做、teardown 也关不掉真正的主连接，而且**完全静默**。
   `tests/test_git_transport.py::test_prewarm_and_close_target_the_same_endpoint_git_dials` 锁死这条。
2. **`%C` 展开是 40 位 SHA1 十六进制，不是 32。** 长度预算算错 8 字节就会让路径越过 unix socket
   的 `sun_path` 上限（macOS 104 / Linux 108），而超限时 ssh 不是警告是**每条连接直接失败** ——
   等于整个 sync 全红。所以 `_CONTROL_PATH_MAX_BYTES=90` 的预算按 `_CONTROL_HASH_LEN=40` 估算，
   候选目录逐个试（config_dir/ssh → tmpdir/codesync-ssh → /tmp/codesync-ssh-<uid>，最后这个最短，
   给深 home / 长 TMPDIR 兜底），全都不满足 → **降级成不复用，绝不让 sync 挂掉**。
   注意 pytest 的 `tmp_path` 本身约 110 字符，天然超预算，所以这类测试要用 `short_tmp` fixture。
3. **ControlPath 必须按 PID 隔离**（socket 名是 `<pid>-%C`）。`%C` 只哈希 host/port/user，
   两个并发 codesync 进程会算出**同一条** socket；而 `run_sync` 的 finally 无条件 close ——
   于是一个 `--status`（从不 prewarm）或 Ctrl+C 取消的进程，会把另一个正在 pull/push 的进程
   的主连接直接关掉，表现为随机失败。PID 前缀让每条 socket 只属于一个进程，close 永远安全。
   被杀死的进程留下的 socket 由 `_sweep_stale_sockets` 在配置时清理（只删 PID 已不存在的，
   best-effort 不抛）。
4. **全路径 best-effort 降级。** Windows OpenSSH 不支持 ControlMaster → 直接 disabled；用户已自设
   `GIT_SSH_COMMAND` → 尊重用户，不覆盖；目录建不出或不是我们私有拥有的（`/tmp` 是全局可写，
   必须查 symlink + uid + 0700）→ 换下一个候选。prewarm/close 失败一律吞掉，只退回"各自建连"。

**prewarm 为什么必要**：N 个 git 进程同时启动而主连接尚不存在时会争抢 master 角色，OpenSSH 让
输者退回独立连接，复用效果大打折扣。先串行建一次主连接再开并发。GitHub 对 `-T` 返回 **exit 1**
并打印 "successfully authenticated" —— **exit 1 是成功信号**，别当失败。

**收尾**：`run_sync` 用 try/finally 保证所有返回路径（含 `return 2` 失败和 `return 130` 取消）都调
`close_github_master`，不给 GitHub 留常驻连接。

**预热门禁 `_has_network_work` 只能用便宜的判据**（`auto_clone` 是否配置 + `find_repos` 纯 stat
扫描）。**别把 `publish.find_orphan_candidates` 加回去** —— 它每个目录 spawn 一次
`git config --get`，为了决定"要不要开一条 SSH 连接"而付这个代价，正好抵消掉本次改动的目的。

### 本地新分支还没 push → pull 别报红 ✗（v2.18.0）

sync 是 **commit → pull --rebase --autostash → push**。对一个"本地刚建、上游配好但还没推上去"的分支（典型：codex/
agent 建的 `codex/xxx` 分支，`branch.<x>.remote`+`branch.<x>.merge` 已写但远端无此 ref），
pull 阶段必然报 *"…from the remote, but no such ref was fetched"* → 旧版打红 ✗，纯噪音 ——
紧接着同一次 sync 的 push 就把分支建出来，下次 pull 就 `Already up to date`。

`_run_one` 现在：pull 失败且 stderr 命中 `_PULL_NO_REMOTE_REF_RE`（`no such ref was fetched`
/ `couldn't find remote ref`）**且** `_upstream_missing_on_remote(repo)` 确认上游远端 ref 真不
存在 → 降级成 `OpResult(ok=True, skipped=True, detail="新分支·待推送")`，`_execute_pass` 用灰
色 `·` 而非红 `✗` 显示，summary 计入 OK、不进 retry。

**两条铁律别破**：
1. **必须经 `_upstream_missing_on_remote` 二次确认**（读 `branch.<cur>.merge` → 查
   `refs/remotes/<remote>/<merge-branch>` 在不在），不能只靠 stderr 文案就吞。否则会把"上游被
   删/改名"这类**真**故障一起静默。无上游配置 / detached HEAD → 返回 False，保留红 ✗。
2. **这个 helper 只在 pull 失败路径调**，不在 happy path 跑（141 repo 不会平白多子进程，遵守
   "扫描要快"不变量）。

### rebase 冲突处理协议（v2.22.0，别改回 ff-only）

`git_ops.in_progress_operation(repo)` 只通过 `.git` 目录/文件和 Git 标记文件识别
rebase / merge / cherry-pick / revert，不 spawn 子进程。`_run_one` 必须**先守卫、后 pull**：
已有未完成操作直接报红跳过，不 pull，更不 abort。这条把“用户手工做到一半”与
“codesync 刚发起”分开，是后续自动回滚的授权边界。

`pull --rebase --autostash` 失败后，只有再次检查出 `rebase` 标记时才跑
`git rebase --abort`；因为前置守卫已排除旧现场，这个 rebase 只能是本轮自己发起的。
abort 成功则报“已回滚到同步前状态”；abort 失败必须明确报仓库留在 rebase 中间态，
并给出手动 `git -C <path> rebase --abort` 指令。**永远不自动 abort 前置守卫发现的操作**。
abort 成功后可用 `rev-list --left-right --count @{upstream}...HEAD` 补充 ahead/behind；该本地探测
失败只退回旧文案。两种冲突都必须加入进程级 `followups`，在 sync 最末尾再次给出完整处理命令。

autostash 应用冲突是另一种状态：rebase 本身已结束，没有 rebase 可 abort，用户改动保留在
stash 里。命中 `autostash` + `conflict` 文案时只提示 `git stash list`，**绝不跑
`rebase --abort`**，否则会对一个已结束的 rebase 做错误恢复。v2.18.0 的新分支良性降级仍必须
保留：必须同时命中报错文案并经 `_upstream_missing_on_remote` 二次确认，才能显示灰色 `·`。

V1 用 gita 做并发 pull/push 和状态显示。V2 早期还依赖 gita。**v2.2.0 把 gita 彻底踢了**：
- pull/push：`git_ops.py` 用 ThreadPoolExecutor + 直接 `git` 子进程
- 状态显示：`status.py` 直接调 `git status --porcelain=v2 --branch --show-stash` + `git log`，
  不支持 `--show-stash` 的旧 Git 才回退 `rev-parse / porcelain=v1 / rev-list / stash list / log`；
  用 `unicodedata.east_asian_width` 处理中文宽度对齐，文字标签替代 cryptic 符号

v2.32.1 起，`status.print_status` 是非 clean 中文处理指引的唯一入口。因此只读
`sync --status` 与完整 `sync/pull/push` 的最终扫描必须走同一输出，不要在 CLI 分支里各复制一套。
除下面 v2.34.0 的 stash-only 只读诊断外，指引必须复用已采集的 `RepoStatus`，不得增加 Git 调用
或执行任何修复；按 dirty/untracked、
ahead/behind、stashed、no_upstream、error 等原始维度判断，不能只看有优先级遮挡的 `label`。
`problems_only` 可以隐藏 clean 行，但不能隐藏剩余问题的指引；全部 clean 时不输出指引。stash
恢复只建议 `apply`（保留备份），不得默认建议 `pop/drop`，也不得建议 `reset --hard`。

v2.34.0 起，`_inspect_latest_stash` 只对 `RepoStatus.stashed` 的 repo 并发运行额外本地只读探测。
它必须先捕获 `stash@{0}` 的完整对象 ID，解析标准 stash commit 的两个或三个 parent，再按
worktree、index 和可选 untracked 三个内容树收集路径；比较只看 mode/type/object-ID，不读取或
输出文件内容。只有每个 payload 路径在当前 `HEAD` 中都逐项相同，且结尾复核 `refs/stash` 仍是
开头捕获的 ID，才能显示 `stash drop` **候选**命令。对象变化、非标准 parent 形态、任一命令失败、
超时、超过 500 路径或 Windows 参数长度预算都返回 unknown，禁止建议 drop。输出必须包含
`--include-untracked` 的 show 命令；无论判断结果如何都不得自动 apply/pop/drop。这个例外不得
扩散到非 stash repo、网络探测或普通状态主扫描。

v2.33.0 起，只有完整 `sync/pull/push` 最终扫描才传 `ResolutionContext`，逐 repo 解释
本轮阶段是否失败、是否被 `[commit].skip` 或 third-party pull-only 边界排除。
`sync --status` 绝不传该上下文；它只显示当前状态和通用手工命令，不执行也不承诺处理。

`pyproject.toml` 的 `dependencies` 现在是空数组。**别再加 gita 进来**，没必要。

## gh CLI 是硬依赖（仅当 auto_clone 启用时）

- `auth.ensure_gh_authenticated()`：探测 + 必要时交互调 `gh auth login --web --git-protocol ssh`
- `github_auto._gh_repo_list()` / `_gh_repo_archive()`：repo 列表/归档操作

如果用户没配 `auto_clone`，这些都不会被调到，gh 也就不必要。install 脚本对 gh 缺失只是 warn。
README 里给 Rocky 用户写了手动安装 `gh` 的流程；不要在 install 脚本里自动加 GitHub CLI repo 或
自动装 `gh`，系统包管理和 repo 信任边界留给用户确认。

## archive-on-local-delete 的三条铁律（v2.6.2/v2.20.0，重要）

`github_auto.run(push=True)` 会把"本地删掉的 repo"镜像成"GitHub 上 archive"。判定是
`to_archive = known ∩ active ∩ ¬local`。这套机制曾在一台没 clone 全的 Mac 上**批量误伤**：
许多 repo 被 `gh repo archive`，其他机器随后 push 全报 "repository was archived so it is read-only"。
根因两条，修复也两条，**别回退**：

1. **`known` 只记"本地真实存在过的 repo"，绝不用"GitHub 上所有 active repo"播种。**
   旧代码 `new_known = active_managed.keys() ∪ final_local` —— 一个你这台机器从没 clone 的
   GitHub repo 也会进 `known`，下一次 push 就满足 `known ∩ active ∩ ¬local` 被当成"本地删除"归档。
   现在 `new_known = final_local_managed`（run 结束后本地实际扫到的）。这样
   clone 失败/从没 clone 的 repo 留在 known 外 → 下轮重新 clone（而非归档）；
   而"本来在本地、这次被删"的 repo 上一轮还在 known 里 → 仍能正确触发归档。删除/克隆消歧不变。

2. **批量归档保护 `abort_if_local_missing_pct`（默认 50）**：对称于 `abort_if_shrink_pct`
   （那个防 GitHub 列表骤减），这个防"本地扫描骤少"。若 `to_archive` 占 `known ∩ active`
   的比例 > 阈值，说明大概率 code_roots 配错/盘没挂/扫描炸了，而非真的批量删 → `SystemExit`
   abort，一个都不归档；交互终端可显式选择下述 rebaseline 后继续 clone。
   设 100 关掉（允许有意的批量删）。

3. **本地 origin 扫描退化时封锁破坏性动作**：任一 `config --get remote.origin.url` 超时、git 缺失或
   OS 启动失败，都令本轮进入 degraded 模式：`to_archive=[]`，禁止 `_apply_remote_trash_signals`
   移动本地目录，禁止自动改名迁移；clone 仍可继续。最终 `Known` 必须“已有 known ∪ 本轮实际
   扫到的本地 repo”，只增不减，不能把暂时扫不到的 repo 挤出去。这个门禁是前两条的同族保护，
   防止磁盘/网络盘异常被解释成“用户删了本地 repo”。

**重建本机 baseline（`sync --rebaseline`，v2.37.0）**：在 migrations 之后，只把 Known
收窄为本地扫描仍存在的名字，缺失名字视为从未在本机存在过，按原有 active / skip / fork /
tombstone 规则重新 clone，本轮不归档。重建动作保留 Tombstones / Trash / Repositories /
JournalSeen。收窄后的 Known 与这些名字的 PendingArchives 清除必须在**任何 clone 之前**经
`state.update_state` 原子落盘 —— 否则 clone 中途中断，下一轮普通 sync 读到旧 Known，会把尚未
clone 的名字当成本地删除（比例可能低于阈值）直接归档。clone 失败不进入 Known，下轮重试。first_run 无需重建；degraded 拒绝重建，Known 仍只增不减；GitHub shrink guard 不绕过。
批量缺失保护触发时，仅用已有集合推测是否新机器并显示 roots 和计数，不新增子进程或网络调用。
交互必须显式输入 `y` / `yes` / `是` 才重建，其余输入、EOF、Ctrl+C 均 abort；不提供批量归档
交互选项。非交互保持 abort，提示显式运行 `codesync sync --rebaseline`；未触发 guard 不询问。
面向用户的措辞统一为“新机器首次同步 / 重建本机仓库清单”。v2.39.0 的新机器首次克隆提示在
Known 非空时**必须**隐含 rebaseline：本地全空 + 旧 Known 时缺失比例为 100%，而
`abort_if_local_missing_pct=100` 时 `100 > 100` 不成立、guard 不触发，to_archive 等于全部旧 Known，
倒计时后会批量归档 GitHub（`test_known_rebaseline.py` 的 pct100 对照用例锁住）。单独
`--allow-empty` 在脚本里仍有此风险，语义本次未改。

## subprocess 超时分层（v2.20.0）

所有非交互子进程统一走零 codesync 依赖的 `src/codesync/proc.py::run`。契约：只收
`list[str]`；固定 `encoding="utf-8", errors="replace"`；默认 `stdin=DEVNULL`；超时、命令缺失、
其他 OS 启动错误绝不向上抛，分别返回 rc `124` / `127` / `126`。`capture=True` 捕获输出，
`capture=False` 继承终端（当前用于 clone 进度和少数静默判定）。

五档常量按操作风险选择：`T_QUICK=30s`（本地元数据）、`T_LOCAL=300s`（add/commit 与 hook）、
`T_NET=120s`（单次有界的 gh/git API 调用）、`T_NET_LONG=900s`（**增量传输**：pull / push /
submodule update / 大列表）、`T_NET_CLONE=3600s`（**首次全量传输**：`git clone` 和
`gh repo create --source=. --push`）。

**为什么 clone 单独一档（v2.25.0 实测后加的）**：把 clone 和 pull 放同一档是错的。pull 传的是
增量，clone 传的是**整个历史**，量级差一到两个数量级；而且 pull 被杀掉只是本轮失败，clone 被杀掉
会**留下半成品目录要人工清理**。真正的死链仍由 300s 停滞策略在 clone 上正常捕获（clone 走
`capture=False`，git 拿到真正的 sideband 进度，字节计数是动的），所以放宽 clone 的墙钟兜底只会
放过"慢但在推进"的传输，不会放过死链。
真正的卡死由 HTTP low-speed / SSH ServerAlive 在 300s 内捕获；长 timeout 必须容纳低速大仓库，
不能再承担停滞检测职责。

**`T_NET_LONG` 必须严格大于 `git_transport.DEFAULT_STALL_SECONDS`（300s），否则停滞检测是死代码。**
v2.24.0 之前 pull/push 用的是 `T_NET`（120s），同时踩中两个坑：死链在 300s 停滞策略开火前就被
120s 超时杀掉，整层停滞检测在它本该服务的路径上从未生效；而**活着但慢**的链路只有 120s 传输预算 ——
按注释自述的 12-15 KB/s，任何超过 ~1.8 MB 的仓库每轮必然超时。`T_NET_LONG` 同时从 3600s 收到 900s：
900s 在该速率下约 11-13 MB，而停滞检测仍会提前 3 倍开火；3600s 只对"大到该手动 clone"的仓库有意义，
却把无人值守最坏挂起拖成一小时。`[sync].stall_seconds >= T_NET_LONG` 时 `config.load` 会 warn
（只 warn 不拒跑）。
`update_submodules` 的超时**显式**写 `proc.T_NET_LONG`，不要写成 `_OP_TIMEOUT_SEC * 4` ——
后者在基准值搬到传输档后会静默变成一小时。
`CODESYNC_TIMEOUT_SCALE` 在模块加载时读取一次，用正 float 同比放大五档，给慢网络/GFW/VPS 留余量；
配置文件不能关闭 timeout，否则会重新引入无人值守永久挂起。

v2.33.0 起，`proc.run` 仅对可能派生传输/凭据后代的 Git
clone/fetch/pull/push/ls-remote/submodule 使用独立 process group；Windows timeout 用
`taskkill /PID <精确子 PID> /T /F`，POSIX 用 `killpg`，然后再收集输出。这防止
`git pull -> fetch -> remote-https -> credential-manager` 后代在直接 git 被杀后仍持有 pipe。
普通本地元数据、`gh` 与 pip 仍用已审计的 `subprocess.run` 路径，不要无条件扩大范围。

所有 `argv[0]` 为 git/git.exe 的 Codesync 子进程都覆盖进程级
`GIT_TERMINAL_PROMPT=0` 与 `GCM_INTERACTIVE=Never`；`stdin=DEVNULL` 本身不能阻止 Windows
Git Credential Manager 打开 UI。不要改用户全局环境，不要影响 Codesync 之外的手工 Git。

**总则：超时 = 不确定，绝不等于“不存在 / 干净 / 没有 origin / 没有 repo”。** 会触发 archive、
本地移动、rename、publish/create、commit 的判定必须 fail-closed。唯一刻意的 fail-open 例外是
v2.19.0 `_needs_push`：检测 timeout、git 缺失或无法可靠分类时仍尝试 push，让真实错误保持可见；
`_upstream_missing_on_remote` 超时仍返回 False，保留红 ✗。

`git commit` 不加 `--no-verify`：300s timeout + `stdin=DEVNULL` 让读 stdin 的 hook/凭据助手快速失败，
同时尊重用户的 pre-commit/secret-scan。`[commit] no_verify` 明确标为 P2、故意未做。

**`gh auth login --web` 是唯一交互式 run 例外：绝不能加 timeout，也绝不能走 `proc.run`，必须继承
stdin/stdout/stderr。** `tests/test_timeout_coverage.py` 用 AST 锁住所有 raw `subprocess.run/Popen`
调用，同时拦截 `from subprocess import run/Popen` 绕过形式；另一白名单仅是 updater 的 detached
`Popen`。

**已中毒的 known 文件怎么治**：升级后优先运行 `codesync sync --rebaseline`，剔除未在本地的
Known 名字并重新 clone，保留 Tombstones / Trash / JournalSeen 等状态。只靠升级不重建不够：
归档发生在 run 中途、用旧 known 算 to_archive，晚于结尾的 known 重写；缺失比例又可能低于
guard 阈值，于是会再归档一次。删除 `~/.config/codesync/known-repos.json` 仅为备份并人工核对后
的最后手段：虽会走 first_run，但会丢失 Tombstones / Trash / JournalSeen 和其他状态记录。

## 自更新 (--update) 的平台差异

- **Mac/Linux**：`pip install --upgrade --user git+...` 同步跑，覆盖 in-place，用户看到 pip 输出，结束。
- **Windows**（默认后台）：pip 不能覆盖正在跑的 .exe。要 `subprocess.Popen(... ,
  creationflags=CREATE_NO_WINDOW|CREATE_NEW_PROCESS_GROUP)`，**stdin = DEVNULL，
  stdout/stderr 重定向到 `~/.config/codesync/update.log`**，立即 `sys.exit(0)`。
  没有显式重定向时，子进程拿到悬空的继承 handle，pip 写日志就崩（v2.2.2 修复）。
- **为什么 v2.10.0 把 `DETACHED_PROCESS` 换成 `CREATE_NO_WINDOW`**：`DETACHED_PROCESS` 让 pip
  完全没有 console，于是它派生的每个 console 子进程（git clone / build-isolation pip / 编译 wheel）
  被迫各自开一个新 console 窗口 → 升级时"几个一闪而过的窗口"。`CREATE_NO_WINDOW` 给 pip 一个
  **隐藏的** console，子进程 attach 到它 → 不弹窗。两者都让进程活过 codesync.exe 退出（子进程
  生命周期独立）。**别换回 `DETACHED_PROCESS`**，否则闪窗回来。
- **Windows + `--foreground`**：跳过后台，同步跑 pip，用户实时看输出。
  只在 `codesync.exe` 没被升级或失败排查时用 —— 正常情况会因 .exe 自我覆盖失败

代码在 `src/codesync/updater.py`。任何对 Popen 调用的改动**必须**保留 stdin/stdout/stderr 三个显式
参数；省略任何一个又触发悬空 handle 的老毛病。

### 版本横幅（v2.10.0，`updater.print_version_status`）

每次 `codesync sync`（含 `--status`）开头打印「当前 / 最新」版本小节，落后时黄字提示
`codesync --update`。用 `latest_version()`（12h 缓存、fail-open），拿不到显示「未知」绝不卡。
源码运行（`0.0.0+source`）/ `[update] check=false` 跳过探测。挂在 `sync.py` 顶部、版本门禁之前，
两者共享同一次缓存查询（一次 run 最多探一次网）。**给 run_sync 写测试时记得 stub 掉
`updater.latest_version`，否则碰真网络 / 真 version-check 缓存**（见 `test_sync.py` 的
`_no_version_probe` autouse fixture）。

**v2.17.0 写操作门禁覆盖上面的横幅策略**：横幅和 `--status` 仍可缓存/fail-open，但任何有写能力
的 sync 必须 `latest_version(ttl_hours=0)` fresh 探测，网络失败、解析失败、源码无版本或本机落后
全部 fail-closed。配置不能关闭，CLI 没有 bypass。`delete`、`trash restore/purge` 同样走严格门禁。

**已是最新时别打比当前还旧的号码（v2.10.1）**：只在 `当前 < 最新` 时显示「最新: Y」那行；
`当前 >= 最新`（含本机领先于 12h stale 缓存 / 刚发布）就单行「当前: X（已是最新）」。否则会出现
「当前 2.10.0 / 最新 2.9.0（已是最新）」这种最新比当前还旧的怪显示。

### `--version` 显示是否最新 + `--update` 已最新就跳过（v2.11.0）

- `codesync --version` 不再是 argparse 内置的「打印号码就退」，改成 store_true 在 `main()` 里调
  `print_version_cli()`：打一行 `codesync X（已是最新）` 或 `X —— 有新版 Y，跑 codesync --update`。
- `codesync --update` 在启动 pip 前先查：`当前 >= 最新` 就「已是最新版 X，无需升级」直接 return 0，
  不再无脑后台跑 pip。`--force` 跳过此检查（重装/修复）。
- **这两个都用 fresh 探测（`latest_version(ttl_hours=0)`），不吃 12h 缓存** —— 因为是用户显式动作，
  stale 缓存可能误判「已最新」而漏掉真新版；fresh 探测顺带刷新缓存。sync 横幅仍用缓存（高频、要快）。
- 网络拿不到最新版时 `--update` 仍尝试升级（fail-open，用户都按了就别拦）；源码运行不跳过（重装 main）。
- **测试坑**：`self_update` 现在会先 `latest_version(ttl=0)` → 建 `Path`。faking `os.name='posix'`
  的测试在 Windows 上会触发 pathlib 造 `PosixPath` 失败，所以那种测试要 stub 掉 `latest_version`
  （见 `test_unix_default_is_foreground`）。`test_updater` 的 autouse fixture 默认把
  `_fetch_latest_version` 打桩成 None，保证 update 测试离线。

### 升级前探网络 + 下次运行确认结果（v2.12.0）

为什么 Windows 升级是"后台 + 弹提示就返回"而**做不出实时进度条**：Windows 锁定正在运行的
`.exe`，pip 要覆盖 `codesync.exe` 就必须等当前进程**先退出**。当前进程一旦活着等 pip（显示进度），
就锁着 .exe，pip 替换必失败。两者不可兼得 —— 所以靠"事后确认"而非"实时进度"给确定性。

- **升级前探网络**（`_update_reachable`）：只在 `latest_version(ttl=0)` 拿不到版本号时触发
  （拿到了说明网络通）。github + 镜像全连不上 → 当场 `return 1` 报"网络不通"，**不 spawn 注定
  失败的后台 pip**。`CODESYNC_GH_MIRROR` 设了就信任、不探。
- **下次运行确认**：Windows detached 升级前 `_write_pending(target)` 记下目标版本到
  `~/.config/codesync/update-pending.json`。`cli.main()` **每次启动**先跑 `report_pending_update()`：
  装好的 `__version__ >= target` → "✓ 上次升级完成" 并清标记；< target 且 <10min → "还在后台进行"
  保留标记；< target 且 >10min → "似乎未完成，查日志/重试" 清标记。foreground/unix 路径同步出结果，
  **不写标记**。`--update` 跳过（已最新）也不写。
- **测试坑（重要）**：detached 测试若只 patch `config_dir`/`ensure_config_dir`/`update_log_file`
  但漏了 `update_pending_file`，`_write_pending` 会写进**真实 config 目录**污染。凡走 detached
  路径的测试都要 patch `update_pending_file` → tmp（见 `test_windows_detached_*`）。

### `--user` 何时该传，何时不该传（v2.2.3 起）

`_pip_args()` 内部用 `_in_venv()`（即 `sys.prefix != sys.base_prefix`）判断：
- venv 外（system / pip --user 装的 codesync）→ 传 `--user`，避免要 root
- venv 内（pipx 装的、stdlib venv 装的）→ **不传 `--user`**，否则 pip 直接拒
  ("Can not perform a '--user' install. User site-packages are not visible in this virtualenv")

pipx 把 codesync 装到 `~/.local/share/pipx/venvs/codesync/`，`sys.executable` 是 venv 里的
python，所以这套检测同时覆盖 pipx 和手动 venv。**任何改 `_pip_args()` 的人都得保留这个分支。**

## PEP 668 (externally-managed) 安装路径

macOS Homebrew Python 和近代 Debian/Ubuntu/麒麟系统 Python 都把自己标成 externally-managed
（stdlib 目录里有个 `EXTERNALLY-MANAGED` 文件），让 `pip install --user` 直接报错。

`install.sh` 的做法（v2.6.0 起，**两档**）：
1. 用 `sysconfig.get_path('stdlib')` 找 stdlib 路径，检 `EXTERNALLY-MANAGED` 文件。
2. 不是 externally-managed → 原 `pip install --user` 路径（`add_dir_to_rc` 写 PATH）。
3. 是 externally-managed：
   - 系统已有 **现代 pipx（major ≥ 1）** → `pipx install --force git+...` + `pipx ensurepath`
     （保留这条经过验证的路径，主要覆盖 macOS Homebrew / 近代 Ubuntu）。
   - 否则 → **自管理 venv**（`install_via_venv`）：`$PY -m venv ~/.local/share/codesync/venv`
     → venv 内 `pip install --upgrade pip setuptools wheel` → `pip install <git-spec>`
     → 软链 `~/.local/bin/codesync` → `add_dir_to_rc ~/.local/bin`。

### 为什么 v2.6.0 砍掉了"apt 自动装 pipx"（v2.2.4–2.5.x 的做法）

老逻辑 pipx 缺失时 `sudo apt/dnf/... install pipx`。**麒麟（和老 Debian）apt 里的 pipx 是
0.12.x（2019 年的版本）**：不支持 `pipx install git+URL`（报 `Package cannot be a url`，得用
老式 `--spec` 语法），自带的 pip 也太旧建不了现代 pyproject。所以 apt 装来的 pipx 反而是坑。

**自管理 venv 是更稳的 PEP 668 路径**：venv 是独立环境（不被 EXTERNALLY-MANAGED 标记），
pip 在里面正常跑；我们还在 venv 内先升级 pip/setuptools/wheel，PEP 517 构建不受 base python
老 pip 影响。无需 sudo、无需 pipx。`codesync --update` 也天然兼容 —— venv 里的 codesync
跑起来 `_in_venv()` 为 True，updater 走"venv 内 `pip install --upgrade`"分支，原地升级、软链不变。

**venv 模块缺失**（Debian/Ubuntu/麒麟把 `python3-venv` 拆成单独包）→ `$PY -m venv` 失败，
`install_via_venv` 显式报错 + 提示 `sudo apt install python3-venv`（或 `python3.11-venv`）。
**不替用户 apt 装 venv 包** —— 跟"不替装 python/gh"一致，留给用户一条明确指令。

Rocky 新机器常见是缺 `python3.11` 或 `git`。README 只给 `dnf install -y python3.11 python3.11-pip git`
以及 CRB/EPEL fallback 指令；install.sh 保持只检查并报明确缺口，不自动启用 repo、不自动装系统包。

**判断现代 pipx 用 major 版本**（`${PIPX_VER%%.*} >= 1`），非数字/空 → 当 0（走 venv）。
别改成"只要 pipx 存在就用" —— 那正是 0.12.x 翻车的原因。

**不要往脚本里加 `--break-system-packages`** 当 fallback —— PEP 668 故意把这门留给"我
明白后果"，长期会污染 system Python；自管理 venv 是干净路径。

## GitHub 镜像 / GFW-friendly 安装（v2.6.0）

国内 / GitHub 被墙的网络下，`install.sh`、`install.ps1`、`updater.py` 三处都会把 GitHub
请求改走镜像。**三处逻辑必须保持一致**（改一处记得同步另两处）：

**镜像决策**（`resolve_gh_mirror` / `Resolve-GhMirror` / `_gh_mirror`）：
1. `CODESYNC_GH_MIRROR` 环境变量设了 → 直接用，**不探测**（尾部 `/` 去掉）。
2. 没设 → 探测 `https://github.com/tinyvane/dev-tools` 通不通。通 → 直连。
3. 不通 → 按顺序探 `DEFAULT_MIRRORS`（`ghfast.top` / `gh-proxy.com` / `mirror.ghproxy.com`），
   用第一个通的。都不通 → 退回直连 + 提示设 `CODESYNC_GH_MIRROR`。

**镜像 URL 形态**：`git+<镜像>/https://github.com/tinyvane/dev-tools.git`（ghproxy 风格前缀，
pip 把 `git+` 剥掉后交给 git，git 走镜像 clone）。**别改成 `url.insteadOf` 全局 git 配置** ——
那会污染用户的 `~/.gitconfig`，env-var 重写是 scoped 的。

**PyPI index**：镜像激活时（说明大概率在墙内），pip 构建依赖（setuptools/wheel）从 pypi.org
拉会卡，所以自动把 index 切到清华镜像。`CODESYNC_PIP_INDEX` 覆盖；已设的 `PIP_INDEX_URL` 尊重。
- bash/PS：走 `PIP_INDEX_URL` env var（pip 和 pipx 内部的 pip 都认）。
- updater.py：走 `--index-url` 参数（updater 只用 pip，不用 pipx）。

**探测原语**：reachability 只看 **TLS 能不能握手**（任何 HTTP 状态码都算可达，包括镜像对 HEAD
返回 405）。GFW 对 github 的干扰是在 TLS 层 reset（curl 报 `(35) ssl_error_syscall`），所以
不能只测 TCP connect。bash 用 curl→wget；PS 用 `Invoke-WebRequest -Method Head`；updater 用
`urllib.request.urlopen`（`HTTPError` 也算可达）。`_gh_mirror` 用 `lru_cache` 保证每次 `--update`
最多探一次网。

**bootstrap 的鸡生蛋问题**：那一行 `curl|bash` / `irm|iex` 本身从 `raw.githubusercontent.com`
拉脚本，这个域名常被墙 —— 脚本还没跑起来，没法自愈。所以 README 给国内用户的一行命令用的是
**镜像化的 raw URL**（`https://ghfast.top/https://raw.githubusercontent.com/...`）。脚本一旦跑起来，
后面的 pip clone 由上面的自动探测兜底。

**测试**（`tests/test_updater.py`）：`_isolate_mirror` autouse fixture 把 `_url_ok` 打桩成永远
True（github 可达 → 直连），保证 `_pip_args()` 测试**不碰真网络**。镜像分支的测试显式 patch
`_url_ok` 或设 env，并 `_gh_mirror.cache_clear()`。**加新 updater 测试时记得保持网络隔离。**

## install.sh 写中文标点的坑（v2.2.5 教训）

## install.sh 写中文标点的坑（v2.2.5 教训）

macOS 自带 bash 是 3.2.57（Apple 因 GPL v3 不升级）。`set -euo pipefail` + `$var<UTF-8>`
组合在 3.2 下会 misparse：bash 3.2 把 UTF-8 lead byte 误当成变量名字符，触发 unbound
variable。

**铁律**：install.sh 里变量名后**紧跟非 ASCII 字符**（中文标点、中文字、emoji）时
必须用 `${var}` 大括号。变量后跟空格、ASCII 标点不需要：

```bash
detail "$var 后面有空格"        # 安全
detail "${var}。后面是中文标点"   # 必须大括号
detail "${var}中文紧跟"           # 必须大括号
```

CI 矩阵跑 Ubuntu/macOS/Windows，但 macOS runner 通常装的是 bash 5.x（Homebrew），跟用户
真实环境（system /bin/bash 3.2）不一样，所以 CI 测不出这个。修这类问题靠真实 Mac 跑过。

## First-run wizard（v2.2.6 起，v2.2.7 改进）

`codesync sync` 在两种情况下自动 invoke `wizard.run_first_run_wizard()`：

1. `config.toml` 不存在
2. `config.toml` 存在但跟 `CONFIG_TEMPLATE` byte-for-byte 一致（即 v2.2.5-era
   "已生成空模板请编辑" 的残留，用户从未编辑）—— 见 `is_template_unedited()`

任何用户编辑（哪怕添加一个空格或注释）都让 `is_template_unedited()` 返回 False，
wizard 不再去碰它 —— 用户有意识编辑的配置不会被自动覆盖。

wizard 触发后如果还是 bail（gh 没装 / 用户拒绝 / username 拿不到），sync 入口
显式 `return 1` 并打印「跑 codesync init 或手动编辑」的指令。**不再** silently
继续跑 sync against 空配置（v2.2.6 的隐患 —— 装出来个无声的"什么都不做"）。

`codesync init` 子命令也跑同一个 wizard，给"想重置配置"的场景。

- 检 gh 装、调 `ensure_gh_authenticated()`、`gh api user --jq .login` 拿 owner
- 默认值：`code_roots = ["~/SyncRepos"]`，`auto_clone.owner = <gh-login>`，
  `auto_clone.target = ~/SyncRepos`
- 默认是 Y（直接回车 = Yes；EOF / piped stdin 也算 Y —— 自动化场景兜底）

`codesync init` 子命令也跑同一个 wizard，给"想重置配置但不想立刻 sync"用。

### 何时 fall back 到旧的「写模板让用户编辑」路径

wizard 返回 False 的情况：
- gh CLI 未装 → 让用户先装 gh
- `ensure_gh_authenticated()` 失败（用户取消了浏览器登录、token 出错）
- `gh api user` 拿不到 login（网络问题）
- 用户显式输 n / no

False 时 `codesync sync` 继续往下跑 → `config.load()` 看到 config 还是不存在 →
走老逻辑写空模板 + 提示编辑（v2.2.5 之前的行为）。这是有意保留的 escape hatch，
gh-free 工作流仍能用。

### 不在 wizard 里做的事

- 不让用户选 code_roots 路径（默认 ~/SyncRepos 跨平台一致，想要别的改 TOML）
- 不让用户多选 owner（一台机器一个 codesync owner 是常态；多 owner 改 TOML）

## `codesync sync` 默认做一切（v2.3.0 起，v2.4.0 加 auto-commit）

sync 不再是"只 pull"。默认流程：auto_clone → publish orphans →
**auto-commit 脏 repo** → `pull --rebase --autostash` → submodule update → push → 状态。
**push 和 auto-commit 都是默认开的**。

v2.33.0 起，这是按 repo 的依赖链：某 repo pull 失败后，必须从本轮 submodule
update 和 push 目标中剔除；既避免对同一凭据/网络故障重试卡死，也避免在未获得
远端最新状态时继续 push。其他 pull 成功 repo 继续正常同步，整体仍因 failed pull 返回 2。

opt-out：
- `--no-push`：不推送，其他同步阶段照常
- `--no-publish`：跳过 orphan 自动发布
- `--no-commit`：跳过自动提交脏 repo
- `--push`：保留但已是 no-op（向后兼容老脚本/肌肉记忆）
- `--status`：只读报告，跳过所有写操作（含 publish/commit）

### `codesync pull` / `codesync push`（v2.25.0）

两者都是 **`run_sync` 的预设**（`sync.run_pull` / `sync.run_push`），不是第二条流水线。
**别把它们改成独立实现** —— repo 发现、嵌套/嵌入式 repo 分流、残骸报告、写操作版本门禁、
安全倒计时、SSH master 生命周期全都在 `run_sync` 里，复制一份必然漂移。新增了两个内部开关
`no_pull` / `no_clone`。

- `run_pull` = `no_push + no_publish + no_clone`。**仍然跑 auto-commit**：整条顺序
  （commit → rebase pull → push）的理由就是让用户改动先进 Git 再动历史，`--autostash` 只是兜底。
- `run_push` = `no_pull + no_publish + no_clone`。**必须保留 auto-commit**，否则脏 repo 无可推送、
  命令静默无效。不 pull 意味着已分叉的仓库会被 git 拒绝 —— 这是有意的，`sync` 才是收敛分叉的命令。
  **绝不加 force push，绝不加第三种合并策略。** non-fast-forward push 可以复用分叉排查命令，但待办
  状态必须明确“尚未执行自动 rebase、保持 push 前状态”；只有实际 pull/rebase 冲突并成功 abort 的
  路径才能说“自动 rebase 已回滚”。
- `no_clone` 同时挡掉 `github_auto.run()`，因此这两个命令**永远不可能触发归档路径**。这是安全属性，
  不只是性能取舍。
- `no_pull` 时**必须跳过 `update_submodules`**：没有新的父提交，就没有要 checkout 的 submodule SHA，
  而照跑会在 push-only 的运行中移动 submodule 工作区。
- 反过来，`pull` 的 `no_clone` 只挡顶层 auto-clone：默认 `submodule update --init --recursive`
  仍会克隆未初始化的子模块。帮助文案只能承诺“不克隆新仓库”，不能写“不会克隆任何仓库”。
- 两者都在 `cli._SSH_COMMANDS` 里（要联网）。

### auto-commit（v2.4.0，`git_ops.auto_commit_dirty`）
脏 repo（`git status --porcelain` 非空）在 pull 之前自动 `git add -A` + commit
（message `chore: auto-commit <ts>`）。clean repo 跳过（不产生空 commit）。
**位置必须在 pull 之前**：用户工作先进 Git，历史操作失败也能从 reflog 找回；随后
rebase 把未推送的本地 commit 重放到远端最新之上，这才真正实现“避免多机无谓分叉”。
旧 pull-first 只在本地尚无 commit 时成立；各机自动 commit 后依然会 diverge，`--ff-only` 永远无法收敛。
`[commit]` 配置：`enabled`（默认 True）、`skip`（默认 `["dev-tools"]`）。
**dev-tools 默认 skip**：它是 codesync 源码 repo，历史是 curated/tagged 的，不该被垃圾提交污染。
改这块时保留"commit→rebase pull→push"顺序和 skip 默认。`[pull].rebase=false`
只是退回 v2.20.0 `--ff-only` 的逃生口，不要再加 merge / force-push 第三种策略。

### Windows 保留名文件（v2.38.0）

Windows 上 Git Bash/MSYS 执行 `cmd 2>nul` 会误建字面名为 `nul` 的文件。用户 PC 实测
Git for Windows 的 `git add -A` 报 `short read while indexing nul`、
`nul: failed to insert into database`、`unable to index file 'nul'`，最终
`fatal: adding files failed`（exit 128），整次暂存失败，真实改动也无法提交。

- 保留名分类与目录扫描集中在 stdlib-only 的 `reserved_names.py`；调用方必须用模块属性
  `reserved_names.applies()` 门禁，只在 Windows 启用，纯分类/扫描函数自身不看平台。
- auto-commit 保留一次普通 `git add -A` 的 happy path，**不新增 happy path 子进程**。
  仅 add 失败后读取一次 `status --porcelain=v1 -z --untracked-files=all`，只排除未跟踪且
  任一路径分量为保留名的路径，用 literal exclude pathspec 重试一次；没有命中或重试失败
  则保持原有失败处理。rename 的第二个 NUL 字段不能误作未跟踪记录。
- publish 的初始提交排除扫描到的保留名文件/目录；已有提交的候选不额外处理。仅含保留名
  的无 `.git` 目录不算发布或 preflight 候选，publish 仍给人工待办，且没有候选时不认证 gh。
  提示与候选共用隐藏目录、构建目录、skip、exclude_paths 过滤；空子目录不算项目内容。
- clone 目标是完全为空的普通目录（非 symlink/junction/reparse point）且无 origin/损坏指纹时，
  先 `rmdir`（非空则原子失败、回到冲突路径）再让 git 自建目录 clone。**绝不 clone 进已存在的目录**：
  clone 失败时 git 会清空预先存在的目标，连传输期间被写入的用户文件一起删掉；只有保留名垃圾时说明通常是 bash
  的 `>nul` 误建，阻止本轮 publish，只生成 `reserved-name` 待办。原有 husk、
  incomplete-clone、same_origin 与 nested-layout 语义不变。
- 所有保留名处理**永不自动删除用户文件**，只给 `Remove-Item -LiteralPath` 的 `\\?\`
  扩展路径命令（UNC 转为 `\\?\UNC\`），每目录最多列 10 条，超出注明总数，再提示 sync。
  扫描不进入 `.git` 或保留名目录；symlink 与 Windows junction（`lstat` 仍报 S_IFDIR，只能靠
  `st_file_attributes` 的 REPARSE_POINT 识别）一律当普通内容、不深入、不判为保留名，扫描根本身
  是链接时不扫描；权限错误时 only_reserved 返回 False。PowerShell 双引号字面量里除 `` ` `` 和 `$`
  外，`"` 与排版引号 `“ ” „` 都会闭合字符串，必须全部用反引号转义，否则路径可注入第二条命令。
- 跨平台的普通 clone 冲突备份建议改为隐藏的 `.项目名-local`，避免下一轮把备份误当孤儿
  发布；已有 `.layout-backup` 布局恢复命令保持不变。空目录直接 clone 同样跨平台生效。

### publish orphans（`src/codesync/publish.py`）

扫 `code_roots/*`，把"本地有但 GitHub 没有"的目录推上去（auto_clone 的反向）：
- 无 `.git/` 的非空目录 → init + commit + `gh repo create --private --source=. --push`
- 有 `.git/` 无 origin → 同上跳过 init/commit
- 跳过：空目录、隐藏目录、`NEVER_PUBLISH_NAMES`（node_modules 等）、`[publish] skip` 名单、
  GitHub 已存在同名

安全：候选列表 + 5 秒倒计时（`[publish] skip_confirmation = true` 可关）。每个候选失败独立
（撞名 / push reject）只 warn，不中断其他。

**auto-clone / publish 跨阶段排除（v2.33.1）**：完整 `sync` 中，`github_auto.run` 必须把
目标目录冲突、损坏、移动失败和 clone 失败的目标路径写入 `blocked_publish_paths`，并由
`sync._run_sync` 原样传给 `publish_orphans(exclude_paths=...)`。前一阶段刚拒绝覆盖的路径，
后一阶段绝不能换个标签又 init/publish。成功 clone 不进入排除集。`sync --status` 仍不调用
这两个写阶段。目标目录唯一子项是完整 Git repo，且其 GitHub origin owner/name 完全匹配时，
可诊断为“多嵌套一层”；只给出可回退命令，**不得自动移动泛化用户目录**。多子项、损坏、
origin 不可解析或不匹配一律回到普通冲突并保持原位。

**改 `publish_one` / `find_orphan_candidates` 时注意**：空目录判断、artifact 黑名单、
GitHub 存在性检查、**超大文件检查**这四个 guard 是防误建 repo 的，别拆。

**超大文件必须在建 repo 之前查（v2.25.0，真实事故）**：`gh repo create --source=. --push`
**先建远端 repo 并设好 origin，再 push**。所以目录里只要有一个超过 GitHub **单文件 100 MiB 硬上限**
的文件，就会留下：一个空的 GitHub repo + 一个指向它的本地 repo + **没有 upstream** —— 此后
**每一轮 sync 的 pull 和 push 都失败**。更糟的是用户看到的症状是**传输超时**，指向网络，
而真正原因是 100 MiB 限制，靠调大 timeout 永远修不好。
实测触发：一个 8.1 GB 的 `.mp4` 目录，最大单文件 1.4 GB。
`_oversized_files` 跳过 `.git`（pack 文件合法地可能超过 100 MB，它们不作为 blob 上传）。

**默认 .gitignore（v2.3.1）**：孤儿目录 publish、需要建初始 commit 时，若没 `.gitignore`
就写 `DEFAULT_GITIGNORE`（`.env`/`*.pem`/`id_rsa`/`credentials.*` 等敏感扩展名 + negation 放行
`.env.example`）。**已有 .gitignore 绝不覆盖**。这是"减少误提交"不是"消灭"——
不在列表里的自定义敏感文件名仍会漏。用户知道并接受（拒绝了 fail-closed 全扫方案）。

**按 has_commits 而非 has_git 分流（v2.3.2，重要）**：`publish_one` 必须按"有没有 commit"
决定流程，不能按"有没有 .git"。`git init` 过但 0 commit 的目录（有 .git 但 HEAD 不存在）需要
跟裸目录一样走 add+commit，否则 `gh repo create --source=. --push` 会因无 commit 半残。
`OrphanCandidate.has_commits` 由 `find_orphan_candidates` 用 `_has_commits()` 算出。
**改 publish_one 时别退回到按 has_git 判断**。

## 嵌套 repo / submodule 递归同步（v2.8.0，`git_ops.find_nested_repos`）

`sync` 默认递归进每个顶层 repo，同步其内部的嵌套 git repo。`[submodules] recurse`
（默认 True）可关。两类，**判定靠父 repo 的 `.gitmodules`**：

1. **嵌入式 repo**（嵌套 `.git`，**没**在父 `.gitmodules` 里注册）—— 当成独立 repo，
   用各自 origin 走完整 commit/rebase-pull/push。**第三方的（origin owner ≠ 你的）只 pull 不 push**
   （`NestedRepo.pushable`），避免每次报一条注定失败的 push。
2. **真 submodule**（在 `.gitmodules` 里）—— pull 后跑 `git submodule update --init --recursive`
   checkout 记录的 commit。`submodule_parents` = 有 `.gitmodules` 的顶层 repo。

**owner 判定**（`my_owners`）：有 `auto_clone.owner` 就用它；否则从所有顶层 repo 的 origin
推导。`_origin_owner` 使用统一 remote 解析器并精确校验 `github.com` / `ssh.github.com` host，
ghproxy 镜像前缀（`https://ghfast.top/https://github.com/aiming-lab/...`）也会取内层真实 owner。

**最关键的不变量 —— 外层 repo 的 gitlink 排除（`exclude_map`，别删）**：嵌套 repo 被独立
同步后，一旦它产生新 commit，外层 repo 会看到 gitlink 指针变了（` M inner`）。若外层
`git add -A` 把这个移动的指针也提交了，就把一个 commit SHA **焊死进外层** —— 但嵌入式 repo
没 `.gitmodules` 能解析它，**另一台机器 sync 时外层永远脏/冲突**。所以 `auto_commit_dirty`
收到 `exclude_map`（outer path → 嵌套相对路径集合），`git add -A` 后对这些路径
`git reset -q --` 撤销暂存，外层永不提交嵌套指针。`sync.py` 里 `exclude_map` 由
`embedded` 的 `(outer, rel)` 构建。

**各阶段 repo 列表分流**（`sync.py`）：
- pull = 顶层 + **所有**嵌入式（第三方也 pull）
- commit/push = 顶层 + **可 push 的**嵌入式（第三方 pull-only 不 commit 不 push）
- submodule update = 单独跑 `submodule_parents`
- 状态总览 = pull 列表（嵌入式也显示，可见性）

**故意不做**：
- 不递归进 `_NESTED_SKIP_DIRS`（node_modules/vendor/.venv/dist/... 这些会藏几百个 vendored
  `.git`，扫描会爬死）和隐藏目录。深度上限 `_NESTED_MAX_DEPTH=3`，不追嵌套里的嵌套。
- 不对外层用 `git push --recurse-submodules=on-demand` —— 第三方 submodule 没权限会噪音。
- 不自动把外层的 gitlink `git rm --cached` 转成纯独立 repo（那是改外层内容，要用户主动）。
  代价：嵌入式 repo 产生新 commit 后，外层会一直显示 ` M inner` 脏（cosmetic，已 exclude 不提交）。

## 两个"把静默状态显性化"的提示（v2.14.0）

1. **缺 [auto_clone] 提示**（`sync.py` 第 2 步 elif）：config 没配 `[auto_clone]` 时 sync 打一行
   暗色提示（detail 不是 warn，别对有意 gh-free 的用户唠叨）。背景：主力 PC 的 config 是 V1
   `migrate-config` 迁出来的，只有 code_roots —— auto_clone 静默缺失数月，每次 sync 都"成功"，
   直到别的机器新建的 repo 一直不出现才暴露（2026-06-11）。--status 不打。
2. **重复 origin 检测**（`git_ops.find_duplicate_origins`）：2+ 个顶层目录的 origin 指向同一
   remote → 黄字列出（同一 repo 克隆了多份：旧日期前缀目录 + canonical 目录那类）。
   `_normalize_origin` 把 ssh / https / ghproxy 前缀统一成 `github.com/owner/name`（lowercase）。
   **只查顶层**（嵌入式 repo 和外层同 origin 是另一类已知形态，查了会天天误报）；**只报告，
   绝不自动删/修**（用户决定留哪份）。两种模式（sync / --status）都跑，~135 repo 并行查 origin
   约 1-2s。

Fork repo 需要俩 remote：`origin`（你的 fork）和 `upstream`（原 repo）。auto_clone
只配 origin；upstream 由 `fork_setup` 模块管。

**两条触发路径**：
1. **自动**：`auto_clone.run()` clone 完一个 fork 后，立刻调 `add_upstream_for_fork()`
2. **手动 backfill**：`codesync fork-setup` 子命令，扫所有本地 repo、识别 fork、补 upstream

**判断"是否是 fork"的来源**：`gh repo list <owner> --fork --json name` 一次拿全。auto_clone
里 `all_forks` 集合包含所有 fork 名（独立于 `include_forks` 的过滤逻辑）。

**拿 parent URL**：`gh api repos/<owner>/<name> --jq .parent.ssh_url`，per-fork 一次调用。
gh's --jq 在 parent 缺失时打印字面 "null"，`_gh_get_parent_url` 显式判空。

**故意不做**：
- 不在 `codesync sync` 里自动 invoke fork-setup —— sync 应该快，gh api per-fork 会拖慢
- 不支持非 GitHub fork（gh 是硬依赖）
- 不重写 origin URL 格式（用户配的是 https 就是 https，gh 给的 ssh 就是 ssh）

## Repo 改名（v2.5.0，`src/codesync/rename.py`）

给 repo 改名，本地目录 + GitHub remote 一起改，并让**其他机器在 sync 时自动跟着改**。

### 主动改名：`codesync rename`
- 双形态：`rename <新名>`（在 repo 目录里跑，old = 当前目录名）/ `rename <旧名> <新名>`
  （任意位置跑，去 `code_roots` 找 old；多个 root 撞名 → 报错让用户 cd 进去）
- **按 origin 分三档**（关键，别合并）：
  1. `github.com` → 全套：`gh repo rename` + 本地 mv + `git remote set-url`
  2. 非 GitHub（gitlab 等）→ **拒绝碰 remote**，降级成只改本地目录名
  3. 无 origin / 无 .git（孤儿）→ 只改本地目录名
- **执行顺序铁律**：脏/未 push → 5 秒倒计时(Ctrl+C 取消)后 auto-commit + push →
  `gh repo rename` → 本地 mv → `set-url`。GitHub rename 放最前(唯一会真失败的步骤，
  撞名/无权限)，失败就 abort、本地一概不动。后两步几乎不失败。
- **Windows 坑**：1 参形态在 repo 目录里跑，Windows 不能 rename 进程 CWD 所在的目录
  （句柄占用）。`_move_dir` 先 `os.chdir` 到父目录再 rename。改这函数别去掉这段。
- guard：新名非法/同名/GitHub 已存在同名/本地目标目录已存在 → 全部拒绝。

### 被动迁移：B 机 sync 时自动跟改（`detect_and_migrate`）
挂在 `github_auto.run()` 里，**必须跑在 to_clone/to_rm_local 计算之前**。原因：A 把
`foo`→`bar` 后，B 看到的是"foo 从 GitHub 列表消失、bar 是新的" —— 朴素逻辑会
**删本地 foo + 重 clone bar**（丢 B 上未提交改动）。先迁移(mv + set-url)再 re-scan，
repo 就显得 in-sync，删/clone 都不触发。

- 检测**白嫖 auto_clone 已经拉的 `gh repo list`**：本地 repo 的 origin 名不在 active 集
  → 可疑 → 补一次 `gh api repos/<owner>/<旧名> --jq .name`（走 GitHub 301 重定向解析新名）。
  **正常情况额外 api = 0 次**（所有名都命中 active），只对 mismatch 触发，所以不违反
  "sync 要快、别 per-repo gh api" 的不变量。
- 分流：解析出新名且在 active 集 → 改名迁移；404 → repo 真删了，不管；解析出的名不在
  active 集 → 不猜，跳过。
- 目录只在"目录名 == 旧 repo 名"（clone/publish 约定）时才 mv；否则只更新 origin。
- 迁移结果在 sync 末尾用黄色高亮 banner 再打一遍（`sync.py` 的 `migrations`），避免在
  长 sync 里被刷走。
- `[rename] auto_migrate`（默认 True）可关。`github_auto.run` 返回 `list[(old,new)]`。

### 跟着改 Claude 对话目录（v2.5.1）
Claude Code 把每个 repo 的对话 transcript 存在 `~/.claude/projects/<目录名>/`，目录名是
repo **绝对路径**把 `: / \` 全换成 `-`（`_claude_project_dirname`，
`C:\Users\me\SyncRepos\foo` → `C--Users-me-SyncRepos-foo`）。repo 一改路径，这目录名就对不上，
Claude 当成新空 project，历史失联。所以**任何一次本地目录物理移动**都跟着幂等改这个对话目录。

- 绑定点：`rename_repo` 三档（github/非 github/孤儿，只要本地目录动了）+ `detect_and_migrate`
  里**真 mv 了工作目录**那一支（只更 origin 没动目录的不碰）。
- **幂等**（`_rename_claude_project`）：源在、目标不在 → 改；目标已在 → 跳过；源不在 → 跳过。
  大小写不敏感匹配实际目录名（`_find_ci`，Windows 大小写不敏感 + transcript 名大小写敏感）。
- **为什么幂等是对的**：用户常把 `~/.claude/projects` 做成 junction 指向 Dropbox（**共享存储**），
  一台机器改名 Dropbox 会传播到其他机器。幂等保证"另一台 sync 时目标已存在 → 跳过"，
  也兜底 Dropbox 还没传到时本机补一刀，最终收敛。
- **best-effort**：`_rename_claude_project` 绝不抛异常 —— 对话目录改名失败不能拖垮 repo 改名本身。
- **故意不动 `~/.claude.json`** 里按绝对路径（正斜杠 key，如 `C:/Users/me/syncrepos/foo`）存的
  per-project 条目（allowedTools/MCP 配置/trust-dialog 标志/上次会话统计）。理由：它**不在 Dropbox
  里**（机器本地）、是 Claude 正在写的活文件（旁路改有 race，毁的是中心配置）、且代价小且自愈
  （新路径生成新条目，顶多重点一次信任/重批权限，对话历史不丢）。也不动老 transcript **内部**
  写死的旧路径（纯历史上下文）。
- 配置 `[rename] sync_claude_projects`（默认 True）、`claude_projects_dir`（默认 `~/.claude/projects`）。
  关掉 → 只改 repo，不碰对话目录。

### 故意不做
- 多机同时把同一 repo 改成**不同**新名 → 后 sync 的那台发现 canonical 不在预期内 →
  跳过不猜，不做自动 merge（极罕见）。
- 不支持非 GitHub remote 的远端改名（gh 硬依赖，和 fork/publish 一致）。

## Repo 垃圾箱（v2.17.0，当前实现）

`codesync delete` 的当前含义是**两边移入垃圾箱，不做永久删除**：

1. 用 `gh repo view --json id,name,nameWithOwner,isArchived` fail-closed 确认身份和不可变 ID。
2. commit/push 成功后，把 GitHub repo 改为 `zz-trash--v1--时间--ID摘要--原名`，再 archive。
3. 把本地整个 repo 原子 rename 到同一 code root 的 `.codesync-trash/`，写 manifest。
4. 其他机器 sync 必须先按 ID 移走旧目录，再 clone 可能复用旧名字的新 repo。

**不可破坏的不变量**：

- 名称只允许 code root 的 immediate child；必须同时拒绝绝对路径、`.`、`..` 和任何分隔符。
- 名字不是身份，GitHub Repository ID 才是身份。新旧同名 repo 必须按 ID 分流。
- 只有明确 `isArchived=true` 或按 ID 匹配的删除日志条目才是信号；日志条目对仍 active 的 ID
  永不生效；列表缺失永远不授权本地移动或删除。
- archive 失败、`--no-push`、root/状态/API 异常都要保留 pending，绝不能清 known 后重新 clone。
- 本地移动必须保留 `.git`、ignored、`.env`、stash、所有分支；manifest 失败必须回滚目录移动。
- 恢复本地目录必须先校验 source 是对应 code root 的 `.codesync-trash` immediate child、target 是同一
  root 的 immediate child，拒绝 symlink/越界；先 rename，成功后才删除 target 内 manifest。rename
  失败必须保留 manifest，manifest 删除失败必须尽力 rename 回垃圾箱，保证条目仍可发现。
- `known-repos.json` 只能经 `state.update_state` 加锁、原子写；损坏状态 fail-closed。
- 永久清理只能通过 `codesync trash purge`：非 local-only 先确保删除日志，再按 ID 校验远端并
  成功删除（明确 404 则跳过），随后严格 rmtree 本地；任何不确定都保留本地垃圾。
- `Tombstones` 永远以 Repository ID 为键，读写必须用同一个 ID；名字 tombstone 无法区分新旧同名
  repo，是 v2.9-v2.16 事故根因，别改回去。老状态里的名字键按 ID 比对后自然惰性化，**故意不写迁移**。
- 曾删除的 Repository ID 即使在网页上 unarchive 也不能自动 resurrect/clone；用户把该 repo 手动
  clone 回 code_roots 后，`persist_final` 按 ID 自动解除 tombstone。
- 所有 restore 入口必须同时 pop `Trash` + pop `Tombstones` + 回填 `Repositories`/`Known`；purge
  有意只 pop `Trash`，永久删除后的不可变 ID tombstone 保留。两者不对称是协议要求。
- `to_clone` 无条件排除任何以 `REMOTE_TRASH_PREFIX`（`zz-trash--v1--`）开头的 repo 名；第三台
  没见过 tombstone 的机器也绝不能把远端垃圾箱名 clone 到 code_roots。

### 删除日志（v2.36.0）

- `journal.py` 使用私有 `<owner>/codesync-journal`；首次 PUT 的 404 才创建仓库，所有调用走
  `proc.run` list-form 和 `T_NET`。列表 404/409 视为空；403、超时、解析失败、truncated
  均是 `JournalUnavailable`，绝不把不确定当空列表。写冲突最多 3 次 PUT；只有 `"sha" wasn't supplied` 的 422 才算文件已存在，
  其他 422（校验/反滥用拒绝）一律不可用——它们不证明日志已落盘。
- 不做 ack 或机器注册；删除发起方发布，push sync 还会兜底回填所有符合条件的 Trash，
  **不区分来源**，覆盖旧客户端或发布失败后被其他机器通过 archived 信号接收的记录。
  local-only、仍 active 的 ID、其他 owner 的记录不发布。读取失败后本轮也禁止回填。
- 路径为 `deletions/<sha256(repo_id)[:16]>-<UTC YYYYmmdd-HHMMSS>.json`；无时区按 UTC，
  无法解析的事件时间使用当前 UTC。回填按 ID 前缀幂等；restore 删除该 ID 全部事件。`codesync delete` 是新删除，
  `publish_deletion(fresh=True)` 必须写新事件：restore 清理失败时旧事件可能已在别机 JournalSeen 里，
  复用它会让这次删除对别机静默失效。路径已存在时只有 `read_entry` 可消费才算发布成功。
  普通 archive（未改 zz-trash 名）的记录发布时 `remote_name` 置空，否则消费端会拒收。
- `read_entry` 严格校验 schema（bool 不算 int）、必填字符串、ID 哈希前缀及原名无分隔符；
  `remote_name` 必须为空或以 `zz-trash--v1--` 开头且完整匹配 `[A-Za-z0-9._-]+`，防路径穿越。
- 本地 `JournalSeen` 为日志路径到处理时间的 dict，已见条目不再读取；无效、歧义、skip、
  active 或移动失败的条目不标记。无本地副本及已在 Trash 的 ID 标记已处理；不升级 state schema。
- 日志在 archived 信号之后、自动改名与 clone 之前处理；按 ID baseline 优先，路径必须属于
  本轮 local_owned，且该路径不能同时记录为另一个仍 active 的 ID（`Repositories` 只增不减，
  旧映射可能残留）；`include_forks=False` 时 fork 的 ID 不处理。名字兜底不得抢其他 ID 的路径，同名不同远端 ID 有歧义时保留并提示核对。
  移动共享 archived 事务代码；成功才写 Trash/Tombstones、摘 Known/Repositories、写 JournalSeen。
- degraded 扫描不读、不移动、不回填；`--no-push` 仍处理本地信号，但不发布。
  稳态只请求一次列表；回填用本轮列表判断是否已发布并计入本轮新写入，不做任何跨调用缓存
  （`publish_deletion` 每条自行再 list 一次，回填罕见，换取实现简单）。
- purge 顺序固定为状态校验/匹配/确认 → `ensure_deletion`（读回并校验**本次删除**对应路径的可消费条目，
  旧事件不算，否则补发新事件） → 远端按 ID 校验并删除（404 跳过）
  → 本地 rmtree → pop Trash、保留 Tombstone。local-only purge 不访问任何 gh 或日志。
  delete/restore 的日志故障只警告；purge 日志故障必须拒绝，没有 bypass。
- 已知限制（有意不做）：同一 repo 在多个 code root 各有副本时只处理扫描保留的那一份；GitHub 上只剩
  日志 repo 时 parsed 为空直接返回、不读日志；fork 被永久删除后 `include_forks=False` 的机器无法
  再识别其 fork 身份，可能按日志把手动 clone 的副本移入（可恢复的）垃圾箱。
- `run()` 在使用 parsed 前按 owner/name 排除日志 repo；本地扫描结果也排除手动 clone 的日志 repo，
  不让它进入 Known/Repositories、clone、归档或改名判定。过滤后 parsed 为空仍直接返回。

### `--local-only`（v2.25.0）：本地删/改名，远端不动

`codesync rename <新名> --local-only` 只改本地目录，**GitHub 和 origin 都不碰**。之所以安全，
是因为身份读的是 **origin URL 里的 repo 名**而非目录名：`_local_repos_by_owner` 的 key 是
`parse_github_remote(origin).name`，所以改完目录名后该 repo 仍算"本地存在"，既不会被重新 clone
也不会被归档（`missing_for_archive` 的 `local_fold` 检查是第二道独立保险）。代价是目录名与 repo 名
从此不一致，而 `detect_and_migrate` 只在两者相同时才 mv 目录 —— 所以该 repo 以后在别的机器改名，
本机只更新 origin、不动目录。

`codesync delete <名> --local-only` **不是"跳过远端步骤"那么简单**。sync 的判定是：

    to_clone   = active ∧ ¬known ∧ ¬local ∧ ¬tombstoned
    to_archive = known ∧ active ∧ ¬local

只移走目录、其余不动的话：留在 `Known` 里 → 下次 sync **把 GitHub 上那个 repo 归档**；从 `Known`
移除 → 下次 sync **原样重新 clone**。表达"我就是不想要本地这份，但远端别动"的第三种状态已经存在：
**Tombstone + 从 Known 摘除**。

因此 `--local-only` = 现有 delete **减去 `trash_remote()`**，其余全保留：删除前 push、本地垃圾箱
移动、摘 Known、按 ID 打 tombstone。**即使不写远端也仍然要读一次 `gh repo view` 拿 Repository ID**，
拿不到就 fail-closed 拒绝 —— 因为名字 tombstone 是被明令禁止的（见下方事故史）。没有 GitHub origin
的目录不打 tombstone，但仍须在移动前摘 Known，并显式警告"下次 sync 会重新 clone 回来"。

事务顺序必须是：**先**用一次 `state.update_state` 原子持久化 tombstone + 摘 Known，**再**移动目录，
**最后**写完整 Trash 记录。移动失败且源目录确定仍在原位时才回滚第一步；若目录已移走或最终 Trash
落账失败，保留保护意图并返回非零，不能误报完整成功。这个顺序让任意进程中断状态都不会满足
`known ∩ active ∩ ¬local`，因此不会在下轮误归档仍存活的远端。

唯一例外：`--local-only` 且 `get_remote_identity` 明确返回 `not_found` 时，远端已经 404，允许降级为
无 tombstone 的纯本地垃圾箱移动；不 push、不写远端，并警告权限/转移造成的不可见可能导致下轮重 clone。
`unavailable` 和普通 delete 仍 fail-closed。移动前的未推送提交计数只是 `T_QUICK` best-effort 提示，
任何失败都不得阻断或扩大删除授权。
**404 路径即使没有 Repository ID 也必须把名字从 `Known` 摘除**：否则 404 若只是临时可见性问题，
认证恢复后的下一轮会先满足 `known ∩ active ∩ ¬local` 并归档真实远端，早于最终 Known 重写。
摘 Known 后的最坏结果只是 `active ∩ ¬known ∩ ¬local` 触发重新 clone，可恢复且不损坏远端；不得用
名字 tombstone 替代。404 路径也必须在本地移动前先原子摘 Known；写失败就保持目录原位并中止。

`get_remote_identity` 的 `not_found` 只允许明确的 repository 404（GitHub 的 repository resolve 文案、
`Repository not found` 或 HTTP 404）。DNS 的 `Could not resolve host`、shell 的 `command not found`、
403/TLS/timeout 等一律是 `unavailable`，禁止用宽泛子串匹配扩大删除授权。held repo 批量确诊的 60 秒
预算还必须作为每个 `gh repo view` 的剩余 timeout 传下去；只在两次调用之间看表不是硬上限。

manifest 记 `local_only: true`，且 `remote_name` 保持**现用名**（没改过名）。`restore_trash` 据此
跳过 `gh repo unarchive` 和改回原名两步 —— 对一个从未被 archive 的 repo 调 unarchive 会失败。
远端恢复信号必须跳过 local-only 记录，保留本机删除意图；`tomb_blocked` 警告排除这些记录中
非空的 Repository ID，因为远端 active 是预期状态。tombstone 的 clone 阻断保持不变。
`Known` 按 origin 的 repo 名记录，delete 必须同时按目录名和 GitHub 名摘除；sync 的 archive 候选
也排除有 tombstone 的 ID（tombstone = 有意缺席，远端保持原样）。已知限制：local-only 删除后若手动
clone 回来（而非 `trash restore`），残留的 Trash 记录会让之后他机的删除日志被当作已处理，本机副本
保留不动（不丢数据）；恢复请用 `trash restore`。

历史事故教训（v2.9-v2.16）：名字 tombstone 无法区分新旧同名 repo；`¬active` 同时包含 archive、
transfer、权限变化和 API 缺项；archive/push/rmtree 失败后仍更新 known 会导致丢数据或重新 clone；
GitHub 301 会把旧名字操作重定向到现用 repo。这些都解释了为什么当前协议必须使用 Repository ID、
显式 archive 状态、pending 事务和完整目录移动，禁止恢复旧实现。

**残骸检测（`git_ops.is_corrupt_repo`）**分两类：`.git` 是**目录**但没有 `HEAD` = 半删除残骸
（手动删 repo 时 Windows 跳过只读 pack 文件，只剩 `.git/objects`；git 对它报
"not a git repository"，但凡"看 .git 存在"的扫描都把它当 repo）。处理：

- `HEAD` 存在，但 `.git/refs/heads/` 没有任何分支文件且 `.git/packed-refs` 不存在 = clone 被中断的
  空壳；它与半删除残骸必须分开提示，移入本地垃圾箱后下轮会重新 clone。
- 合法空远端 clone 成功后也没有 branch refs，与中断 clone 的纯文件指纹相同。
  `github_auto` 只在 `git clone` rc=0 后调用 `mark_successful_empty_clone`，原子写入
  `.git/codesync-empty-remote-v1`。`is_corrupt_repo` 只认可普通文件且内容逐字节匹配的标记；
  symlink、错误内容继续视为 incomplete，标记 IO/权限错误视为不确定并保留原位。
- auto-clone 遇到**同 GitHub owner/name** 的上述空壳时，可在移动前紧邻地再次复核完整指纹，仍是
  `incomplete-clone` 才通过 `trash.move_local_to_trash` 原子 rename 到同 code root 的
  `.codesync-trash`，然后立即重试 clone；**绝不能 rmtree**。这个指纹不检查 refs/tags、refs/remotes、
  FETCH_HEAD，也不覆盖 hooks、config 自定义项、info/exclude 等 `.git` 内用户元数据，因此即使误判也
  必须完整可恢复。husk、不同 origin、解析失败或复核结果变化都不自动移动；SSH/HTTPS 归属比较必须走
  `parse_github_remote` + `casefold`。
- `find_repos` 排除两类残骸（pull/push/status 不再各失败一次）；`find_corrupt_repos` 单独扫出，
  sync 第 3 步黄字点名。半删提示 `codesync delete <名>`，未完成 clone 提示移入垃圾箱后重试。
- publish 的 `find_orphan_candidates` 跳过残骸（否则被当成"git init 过没 commit"的孤儿，
  到 `git add` 才炸 —— claude-hud 事故就是这个形态，2026-06-12）。
- **`.git` 是文件**（worktree / 嵌入式 checkout 的 gitlink）**永不判残骸** —— HEAD 检查
  只针对 `.git` 目录。**别把判定改成跑 `git rev-parse`**（141 repo × 子进程，扫描变慢；
  HEAD/refs 这两类纯文件系统指纹已经覆盖现网残骸）。
- 扫描阶段可按 `[sync].cleanup_stale_packs`（默认 true）清理超过 24 小时的
  `.git/objects/pack/tmp_pack_*`。窗口内文件可能属于并发 sync/手动 fetch，绝不能碰；所有文件系统
  错误 best-effort 吞掉，并汇报清理前后数量/空间与释放量。
- **测试坑**：假 repo 夹具除 `HEAD` 外，还必须有 loose branch ref 或 `packed-refs`，否则会被当作
  未完成 clone。`.git` 文件形态仍永不判残骸。
- loose refs 扫描必须保留三态：存在、明确不存在、无法读取。`OSError`/权限异常是无法读取，必须让
  `is_corrupt_repo` 返回 `None` 并保持目录原位；不得把异常折叠成 `False` 后授权自动移动。

全仓静态检查使用 `ruff check .`，与 pytest 一样纳入 Windows/macOS/Ubuntu × Python 3.11–3.13
CI 矩阵。修复行为或测试时不得通过扩大 ignore 规则掩盖新告警。

`followups.py` 是线程安全的进程级人工待办收集器（`parallel_op` 会从 worker 线程写入），按
`(kind, identity or title)` 只保留第一条；repo 级调用必须用完整路径作 identity，不能让多 code root
下的同名 repo 互相去重。`run_sync` 开头必须 clear，并在最外层 finally 中 print，使正常返回、
`--status`、安全 guard 和异常退出都不会丢掉已收集结果；close SSH master 后再打印，保证待办仍是最后输出。

## V1 → V2 配置迁移

`codesync migrate-config` 在 `src/codesync/config.py::migrate_from_ps1()`：
- 在常见位置（`~/dev-tools/`、`~/SyncRepos/dev-tools/`、`~/code/dev-tools/`、cwd）找 `config.local.ps1`
- regex + 手写括号匹配解析 `$CodeRoots`、`$AutoClone`（V1 的 `$DbSyncTargets` **不再解析**，
  DB sync 已于 v2.13.0 移除）
- **自动剔除 `code_roots` 里指向 codesync 自身源码的项**（`filter_codesync_self_dirs`，靠
  `sync.ps1` 或 `src/codesync/__init__.py` marker 识别）。V1 用户常误把 `~/dev-tools` 也算成
  一个 code_root，V2 不需要 —— 工具是 pip 装的，靠 `--update` 升级。保守策略：路径不存在
  /目录名叫 dev-tools 但没 marker → 不动，避免误删用户的"碰巧叫 dev-tools 的别的 repo"
- 输出新 `config.toml`，旧 `.ps1` 不动
- 如果新 TOML 已存在，备份到 `.toml.bak`

**parser 是 best-effort**，不是完整 PowerShell parser。复杂表达式（`"$env:USERPROFILE\..."`）目前依赖字面字符串匹配。如果用户 V1 配置写得花，可能解析不全 —— 这是已知边界，不修，因为这是一次性迁移。

## CLI 帮助中文化（v2.39.0）

`cli_help.py` 集中放 `ZhArgumentParser` / `ZhHelpFormatter`：中文 `-h`、`用法:` 前缀、
`位置参数` / `选项` 标题、argparse 报错的小正则翻译表（匹配不到退回原文），按显示宽度折行
（CJK 占 2 列，复用 `status.visual_width`）。子解析器自动继承该类。**不用 gettext、不 patch
`argparse._`**（进程级副作用）。描述/epilog 是 RawDescription，换行需手写，每行显示宽度须 ≤ 80。
`tests/test_cli_help.py` 强制每个参数和子命令都有中文 help/description、无英文标题、80 列不超宽；
唯一允许 `SUPPRESS` 的参数是废弃 no-op `sync --push`。新增参数必须写中文 help，否则测试失败。
`ZhArgumentParser` 默认 `allow_abbrev=False`（子解析器继承）：前缀缩写曾让 `sync --wor 3` 被当成
`--workers 3` 直接跑了一次真实 sync。**别改回去**。参数的调用串（选项名 + metavar）必须是 ASCII：
argparse 按 `len()` 而非显示宽度对齐帮助列，中文 metavar 会让整列错位（测试锁住）。

## Shadow WIP 影子同步、全目录语义与后台守护（v2.40.0）

- **默认 `commit.mode = "shadow"`**：未提交工作区草稿经私有临时 `GIT_INDEX_FILE` 捕获后写入
  私有草稿目标的 `wip/<branch_key>`，绝不移动 `HEAD` 或污染正式分支日志。当 `index_tree` 与 `worktree_tree`
  及 `HEAD^{tree}` 不同时，必须挂接 `codesync-wip-index` 父提交以保证仅存于暂存区的 blob 在 `push`/`fetch`
  对象图中可达。
- **跨机草稿消融与防冲突**：`~/.config/codesync/wip-state.json` 记录本机已发布/已应用快照的工作区指纹；
  只有本机当前指纹仍严格等于已同步旧草稿时，才允许在新正式提交或新远端草稿到来时自动备份到
  `refs/codesync/local-backup/<ts>` 并无感消融。双机离线修改必须保留本地文件并将本机草稿推至
  `wip-conflict/<host>-<branch_key>-<oid>`。
- **2.41.0 草稿目标**。每轮共享一次拥有者清单。私有源沿用 `refs/codesync/`，公开源只在同账号
  私有非 fork 的 `codesync-private-wip` 下使用 `refs/codesync/private/<databaseId>/`。
  推送前复核 Git 地址重写结果、目标 ID、私有性和权限。所有草稿更新和删除均使用显式对象租约。
  快推探测失败禁止使用旧缓存继续写入。内部库须从自动克隆和归档中排除。
- **零侵入全目录纳管**：`shadow` 模式下新目录（含空目录）以 `--allow-empty` 初始化根提交，不向用户目录写入
  未请求的 `.gitignore`。无 `.gitignore` 的仓库在捕获快照时通过进程级临时 `-c core.excludesFile` 排除凭据与缓存；
  单文件 `> 95 MiB` 自动排除并记入 `followups`。根目录散落单文件隔离在 `~/.config/codesync/root-files/<owner>/`
  对应 `<owner>/codesync-root-files`（与 `codesync-journal` 一样从常规仓库扫描与归档中排除）。
- **守护进程边界（`daemon.py`）**：所有系统服务与通知调用必须经 `proc.run`（受 `test_timeout_coverage.py` 门禁保护），
  单实例持有 `daemon.lock`，同步周期持有 `daemon-sync.lock`，且后台默认 `archive_on_delete = false`。
  Windows 自启统一写入 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`（免管理员权限），不能强依赖会触发
  UAC `Access is denied` 的 `schtasks /SC ONLOGON`；外挂移动盘未挂载时 `daemon` 必须保持存活待机（fail-closed），
  插入盘符后自动恢复同步。

**守护进程无人值守不变量（v2.40.5）**：
- 守护进程里**永远不能出现等待人类的阻塞点**。`auth.ensure_gh_authenticated()` 只有在
  `auth._can_prompt_login()`（stdin 是 TTY 且无 `CODESYNC_HEADLESS`）时才启动交互 `gh auth login`；
  `run_daemon()` 在所有平台设置 `CODESYNC_HEADLESS=1`。新增任何交互提示都必须走同样的判断。
- `DaemonEngine.step()` 在 `code_root_problems` 之前用 `_start_root_access_probe` 在后台线程
  `scandir` 每个 root，`ROOT_PROBE_TIMEOUT_SEC`（20s）内不返回就进入 `waiting`。原因：macOS TCC
  对外接卷/受保护目录的首次访问会让 `opendir` 阻塞到用户点击弹窗；死网络盘同理。主循环必须始终能
  响应 `daemon.stop`。仍阻塞的探测线程不得重复派生（`root_probe_done` 未 set 时复用）。
- `shadow_wip._find_empty_subdirs` 必须先经 `_wholly_ignored_dirs`（`git ls-files -o -i --directory`）
  剪掉整体被忽略的目录再 `os.walk`（v2.40.6）。不要退回只靠 `_EMPTY_SCAN_SKIP_DIRS` 名单：仓库里的
  `.runtime/`、数据目录等名字无法枚举，在慢盘上会把单仓扫描拖到小时级并阻塞整轮同步。
- **空目录不构成脏状态（v2.40.7）**：`WorktreeInspection.is_clean` 只比较 worktree/index tree 与
  `HEAD^{tree}`，**不看 `empty_dirs`**。空目录只作为真实草稿的附属元数据同步。别把 `not self.empty_dirs`
  加回去 —— 它会让散落空目录变成“未同步本地修改”，把其他机器的真实草稿判成 `wip-conflict` 挡住，
  并造成纯空目录草稿在多机间每轮发布/铺回/清理的抖动。`sync_repo_shadow` 遇到同基线且
  `carries_no_file_changes` 的旧版远端快照，按 `remote_wip=None` 处理并在本机干净时删除远端 ref。


### 正式推送后的接续和手工提交保护（2.43.0）

- A known private draft can match its exact, single-parent upstream successor. Check the ledger, parent, worktree and index. Preserve independent staged content. Recheck the tracking refs and origin before the fast-forward. Use the fetched commit ID. A receive-only pass never retires or writes remote refs.
- Before publishing a child on a new base, check the actual remote branch, ancestry of the prior draft, and the private lease. A cached tracking branch alone does not prove publication.
- Use `shadow_skip` for shadow reconciliation, checkpointing, linked worktrees and flush. Keep the complete skip list for formal auto-commit. An explicit private draft opt-in must never change that list.

### 并发登记（2.42.2）

After an uncertain private manifest push, re-read the private namespace without repeating the write. Confirm every proposed entry against the registered project, folder, branch, anchor and reciprocal link before acknowledging any of them. Use the actual remote commit IDs. A failed identity or visibility check must never enter this recovery path.

### 目录不可用和主目录占用（2.42.1）

- A missing directory entry and an inaccessible marker are different. Probe metadata with stat before the background scan. On a filesystem error keep the process alive, report a failed cycle and retry through the regular mutex. Do not infer absence from a failed scan.
- If the registered development branch is checked out in the primary, leave it open and report a follow-up. Never mark the pending folder as seen until the linked checkout is verified. Unrelated branch and directory collisions still block installation.

### 连续私有草稿和按项目接收（2.42.0）

- `continuity.Service` 仅在启用 shadow 及 continuous 时运行。原生事件只提供路径提示，
  不能证明内容已经改变。Git 计算实际树，轮询和完整核对负责补漏。休眠回调不得阻塞系统。
- `checkpoint.capture` 使用独立索引，先固定本地引用。网络回来后在同一仓库锁下复查源、
  分支和旧草稿。发布用期望对象约束，重复确认按指纹处理，冲突保全两端。不要把本地排队当成远端回执。
- `resume` 复用前台互斥，限定已管理的一级工作区。不得发布正式分支或刷新全局同步基线。
  接收时在真实 index.lock 下复核旧树，用临时索引和双树差量写入，遇到冲突、索引变化或忽略文件碰撞就停。
  单独的远端引用消失无法证明用户选择放弃草稿。清退必须核验私有归档对象和原引用。
- `linked` 的私有登记只含不可变仓库身份、相对目录名、分支和基线。检查双向 gitdir 链接、同名冲突、
  跳过规则和正式远端可达性。仅新增，用本机已确认记录防止目录被移走后反复重建。
- 本地 `continuity.json` 仅供状态查询。核对 PID、心跳、仓库、分支、HEAD、index、工作树和私有对象后
  才能用于交接。单次成功不能证明其他设备也已收到。

- 对 `core.fileMode=false` 的仓库，只在临时索引沿用已确认同分支、同基线的文件执行位。
  用户显式暂存的模式变更优先。忽略、删除和类型不同的路径不补写。
- `session_watch` 需显式开启，缺少可选依赖时标记不可用。独立线程只按工具名、进程归属和工作目录
  判断本机项目归属，不读取命令行和会话文件，不向外发送进程信息。查询失败不应阻塞草稿队列。

## 测试

```bash
# 装 dev deps
pip install --user -e ".[dev]"

# 跑测试
pytest tests/
```

测试覆盖（见 `tests/`）：
- `test_config_migration.py`：核心 V1 PS1 解析
- `test_toml_quoting.py`：Windows 路径在 TOML 中正确转义
- `test_cli.py`：argparse 路由
- `test_cli_help.py`：中文帮助覆盖率 / 宽度 / `help` 子命令
- `test_first_clone_prompt.py`：新机器首次克隆提示

**测试坑**：`tests/test_delete.py` 的默认 `harness` 整体 monkeypatch 了 `_push_before_trash`；任何
触及“删除前同步”的测试必须使用 `harness_real_push`，否则真实 push/commit 路径根本没有被测到。
缺陷 1 的 `OpResult.message` AttributeError 就因此长期潜伏。

## 版本号是单源的

`pyproject.toml` 的 `version = "..."` 是唯一的真实来源。
`src/codesync/__init__.py` 通过 `importlib.metadata.version("codesync")` 读取。

升级版本时只需改 `pyproject.toml`，然后：
1. `git tag -a v2.1.0 -m "..." && git push origin v2.1.0`
2. （可选）GitHub Release：`gh release create v2.1.0 --title "..." --notes "..."`

源码 checkout 但没 `pip install -e .` 时（罕见），`__version__` 回退到 `"0.0.0+source"`。

## 故意没做的事

- 不发 PyPI（trust hop + 发版纪律 vs 收益不成比例）
- 不打包二进制（用户必有 Python）
- 不在 install 脚本里自动装 gh/python（每个 OS 命令不同，错误率高）
- 不写 `sync` / `syncp` shell alias（`codesync sync` 已经够短）
- 不实现 plugin 系统、subcommand 自定义（YAGNI）
- 不实现 `[commit] no_verify`；默认绕过 hook 会破坏用户仓库的质量/secret-scan 意图。当前用
  `stdin=DEVNULL` + `T_LOCAL` timeout 防挂死，hook 失败则本轮不 commit。
- **不做 DB / 数据库同步**（v2.13.0 移除了 V1 继承来的 Docker MySQL sync）。原因：
  MySQL 状态无法 merge，跨机只能整库 dump/restore = 后写覆盖先写；两台都改库必冲突，
  冲突守卫还曾把整个 sync（含 git push）一起 abort。是纯摩擦、低收益的 V1 遗留。
  codesync 定位收敛为**纯 git repo 同步**。要 DB 同步请用专门工具。别再加回来。

## 调试常用命令

```bash
codesync config-path         # 看 TOML 在哪
codesync --version           # 看版本
pip show codesync            # 看 pip 视角的版本和位置
python -c "from codesync import config; print(config.load())"   # 看解析后的 config dataclass
```

**`stall_seconds` 为什么是 300 而不是 120**：codesync 的 pull/push 都带 `--quiet`，且
`proc.run(capture=True)` 让 stderr 是管道而非终端 —— `git fetch --quiet` 会告诉服务端
**不要发送 sideband 进度**。于是 GitHub 的 "Compressing objects" 阶段客户端收到的是
**字面意义上的 0 字节**，任何正数 `lowSpeedLimit` 都会在该阶段超过窗口时中止。
两分钟远在大仓库合法的服务端准备时间之内，会**误杀健康的 fetch**；五分钟不会，同时仍比
`T_NET_LONG`（15 分钟）兜底快 3 倍。**别把它调回 120，也别把它调到 >= `T_NET_LONG`** ——
后者会让子进程超时先开火，停滞检测重新变成死代码。
