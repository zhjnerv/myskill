# qu-ai-wei 本地账

## 2026-12-22 合入上游 v0.12.0 并保留本地节奏要求

- 问题：原作者已发布 v0.12.0，本地其余文件已由自动同步带入，但 `SKILL.md` 因与本地平均片段字数要求发生冲突而整份保留旧版。
- 范围：[SKILL.md](../../skills/qu-ai-wei/SKILL.md) 与 registry 同步基线。
- 非目标：不移除本地平均片段字数要求，不修改上游其他文件，不向上游提 PR。
- 改动：采用上游 v0.12.0 的 `SKILL.md` 新结构和改写规则，并把本地平均片段字数 >=10 的定义、排除项、豁免条件及 `segment_length.py` 用法迁入新结构；registry 的 `lastSyncTree` 更新为合并后本地 tree。
- 证据：原作者与 fork 均为 `7489e169`；Skill tree 为 `721e83c751a517b5ce16fb0fe434d6165bedbabf`，版本 `0.12.0`；`bash tests/validate.sh --local` 通过（64 个案例、39 项测试、package checks）；`git diff --check` 通过。
- 遗留：原作者 `SKILL.md` 保持其上游内容，叠加本仓库平均片段字数要求；尚未推送到 `origin/main`。
- 流程记录：仓库的 Actions 同步器已将 subtree 记录前移到上游 HEAD，却因冲突整份保留旧 `SKILL.md`。本次将更新后的文件纳入 subtree 分割历史并重建 registry 基线，后续同步可从当前内容继续。

## 2026-12-01 并入上游句子节奏改动

- 问题：上游 11-30 的 `537d09d`、`4ed6953` 改了 `SKILL.md` 与 `tests/zhuque-smoke.md`，其中重写步骤的段落与本地“平均片段字数 >=10”定制落在同一位置，自动同步只能整份保留本地版。
- 范围：[SKILL.md](../../skills/qu-ai-wei/SKILL.md) 的重写步骤与全文复扫两处。
- 非目标：不删本地平均片段字数要求；不改上游测试记录与本地上游账；不向上游提 PR。
- 改动：采用上游的“语境清楚时可省略重复主语、完整句不硬拆、不把陈述改成设问”表述，替换原先的“打破等长句和同构段落”一句；复扫项改为上游的“句段节奏是否符合内容和作者声口”，保留本地“复核平均片段字数”一项。
- 证据：`tests/zhuque-smoke.md` 已与上游 `4ed6953` 一致；与上游 `SKILL.md` 相比只剩两段平均片段字数内容；`bash tests/validate.sh --local` 通过（25 个案例、17 项测试）。
- 流程更正：第一轮误用 Actions 专用脚本，跳过了 fork 追平。已把 `zhjnerv/qu-ai-wei` 追平到 `4ed6953`，再从 fork 路径重拉，结果 `[current]`。
- 遗留：上游把“平均片段字数”视为可选，本仓库仍作为交付要求，两者后续再改动时仍需手工合并同一段。

## 2026-11-02 平均断句长度

- 问题：连续碎句使正文节奏机械；既有 [需求](qu-ai-wei-average-segment-length.md) 要求普通正文平均片段字数 >=10。
- 范围：[SKILL.md](../../skills/qu-ai-wei/SKILL.md) 的重写与复扫步骤；新增 [统计脚本](../../skills/qu-ai-wei/scripts/segment_length.py) 和 [计数测试](../../skills/qu-ai-wei/tests/test_segment_length.py)。
- 非目标：不新增事实、不改变声口或受保护文字；不要求每句等长，不修改上游版本、账本和 registry 同步基线。
- 改动：五种断句标点、段末片段、排除范围、按全文片段加权计算及不适用情形均明确；脚本仅对已筛选的 UTF-8 纯文本计数，不自动判断保护边界。
- 证据：8 项计数/CLI 测试通过，skill-creator `quick_validate` 通过。skill-lint 静态安全扫描没有 high/critical；命中均为原有测试文件中的 `eval` 字样或本次测试的固定参数子进程调用，已核实未新增运行时命令执行、外联或写文件行为。
- 遗留：模型的全文改写质量和多轮遵循稳定性不由计数通过保证。
- 回退：撤回本次 SKILL.md 段落及新增脚本/测试；安装副本保留修改前备份。
