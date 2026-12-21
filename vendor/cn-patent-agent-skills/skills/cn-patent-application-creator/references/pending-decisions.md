# 待决文件

## 原则

进入撰写之后，判断题不让流程停住。脚本采用保守默认，把问题留在 `pending_decisions`。人可以之后再改主意。只有产物本身无效或不安全时才硬阻断。

材料没有写明公开或优先权时，不生成这类待决。用户自己写明已公开或要主张优先权，才保留对应问题。CNIPA 官方库人工检索未完成只留一条流程待决。权利要求、说明书或其他事项里不要再写“CNIPA未检索”，也不要据此再写一遍新颖性、创造性不能下结论。权项问题必须只看该段文字就能决定是否保留该权项。

人读和人改的文件只有一份：与最终专利申请文件放在同一目录的 `待决文件.md`。审稿版 docx 里对应的待决内容以 Word 审阅批注形式存在（默认批注人 `Mr.Smith`），两者同步维护；待决文本一律使用区别特征名称，不暴露 `F000` 这类内部代码。

三份 JSON 的机读结构：`references/pending-decisions-schema-v1.json`（汇总清单）、`references/pending-resolutions-schema-v1.json`（人工回读）、`references/pending-application-evidence-schema-v1.json`（落实证据）。

## 三种载体

1. **JSON**（`pending-decisions.json`，[`cn-patent-pending-decisions/v1`](pending-decisions-schema-v1.json)）
   机器汇总。`decisions` 只放仍要在审稿版挂批注的事项，字段与旧消费者兼容。人的决定写入并列的 `resolutions`，但已决定不等于已落实：
   - `resolved`：人写下了可以执行的决定，包括采纳默认、选中备选或修改指示。
   - `applied`：这件事可以收掉。采纳默认时，内容指纹没变，而且已采用默认仍是当前稿做法。选中备选或写下修改指示时，必须另有[落实证据](pending-application-evidence-schema-v1.json)。证据把案号、决定、内容版本和当前源稿哈希绑在一起，只证明声明指向这些字节，不证明文字已经在语义上改入文书。
   没有落实证据的选择和指示仍留在 `decisions`。不要把这份 JSON 交给人当待决清单来改。
2. **`待决文件.md`**
   必须用 `--docx` 指向最终申请文件。脚本只把这份 Markdown 写到该 docx 的同目录，文件名固定，不能改成别的清单名。`--allow-detached` 只给测试用。可传入 `--feature-ledger` 自动把上游报告里的 `F000` 内部代码替换为区别特征名称；若仍残留未映射代码则拒绝退出码 3。
3. **审稿版中的 Word 审阅批注**
   只在组装审稿版时写入，不写进源稿，也不改变正文排版与分页。`assemble_application_docx.py --copy review --pending-decisions` 读取 `pending-decisions.json`，在对应段落挂载标准 OOXML 审阅批注（默认批注人 `Mr.Smith`，可通过 `--comment-author` 覆写）。每条批注必须同时写出位置、问题、当前稿已经采用的做法和全部备选。审稿人只看批注就能选择，不必打开 `待决文件.md`、审查报告或其他来源，也不必对照 `Dnnn`。批注不写编号，也不得包含 `F000` 特征代码。
   `claim`、`specification`、`abstract` 挂载到对应段落。摘要一级标题上残留的旧编号 `【待决-Dnnn】` 仍并入摘要正文。`application` 能对应到某项权利要求或说明书标题时，挂载到该处；其余 `application`，以及 `process`、`ledger`、`drawing`、`review` 中不能对应到具体权利要求的，挂载到权利要求1首段。问题里写明了权利要求项号的台账或审查事项，也挂载到该项。
   问题、当前稿做法或备选缺失，这些文字里再嵌套 `【】`，或含裸露 `F\d{3}` 代码，组装直接失败。`dc:title` 和默认文件名去掉待决内容。提交版不写入任何审阅批注，并剥离源稿里残留的 `【待决-Dnnn】` 和完整的 `【待决】…【/待决】`。组装器不读 `待决文件.md`，所以改 Markdown 不会自动改 docx。

## 人怎么改

只改每条的「决定」和「标注」。不要改编号、键、位置，不要删 `<!-- item:` 边界。

- `未决`：仍按已采用默认，标记和黄底都留着。
- `采纳默认`、`维持默认`、`同意默认`、`接受默认`：认可当前稿。内容版本没变，且文件里的已采用默认仍是当前稿做法时，记为已落实，审稿版不再插黄底。
- `选择：` 后面的文字必须与某一条备选逐字相同。这只是决定，不能因为内容版本没变就当成已落实。源稿按该备选改完并提交落实证据之前，决定文字、活动清单和黄底都留下。要维持当前稿，应写采纳默认。
- `暂缓`、`暂缓决定`、`先不决定`、`稍后决定`：决定已记下，但仍留在活动清单里，黄底保留。
- 其他文字，或者「决定」之外又写了「标注」：这是给第二轮的修改指示。脚本不会自己改权利要求或说明书。没有落实证据时黄底仍留着，指示文字也不要删。

再生成时按「键 + 位置」找回原编号和这两节。已经落实的决定还要核对「内容版本」：它是问题、已采用默认和备选的哈希。这三项有实质变化时，旧决定失效并重新打开，不因为 key 还在就继续当作已落实。选择或指示还没落实时，不要因为没落实就把「决定」清掉。已经用过又消失的编号写进「已退出本轮机器清单」，不拿去标新问题。

条目的开始和结束标记必须成对、不嵌套、不重复。只损坏其中一条、交换结束标记、编号重复或尾部残缺时，脚本停止覆盖，原文件字节保持不动，不用已经解析出来的那一部分重建全文件。

## 第二轮

用户改完 `待决文件.md` 之后，先读决议，再改申请文件源稿，最后重装 docx：

```bash
python3 "$ROOT/scripts/run_python.py" \
  "$ROOT/skills/cn-patent-application-creator/scripts/read_pending_file.py" \
  --pending-file "<最终申请文件同目录>/待决文件.md" \
  --output "<案件目录>/待决决议.json"
```

[`read_pending_file.py`](../scripts/read_pending_file.py) 只产出 `cn-patent-pending-resolutions/v1`，法律效力是 `ADVISORY_ONLY`。它不修改四文书，也不判断技术方案对不对。回读里的 `applied` 永远是 false；`resolved` 只表示人写过决定，不核对源稿。

然后只处理决议里写明的条目：

- `accept_default`：源稿维持已采用默认。源稿里若还有对应旧编号 `【待决-ID】`，删掉它。重新汇总时，内容版本未变且已采用默认仍是当前稿做法的，条目不在 `decisions` 里，审稿版不再插黄底。
- `choose`：按选中的备选改 `target.locator`。只改待决文件不会落实。源稿改完后，用 [`collect_pending_decisions.py --application-evidence`](../scripts/collect_pending_decisions.py) 提交落实证据。案号、决定、内容版本和源稿哈希都对上，才移出 `decisions`。没提交证据，或哈希对不上，决定留在活动清单里。
- `instruct`：只改该条 `target.locator` 指向的工作副本，按 `instruction` 落笔。和 `choose` 一样，没有绑定当前源稿的落实证据就不要当成已落实。指示含糊就保持标记，不要猜技术事实。黄底仍留着。
- `defer`：人暂缓。不要改源稿，黄底留下。
- `unresolved`：一个字都不要为了“干净”而改，标记和黄底留下。
- `option_unmatched`：不要当成已经选中某个备选。
- 已退出条目如果还带着标注，先确认旧标记是否还在源稿里，再决定留或删，不要把编号套到新问题上。

改完源稿后重跑受影响的验证器，再用同一个 `--docx` 重新汇总。人写过的决定和标注必须还在。然后重装审稿版和提交版。流程计划里把 `pending-round` 从 `waiting` 改为开始；改过的上游步骤用 `reopen --cascade` 打回未完成。

## 落实证据

只用于把不同于当前默认的 `choose` 或 `instruct` 收进已落实。合同是 [`pending-application-evidence-schema-v1.json`](pending-application-evidence-schema-v1.json)。[`collect_pending_decisions.py`](../scripts/collect_pending_decisions.py) 用 `--application-evidence` 读取。

证据要同时满足：`case_id` 等于 `--case-dir` 的目录名；`content_version` 等于当前问题、已采用默认和备选的指纹；`resolution`、`decision_text`、`selected_option` 和 `annotation` 与待决文件里的决定一致；`sources` 里每个相对路径都在案件目录内，且 `sha256` 等于该文件现在的字节。缺一项就整份证据拒绝，待决文件保持原字节，事项也不标成已落实。

不要只写 `applied: true`。哈希对上，只说明这份声明绑定的是当前源稿；脚本不读权利要求或说明书的含义，也不据此判断选择已经做对。绑定写入待决文件后，下次汇总会重算这些哈希。源稿字节变了，决定仍留着，但回到待落实。问题、已采用默认或备选变了，事项重新打开，原来的决定改记到「失效决定」，不删记录。

## 字段

- `id`：`D001` 这种编号，刷新时不重排已有条目。
- `key`：稳定机器键，去重用。
- `source`：`tool_id` 与 `rule_id`。
- `target.kind` / `target.locator`：作用位置。第二轮只改这个位置。
- `question`：要人决定的事。必须连同当前稿做法和备选，让人只看审稿版这一段就能选择。不要写“见某文件”“见待决文件”或只留编号。
- `adopted_default`：已经写进申请文件的保守做法。用审稿人能直接看懂的做法，不要指向另一份报告。
- `options`：可直接选择的备选，每一条都要写明选了以后稿子怎么处理。
- `impact`：保护范围、授权风险、形式、交付或证据。
- `decider`：`inventor`、`attorney` 或 `both`。
