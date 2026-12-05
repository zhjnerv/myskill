# TASK_PLAN：复核上游 Skill 更新及本地追评需求（2026-12-06）

## 目标与范围

检查 [registry.json](../../registry.json) 登记的外部/自有 Skill，核对其上游或 fork 是否在最近一次同步后发生变化；对确认有内容变化的对应本地 Skill 做针对性追评，判断是否需要进一步修改或仅记录无需改动。

## 重要约束

- 先只读核查远程 HEAD、限定路径 tree 和最近提交，避免把上游其他目录变化误判为 Skill 更新。
- 保留工作区既有未跟踪计划文件，不执行同步、提交、推送或覆盖 Skill 内容。
- 对本地定制与上游变化做三方比较；无法确认兼容性时记录为需人工审阅，不擅自覆盖。
- 追评结论需给出对应文件、审查依据和验证结果。

## 步骤与验证

- [x] 读取仓库规则、现有同步计划、当前分支和工作区状态。
- [x] 读取 registry 与各外部 Skill 的同步基线，确定检查清单。结果：9 个登记项；8 个同步项，`choice-oracle` 为自研。
- [x] 查询上游/fork 最新提交及限定路径 tree，筛出同步后新增内容。结果：各同步项的本地 tree 均已包含上游最新 Skill 路径内容；最近一次同步之后没有新的上游 Skill 提交。`cn-patent-agent-skills` 最新提交 `70ef58a`（2026-11-21）已包含；`qu-ai-wei` 最新提交 `4ed6953`（2026-11-30）已在 12-01 同步；IP 实务三项最新提交 `93062ad`（2026-11-25）已在 11-30 同步。
- [x] 对有新增内容的本地 Skill 做差异追评；确认无新增的记录无需追评依据。结果：
  - `cn-patent-agent-skills`：`scripts/verify_package.py` 通过；`skill-lint` Harness batch 7/7 PASS；安全扫描仅报告既有 subprocess/环境变量能力（0 critical/high）。pytest 在补齐隔离依赖后，排除外部 Draw.io 严格校验器相关夹具、包边界受测试生成 `uv.lock` 影响的测试后为 400 passed、2 skipped；完整运行另有 4 failures 和 23 errors，失败集中在 Draw.io 正例被当前 `drawio-skill` 以 `W-DECISION-EXIT` 判为严格失败，以及临时 `uv.lock` 污染包边界。同步前版本在同一环境复现同一附图失败，故暂不能归因于本次上游提交；保留为兼容性追评项，不直接改包。
  - `qu-ai-wei`：`tests/validate.sh --local` 通过（25 manifest/fixture、17 回归、包检查和触发词检查）；Harness PASS；安全扫描无高危，测试脚本的 subprocess/文件写入为测试能力。
  - IP 实务三项：`cn-patent-fast-track-screener` 25 tests passed，`cn-office-action-prior-art-collector` 23 tests passed，商标推荐器暂无 unittest 测试用例（退出码 5）；三个 Harness 均 PASS。商标 Skill 安全扫描提示未声明 filesystem 权限及测试清理目录，属于需后续改善的中风险文档/测试卫生项，不是本轮上游漂移。
- [x] 汇总结论并核对计划内链接与工作区状态。结果：上游/fork 的最新 Skill tree 均与本地登记基线一致；未发现需要立即同步的 Skill。需要后续追评的只有两项：① 专利附图生成器与当前 `drawio-skill` 严格 lint 的兼容性；② 商标推荐器补充权限说明并为其增加可执行回归覆盖。工作区仅保留本轮和此前的未跟踪计划文件。

## 当前进度

远程更新盘点、三方 tree 比对和针对性静态/动态追评均已完成。

## 下一步动作

无需执行同步；如继续处理，应单独建立附图 lint 兼容性和商标推荐器权限/测试补强任务。
