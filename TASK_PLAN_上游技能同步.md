# TASK_PLAN：同步上游 skill 更新

## 目标与范围

检查 [registry.json](registry.json) 中每个 `origin=vendored` 技能的 `upstream` 是否领先于本仓库，
若领先则把上游内容同步进本仓库，并保持本地自定义改动不被覆盖。

不在本次范围：向原作者提 PR、改写 fork 默认分支、修改技能内容本身。

## 现状核查（2026-12-01）

本机 `main` 原落后 `origin/main` 9 个提交，已 `git pull --ff-only` 拉平到 `b6d8f4f`。
逐技能用 `git rev-parse HEAD:<prefix>` 与上游同路径 tree 对比，再用内容哈希做三方比对
（上次同步基线 / 本仓库 / 上游）：

| 技能 | 上游最新提交 | 本仓库上次同步 | 结论 | 本地自定义 |
| --- | --- | --- | --- | --- |
| `cn-patent-agent-skills` | 11-22 | 11-23 | tree 相同，无需更新 | 无 |
| `gzh-design` | 10-21 | 10-26 | 已包含上游，无新内容 | 文末二维码 3 个文件 |
| `md2word` | 10-18 | 10-19 | 已包含上游，无新内容 | 抬头/GBK/页脚/2word 共 15 个文件 |
| `patent-download` | 08-05 | 10-02 | tree 相同，无需更新 | `config/.env` 私有配置 |
| `qu-ai-wei` | 11-30 17:19 | 11-30（`f1914979`） | **有新提交** `537d09d`、`4ed6953` | 平均片段长度 3 个文件 |
| 三个 `ip-practice-workbench-skills` 技能 | 11-25 | 11-30 | tree 相同，无需更新 | 无 |

只剩 `qu-ai-wei` 需要同步。上游两个提交改了 `SKILL.md` 与 `tests/zhuque-smoke.md`，
其中 `SKILL.md` 的段落与本地“平均片段字数 >=10”定制重叠，需要手工合并而不是整份保留本地版。

## 重要约束

- 沿仓库约定的顺序：① fork 追平原作者 → ② fork 同步进本仓库。
  `scripts/sync_upstream_skills.py` 是 Actions 专用路径，跳过 fork，不能单独用它收尾。
- 不手敲 `git subtree pull`（必须保持 `--squash` 一致）。
- 同步前先在临时克隆里预演，确认不会删掉本地独有文件（`gzh-design` 二维码、
  `patent-download` 的 `config/.env`、`qu-ai-wei` 的 `segment_length` 相关文件）。
- 冲突时保留本仓库版本，并在结果里如实列出被保留的文件。
- 不提交推送远端，除非用户另行要求。

## 步骤与验证

- [x] 拉平本机 `main` 与 `origin/main`。验证：`git status -sb` 显示与 `origin/main` 一致。
- [x] 逐技能比对上游 tree 与本地 tree，并做基线三方比对。验证：见上表。
- [x] 在临时克隆中预演 `scripts/sync_upstream_skills.py`。
      结果：返回 0；只有 `qu-ai-wei` 更新，`SKILL.md` 冲突并整份保留本地版。
- [x] 在真实仓库执行同步，并把上游 `SKILL.md` 新写法手工并入本地定制版。
      结果：提交 `6115a62`（subtree）、`ce6ed77`（registry）；`tests/zhuque-smoke.md` 已等于上游；
      与上游相比仅剩两段平均片段字数内容。
- [x] 更新本地账 [docs/skills/qu-ai-wei.md](docs/skills/qu-ai-wei.md)。
      完成标准：已补“2026-12-01 并入上游句子节奏改动”一条。
- [x] 复跑测试。结果：`scripts/test_sync_upstream_skills.py` 1 项通过；`bash tests/validate.sh --local` 17 项通过。

## 当前进度

全部步骤完成，三个 fork 已追平，改动已提交。

## 下一步动作

本地共 5 个提交未推送：同步产生的 `3b561b2`（squash）、`6115a62`（subtree）、`ce6ed77`（registry），
外加手工合并与文档两个提交。是否推送由用户决定。

注意：因为冲突整份保留本地版，`registry.json` 里 `qu-ai-wei` 的 `lastSyncTree` 现在指向含本地
“平均片段字数”改动的 tree。下次上游再改这一段时，仍会以冲突形式出现，需要继续手工合并。

## 纠正：漏掉了 fork 追平这一步（2026-12-01 补充）

用户指出本仓库约定是 ① fork 追平原作者 → ② fork 同步进 myskill。
我第一轮直接跑了 `scripts/sync_upstream_skills.py`，那是 GitHub Actions 专用路径，
按设计跳过 fork（脚本注释明确写了 "It does not update forks"），所以 fork 一直没被追平。

### fork 追平结果

| fork | 状态 | 处理 |
| --- | --- | --- |
| `zhjnerv/gzh-design-skill` | 落后 2 个提交，无独有提交 | 已 `gh repo sync` 快进到 `750a50d` |
| `zhjnerv/qu-ai-wei` | 落后 9 个提交，无独有提交 | 已 `gh repo sync` 快进到 `4ed6953` |
| `zhjnerv/legal-skills` | **历史已分叉**：fork 独有 1829 / 落后 1794 | 见下 |

### legal-skills 分叉原因

fork 停在 2026-10-02（`6203418`），上游在 `ead7fe04`（feat(expert-suites): 重建分支至新 main）
重建过历史，之后一路到 12-01。fork 独有提交的作者分布里没有任何 `zhjnerv` 身份：
785 个 yangweixin、684 个 secretxierluo、300+49 个 cat-xierluo 等，全是原作者自己的旧提交。
fork 的 `skills/md2word`、`skills/patent-download` 相对上游的净差异只有
`TASKS.md`、`DECISIONS.md`（上游已主动移出并写进 `.gitignore`）。
也就是说 fork 上没有任何需要保留的内容，直接 `--force` 重置成上游即可。

### 执行结果

- [x] 对 `zhjnerv/legal-skills` 执行 `gh repo sync --force`。结果：fork `main` 与上游同为 `8eb376ab`。
- [x] 三个 fork 全部追平后，从 fork 路径重拉全部 8 个技能。
      结果：全部 `[current]`，`nothing to commit`；`gzh-design`、`qu-ai-wei` 的 subtree 已在上游同一提交。
- [x] 核对 `legal-skills` 追平的影响。结果：`b7f5bc9c..8eb376ab` 区间 `md2word`、`patent-download`
      无任何提交，本仓库这两个技能内容不变，本地定制（斯可睿抬头、`config/.env`）仍在。

### 新增待办

- [x] [docs/usage.md](docs/usage.md) 的“自动同步”一节补显眼提示：Actions 路径不追平 fork。
      本次正是因为按文档描述操作而漏掉 ① 步。
      结果：新增一段，说明完整流程要在本机跑 `skill-sync.ps1 -FromUpstream`。
