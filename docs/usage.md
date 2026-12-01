# 使用手册

按场景查。设计理由和踩坑在 [fork-workflow.md](fork-workflow.md)，这里只讲怎么操作。

所有命令都在仓库根目录下执行。

---

## 1. 引入一个别人的 skill

### 先判断是哪种形态

决定要不要加 `-Subpath` 的唯一依据：`SKILL.md` 在仓库根目录，还是在某个子目录里。

```powershell
gh api "repos/<原作者>/<仓库>/git/trees/HEAD?recursive=1" --jq '.tree[] | select(.path|endswith("SKILL.md")) | .path'
```

- 输出 `SKILL.md` → 整个仓库就是一个 skill，不加 `-Subpath`
- 输出 `skills/git-workflow/SKILL.md`、`skills/skill-lint/SKILL.md`… → 合集仓库，
  每个 skill 单独引入，`-Subpath` 填**去掉 `/SKILL.md` 之后的完整路径**

别凭直觉猜子目录路径。`cat-xierluo/legal-skills` 的 skill 在 `skills/<name>/` 下而不是 `<name>/` 下，
猜错的话 subtree 会引入一个空目录或错误内容。

### 引入

```powershell
# 整仓库即 skill
.\scripts\skill-vendor.ps1 -Name qu-ai-wei -Upstream LifelongLazyLearner/qu-ai-wei

# 合集仓库里的一个子目录（路径以上面的 gh 命令输出为准）
.\scripts\skill-vendor.ps1 -Name git-workflow -Upstream cat-xierluo/legal-skills -Subpath skills/git-workflow

# 还没 fork 过，让脚本用 gh 帮你建
.\scripts\skill-vendor.ps1 -Name pdf-tool -Upstream owner/pdf-tool -CreateFork

# fork 改过名字，显式指定
.\scripts\skill-vendor.ps1 -Name pdf-tool -Upstream owner/pdf-tool -Fork zhjnerv/my-pdf-tool
```

`-Name` 是它在本仓库和 `.claude\skills` 下的目录名，**必须与 `SKILL.md` 里的 `name` 一致**。
fork 地址默认按「你的 GitHub 账号 + 原仓库名」推导，不用填。

同一个合集 fork 供多个 skill 用时，`-CreateFork` 只在第一条命令上加。

只有技能本身依赖仓库根上的法源、脚本或模板时，才将整个技能包放到 `vendor/<仓库名>`，并在 `registry.json` 写 `localPrefix`。例如 `cn-patent-agent-skills`。如果技能目录可独立安装，即使源仓库是技能合集，也应分别同步到 `skills/<name>/`；`ip-practice-workbench-skills` 的三个技能采用这种布局，包根资料仍保留在 vendor 目录，见[管理说明](skills/ip-practice-workbench-skills.md)。


### 部署

```powershell
.\scripts\skill-deploy.ps1 -Name qu-ai-wei          # 单个
.\scripts\skill-deploy.ps1                          # 全部
.\scripts\skill-deploy.ps1 -TargetRoot "$env:USERPROFILE\.codex\skills"   # 部署给别的 Agent
```

`-Name` 使用单个技能的技术 ID。目标位置已经被别的东西占了会拒绝执行并说明原因，加 `-Force` 才替换（实体目录先带时间戳备份）。`-DryRun` 不创建安装目录。

---

## 2. 日常更新

```powershell
.\scripts\skill-fork-sync.ps1 -DryRun     # 只看：哪些 fork 落后原作者多少
.\scripts\skill-sync.ps1 -FromUpstream    # 一路做完：fork 追平原作者 -> 拉进本仓库
```

想只更新一个：加 `-Name <skill>`。

不加 `-FromUpstream` 时只做「fork → 本仓库」这一段，不碰 GitHub 上的 fork。

### 遇到冲突

只有你改过的 skill 才会冲突。脚本会停下并列出冲突文件，处理方式和普通 merge 一样：

```powershell
git status                              # 看冲突文件
# 编辑，解掉 <<<<<<< ======= >>>>>>> 标记
git add <文件>
git commit
.\scripts\skill-sync.ps1 -Name <skill>  # 重跑，刷新 registry 的 lastSync
```

脚本遇到冲突会停止处理后面的 skill——工作区已经脏了，接着往下走会把几个 skill 的冲突搅在一起。

### 自动同步（GitHub Actions）

`.github/workflows/sync-upstream-skills.yml` 每周一 08:00（北京时间）在 GitHub 上跑，也可以在 Actions 页手动 Run workflow。

它从每个 skill 的 `upstream` 拉进本仓库，再推到 `origin/main`。不更新你的 fork，也不给原作者开 PR。

**它跳过 fork 这一步。** 想完整走「① fork 追平原作者 → ② fork 同步进本仓库」，要在本机跑
`skill-sync.ps1 -FromUpstream`。只跑 Actions 或只跑 `sync_upstream_skills.py`，fork 会一直停在旧版本，
以后 `skill-push.ps1` 开的 PR 也会基于陈旧的 fork。

已经提交进本仓库的修改会留下来：

- 只有上游改过的文件，照单更新。
- 只有你改过的文件，保持不动。
- 同一个文件两边都改了、对不上时，保留你这边的整份文件。上游对这个文件的改动不会自动混进来，日志里会列出被保留的文件。

所以 gzh-design 里的公众号二维码不会被上游盖掉。哪个冲突文件真要吸收上游改动，仍用上面的手工解冲突。

这个任务更新的是 GitHub 上的 `zhjnerv/myskill`。本机的 skill 入口是指向本地工作区的 junction，要在这台电脑上看到新内容，需要本地 `git pull`。


---

## 改 skill 时怎么记账

完整规则在 [skills/README.md](skills/README.md)。

引入的 skill：先 `skill-status.ps1 -Remote -Name <name>`，把问题、范围、非目标和验收写进 `docs/skills/<name>.md`，改完再补证据。不要改上游的 `CHANGELOG.md`、`TASKS.md`、`DECISIONS.md`。

自研 skill：记在该目录的 `TASKS.md`、`DECISIONS.md`、`CHANGELOG.md`。`skill-new.ps1` 会放好这三份空账。

个性化改动默认不向上游开 PR。

---

## 3. 我改了 skill，想提 PR 给原作者

只有用户明确说要推上游时才走本节。平时的本地改动停在本仓库，并按上一节记账。


```powershell
.\scripts\skill-status.ps1 -Remote -Name <skill>   # 先看清改了什么
.\scripts\skill-push.ps1 -Name <skill> -Pr         # 推到 fork 的特性分支 + 打开 PR 页面
```

`-Pr` 只是打开预填好的 PR 页面，要你在浏览器里确认后才提交。不加 `-Pr` 就只推分支，之后自己去 GitHub 上开。

推的是 fork 的 `myskill/<skill>` 分支，不碰 fork 的默认分支——默认分支要留着当原作者的镜像，否则以后追平就得强推，你的提交会丢。

原作者合并之后，下一次 `skill-sync.ps1 -FromUpstream` 会把它作为上游内容正常拉回来。

---

## 4. 看状态

```powershell
.\scripts\skill-status.ps1                 # 离线，秒回
.\scripts\skill-status.ps1 -Remote         # 联网，默认走 GitHub API
.\scripts\skill-status.ps1 -Remote -Full   # 联网，改走 git subtree split（慢，兜底用）
```

两者回答的问题不同，别混。状态查询默认只读；只有显式 `-Fix` 才会改写 `registry.json`：

| | 回答什么 | 什么时候用 |
|---|---|---|
| 离线 | 上次同步之后我动过哪些 | 想知道有没有未提交/未推送的改动 |
| `-Remote` | 本地 vs fork 差什么、上游改了哪些文件、fork 落后原作者多少 | 决定要不要提 PR、要不要追平、要不要同步 |

`-Remote` 默认用 GitHub API：每个 skill 取 fork 与上游对应目录的 tree object，
和本地 `HEAD:<prefix>` 的 tree 对照。tree 是内容寻址的，相等即逐字节相同；
一旦不等就递归列两侧 blob，直接把改了 / 只本地有 / 只远端有的文件列出来。
全量约 1 分钟（地区网络下每次 API 调用数秒），对合集仓库尤其划算。

`-Full` 是同一件事的 git 实现（`git subtree split` + `git diff`）：合集仓库
（skill 位于 `skills/<name>` 子目录，如 `md2word`、`patent-download`）每次都要
重放整个仓库历史，单次可能十几分钟。它的价值是 gh 不可用时兜底，以及核对
API 路径的结论。

```powershell
# 只看某一个 skill
.\scripts\skill-status.ps1 -Name md2word -Remote
```

离线显示「同步态」不代表和 fork 一致——如果你改完之后已经 sync 过一次，离线就看不出来了，只有 `-Remote` 能查出来。

---

## 5. 把现在 `.cc-switch` 里的 skill 迁进来

`~\.cc-switch\skills\` 下那些是 skill-manager 装的静态副本（`.git` 被删掉了）。迁移之前先确认你有没有就地改过它，改过的话要保住。

### 第一步：找到它的来源

```powershell
Get-Content "$env:USERPROFILE\.cc-switch\skills\<name>\SKILL.md" -TotalCount 10 -Encoding UTF8
```

frontmatter 里的 `homepage` 就是上游。没有 `homepage` 的只能靠搜索或回忆。

### 第二步：fork 上游，然后引入

按上面第 1 节做。引入之后 `skills/<name>/` 是 fork 的内容。

### 第三步：比对，确认有没有本地改动被落下

**必须在第四步之前做，也必须在任何一次 `skill-fork-sync` 之前做。**
比对的前提是「本仓库的内容 = 你正在用的那份的来源版本」。一旦先升级了，
输出里全是版本演进带来的差异，你的个性修改会淹没在里面，认不出来。

```powershell
$V = "<本仓库路径>\skills\<name>"
$L = "$env:USERPROFILE\.cc-switch\skills\<name>"
function Get-Map([string]$root) {
  $m = @{}
  Get-ChildItem $root -Recurse -File -Force | Where-Object { $_.FullName -notmatch '\\\.git\\' } | ForEach-Object {
    $rel = $_.FullName.Substring($root.Length + 1) -replace '\\', '/'
    # 归一化行尾再算哈希，避免 CRLF/LF 差异造成假阳性
    $text = [System.Text.Encoding]::UTF8.GetString([System.IO.File]::ReadAllBytes($_.FullName)) -replace "`r`n", "`n"
    $m[$rel] = [System.BitConverter]::ToString(
      [System.Security.Cryptography.SHA256]::Create().ComputeHash([System.Text.Encoding]::UTF8.GetBytes($text)))
  }
  return $m
}
$mv = Get-Map $V; $ml = Get-Map $L
Write-Output "=== 只在你正在用的那份里有 ==="; $ml.Keys | Where-Object { -not $mv.ContainsKey($_) } | Sort-Object
Write-Output "=== 两边都有但内容不同 ===";     $ml.Keys | Where-Object { $mv.ContainsKey($_) -and $mv[$_] -ne $ml[$_] } | Sort-Object
```

只在 fork 里有 `.github/`、`.gitignore`、`.cursorrules` 这类文件是正常的——skill-manager 安装时会剥掉，不是你删的。

上面两组输出为空 → 没改过，直接进第四步。
有内容 → 把那些文件从 `.cc-switch` 那份拷到 `skills/<name>/`，`git commit`，这样改动就进了本仓库，之后还能用 `skill-push.ps1` 提 PR。

### 第四步：升级并切换部署

```powershell
.\scripts\skill-sync.ps1 -Name <name> -FromUpstream    # 顺便追平原作者的新版本
.\scripts\skill-deploy.ps1 -Name <name> -Force
```

`.claude\skills\<name>` 原来的符号链接被换成指向本仓库的 junction。
`.cc-switch` 那份不会被动，确认新的能用之后再删。

---

## 6. 新机器 / 重装之后

```powershell
git clone https://github.com/zhjnerv/myskill.git
cd myskill
.\scripts\skill-deploy.ps1
```

skill 内容都在仓库里，不需要额外拉取。只有 `gh` 需要单独登录：`gh auth login`。

---

## 故障排查

| 症状 | 原因 | 处理 |
|---|---|---|
| `gh repo sync` 报 `workflow scope` | 上游提交改过 `.github/workflows/`，token 权限不够 | `gh auth refresh -s workflow --hostname github.com`，一次性 |
| `工作区有未提交改动` | sync / push 前必须干净 | `git status` 看一眼，该提交提交，该 stash stash |
| `无法快进：fork 的 main 上有 N 个独有提交` | 有人往 fork 默认分支直接提交过 | 确认那些提交可以丢弃后加 `-Force`；正确做法是改动走 `skill-push.ps1` 推特性分支 |
| `skills/<name> 下没有 SKILL.md` | `-Subpath` 指错了目录 | 用第 1 节的 gh 命令确认 SKILL.md 的真实路径，删掉重引 |
| deploy 说「目标是实体目录，加 -Force」 | 那个位置已经有真实文件夹 | 确认里面没有要保留的东西，加 `-Force`（会先带时间戳备份） |
| Agent 里 skill 没生效 | 目录名和 `SKILL.md` 的 `name` 不一致 | 改成一致，或重新部署 |
| 大量文件莫名其妙变成「已修改」 | 行尾被改成 CRLF 了 | `git checkout -- skills/` 复原，别动 `.gitattributes` 里的 `eol=lf` |
| `status` 里 `lastSyncTree` 缺失或状态混乱 | 冲突后手工 commit 忘记重跑 sync，或手工编辑 registry 后没更新 | `.\scripts\skill-status.ps1 -Fix` 重新计算所有 tree hash |
| `skill-push -Pr` 报「fork 落后原作者 N 个提交」 | 改动前没先追平 fork，推的 PR 会包含大量无关 diff | `.\scripts\skill-fork-sync.ps1 -Name <skill>` 追平后重试 |
| 镜像缓存占用过多磁盘空间 | 删除 skill 后镜像仍在 `%LOCALAPPDATA%\myskill-cache\` | `.\scripts\skill-cache-clean.ps1` 清理不再使用的镜像 |

---

## 实例：qu-ai-wei

本仓库第一个 skill，完整过程留档：

```powershell
# 1. 已在 GitHub 上 fork 好 LifelongLazyLearner/qu-ai-wei -> zhjnerv/qu-ai-wei
# 2. 确认 SKILL.md 在根目录，所以不加 -Subpath
.\scripts\skill-vendor.ps1 -Name qu-ai-wei -Upstream LifelongLazyLearner/qu-ai-wei

# 3. 比对确认 .cc-switch 那份和 fork 逐字节一致，无本地改动要抢救

# 4. fork 落后原作者 2 个提交，一路追平并拉进来
gh auth refresh -s workflow --hostname github.com     # 上游改过 workflows，一次性授权
.\scripts\skill-sync.ps1 -Name qu-ai-wei -FromUpstream

# 5. 切换部署
.\scripts\skill-deploy.ps1 -Name qu-ai-wei -Force
```

结果：v0.8.2 → v0.8.4，本地 = fork = 原作者三层齐平。
上游在 v0.8.4 里做了一次瘦身（删 67 个文件），把 skill 自身的开发文档从发布物里拿掉了。
