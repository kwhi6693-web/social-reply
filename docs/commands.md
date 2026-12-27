# 命令说明

[简体中文](commands.md) · [English](commands.en.md)

这份文档给宿主和维护者看。普通用户用自然语言提要求就行，不需要这些命令。安装和下载最新版见 [README](../README.zh-CN.md)。

## 本地入口

以下为宿主和维护者入口，普通用户用自然语言即可。命令均通过 stdin 接收 JSON。profile-card 成功时输出纯文本，其余结果以 JSON 输出。工具不执行输入中的代码。PRIVATE_DIR为用户授权的私有目录，必须在技能目录外。

```bash
python3 -B scripts/social_reply.py --data PRIVATE_DIR init
python3 -B scripts/social_reply.py --data PRIVATE_DIR person-add
python3 -B scripts/social_reply.py --data PRIVATE_DIR context
```

脚本路径以技能目录为基准，用完整路径运行即可，不必切换当前目录；没有 python3 时改用 python，Windows 可用 py。

首次授权保存后，可用storage-bind绑定已存在的私有目录，此后context等命令无需反复提供--data。默认定位文件在当前用户状态目录（Windows 为 %LOCALAPPDATA%），可用--binding指定另一个私有定位文件；对需要打开数据库的命令，显式--data优先，storage-bind和storage-status直接读取定位文件。绑定不包含数据库本身，也不保证换设备或清理工作区后仍能访问。

person-add输入：

```json
{"identifier":"PERSON_A","aliases":["示例对象"]}
```

context输入：

```json
{"identifier":"PERSON_A","topic":"daily","mode":"reply","custom":{"max_chars":30}}
```

context返回资料，由宿主模型继续生成成稿。不要把完整JSON展示给只要求一句回复的用户。

风格学习默认开启，只积累已核对的一对一私聊里用户发出的消息。至少两个独立事件且累计五条完全自写的消息后，全局风格才参与生成。对单人的微调只存该人物配置。学习开关和首次提示可分别关闭。重新开启后不会补采关闭期间保存的消息。见[说话风格](../references/voice.md)。

同一主题加通用规则超过32条时（2.4.0 之前是16条），会明确转STANDARD并提示先整合该主题，避免静默漏掉已批准理论。这个限制不由无关主题或人物数量触发；既有规则和私人数据不会因此删除。

| 命令 | JSON字段 |
| --- | --- |
| person-add / person-resolve / profile-get | identifier、可选aliases（未知时空列表）；或alias；或identifier |
| aliases-set | identifier、aliases、expected；保持原人物ID |
| source-add | identifier（全局为null）、kind、content；可选event_group、sent |
| claim-upsert | identifier、content、source_refs、evidence_type、confidence、reason、expected。可选 claim_id、status。支持自由文本反应，带卡号的反应使用 feedback-record。 |
| profile-update | identifier、expected、source、ops（最多 5 条带标签的变动）。一对一私聊来源传 kind（值为 chat）、bubbles（旧版 content 不采样）、event_group。见[画像记忆](../references/profile-memory.md)。 |
| suggestion-record | identifier、chat_source_id、replies、cards（没用卡时传空列表）、topic、round、event_group。每轮最多保存 10 版，绑定生成它们的聊天，记为未发送来源。 |
| feedback-record | identifier、chat_source_id、suggestion_source_id。返回 adoption、judged_by、learnable 和 user_parts。可选 groups（按连发组传判断）、result、sent_reply（文字、表情包或有序数组）、cards、suggestion_version。显式原样须有 sent_reply，回流按显式结果记，学习按原文判断，写入知识卡反应须提供 category 和 reaction。见[画像记忆](../references/profile-memory.md)。 |
| style-update | 传 chat_source_id、按顺序排列的 messages（文字、表情包或 {id, text}），可选 groups（按连发组传判断）、ops、tuning。逐条和整组对照 30 天内最近 30 个有建议的轮次，换说法或加话只学改动片段，排除关闭期重叠消息。 |
| style-notice-ack | 首次提示确认送达后传空对象。可重复确认。 |
| style-reset | 空对象。清除 SELF 风格样本、结论及所有人物微调。 |
| profile-card | identifier。输出 PROFILE 与 VOICE 两节纯文本，放在同一个复制块。 |
| card-check | identifier、content。只读核对贴回的 PROFILE v2.2 或 v2.3 卡与目标代号或已登记的别名，丢弃对象不符的 VOICE 微调。 |
| source-get / memory-list | source_id、identifier；或identifier、limit、offset |
| source-delete / person-delete | source_id，可选retain_anonymized替换摘要；或identifier、expected。两者都可选delete_samples，默认false，用户原话去关联后转成风格存档；传true则一起删除。 |
| config-get / config-set / config-reset | scope；scope、data、expected；scope、expected |
| cards-update | 空对象只预览，列出 cards_added、cards_updated、cards_retired、local_changes_kept（用户改过或删掉的内置卡片）和 local_rules_kept（用户自己新增的规则）。用户同意后传 confirmed=true 和预览里的 core_version 作为 expected_version，才会写入。 |
| core-get / core-propose | 可选version；rules、reason、可选replace_ids |
| core-adopt / core-rollback | proposal、expected_version、confirmed；或version、expected_version |
| extension-propose | scope、content、kind、source_refs、conditions；可选counterevidence |
| extension-transition | identifier、state、expected_version、confirmed；可选content（仅revised） |
| extension-rollback / extension-delete / extension-list | identifier、version、expected_version、confirmed；或scope |
| export / restore | destination；或source、destination（新目录） |
| import | 传 identifier 与 content 或用户选择的本地 path。先用 apply=false 预览，确认后传 apply=true 与 preview。可选 format、session、display_name、self_speaker、speaker_roles、group_chat、nickname_confirmed、utc_offset、fields、attachments、include_messages、claims、style_ops。见[聊天导入](../references/chat-import.md)。 |
| migrate | records；默认dry-run，apply=true才写入 |
| health | 空对象，检查数据库与外键 |
| check-reply | reply、config；只检查单条、长度和避用词。可选 style_metrics，传 context 返回的 voice_style.metrics，会多返回 style_warnings，提醒与用户平时习惯明显不同的地方，不算违规 |
| extract | archive、destination，可选预算；无需--data |
| storage-status | 空对象；只检查绑定及文件存在，不等于数据库完整性或云端持久性验证 |
| storage-bind | directory、expected、confirmed=true；expected来自storage-status的revision；不创建数据库 |
| storage-backup | destination（全新私有目录）；保存snapshot.sqlite3及recovery.json |
| storage-recover | manifest、destination（全新私有目录）、confirmed=true；校验后恢复，不自动切换绑定 |
| user-status | 可选identifier；返回有效配置、各字段来源与版本、延展开关；指定人物时附精简画像和容量提醒 |

版本号expected来自最新profile-get或config-get，不可猜测。失败按实际结果说明，不假称已保存、加载或删除。

context还可传as_of（YYYY-MM-DD），宜使用客户端当天日期；缺省UTC。临时表述的temporal提醒在缓存命中后仍更新，不修改画像或自动撤销边界。相对日期的valid_through只是由记录更新时间得出的复核参考，不能当作原消息日期；“最近”不设武断的过期天数。

“明天、下周、周末、本月、今年”等常见临时表述也保守提示核实，不推算缺少依据的期限。关键词识别不等于完整时间语义理解，宿主仍须按原文与本轮事实判断。附加时效提示后仍检查64KiB预算，超量走STANDARD整合，原结论与证据全部保留。

## 配置与延展

配置字段：language、tone、max_chars、nickname、avoid、relationship_goal、output_mode、extension_enabled、extension_generate、extension_auto_lowrisk。scope为global、SELF或人物ID。本轮custom只作用本轮；不改变历史事实。config-reset重置该范围，export包含有效配置。

延展默认关闭。extension_enabled控制应用，extension_generate控制候选生成；关闭并保留分支不改变Core。extension-delete清除指定范围的全部分支及历史。分支默认必须审核并由用户确认激活；Core导入是独立审核流程。

## 迁移与恢复

1. 保留原文档与视频。校验分卷、CRC、清单及重复项，安全解压到新的私有目录。
2. 准备私有迁移JSON：records中每项含person_id（或null）、aliases、content，可选claims字符串数组及event_group。
3. migrate先dry-run，确认映射后apply。来源按哈希去重，旧总结的自动迁移结论标unknown/pending，不假装重读原截图。迁移每项事务提交，中断可按同一映射重试。
4. 将用户确认的语气、边界和最新目标写入对应私有配置，保留原文档，不复制到公开规则。
5. export生成一致的未加密快照；restore到新目录并检查health，现有目录不覆盖。原始上传和平台备份不由本地删除操作清除。

日常备份优先storage-backup，将清单与快照一起保管。storage-recover校验大小、SHA-256、schema、数据库和外键后恢复到新目录；恢复成功后再以最新绑定版本显式storage-bind切换。原目录、旧快照与现有绑定均保留。清单校验用于检测损坏和错配，不提供加密或来源签名。仅本地保存不等于外部备份；宿主持久存储需独立成功回执和后续恢复验证。

更新技能后，知识库目录、分卷和说话方式直接生效。已有私有存储的，`context` 和 `user-status` 会用 `theory_update_available` 提示内置卡片有新版。用户说“升级知识卡”后，用 `cards-update` 更新，不会自动改。你改过、删掉或新增的理论会保留，旧版本仍可用 core-rollback 恢复。

## 更新知识卡片（维护者）

卡片只手写两处：`references/kb/` 里的完整卡片，和 `references/kb-index.md` 里对应的一行。其余由脚本生成。

1. **改旧卡**：改完整卡片。方向或情境变了，同时改目录那一行。
2. **加新卡**：用下一个没用过的编号，例如 V40，最大到 V99。在合适的分卷末尾加完整卡片，在目录同一分卷的表里加一行。一个分卷最多 32 张。
3. **停用旧卡**：把完整卡片和目录那一行都删掉。编号会自动登记为已停用，不能再给别的卡用，以前的记录照常能读。
4. 运行下面的命令。它会检查编号、分卷和必需栏目，再同步基础理论和 README 里的卡片数量。

```bash
python3 -B scripts/update_cards.py
```

5. 有问题时会列出是哪张卡、缺什么，不会写入任何文件。改好再运行，直到显示 `passed`。
6. 写进 CHANGELOG，升版本号，按「发布步骤」发布。只改旧卡时，自动检查通过、维护者看过示范句就够；新增卡片时，再请另一个能看视频的模型对照原视频复核一次；改了回复规则，才在三个 App 里实测。

从视频整理卡片时守住三点，研读笔记不放进仓库：

- **聊天保真**：关键原话照抄。看不清、打码和断开的地方照实标出，不补；字幕和截图不一致时，以截图为准。
- **对上字幕**：写明讲解人自己说的用意，自己推测的要标明。
- **写进卡片**：“视频原意要点”放原话和“他的用意”，隐去能认出真人的信息；示范句另写，不照抄。

完整卡片的格式：

```markdown
## V40 一句话标题

- **来源**：从哪里总结的
- **情境线索**：对方说了什么、做了什么时用
- **回复方向**：
  1. 先做什么
  2. 再做什么
- **不要这样**：常见的错误回法
- **改写示范**：
  - 对方：“……” → AI 味：“……” → 自然版：“……”
```

示范句不要用测试题里的句子，也不要写真实聊天和真实姓名。

## 维护与验证

在仓库里运行。安装包不含这些维护工具和测试目录。

```bash
python3 -B scripts/validate_skill.py
python3 -B -m unittest discover -s tests -v
python3 -B scripts/benchmark.py
```

Benchmark 测量本地上下文准备：SQL 读取、逻辑数据文件、字节数和可用的 token 计数。宿主首 token、计费 token 与完整模型生成延迟若不可观察，标未验证，不用本地毫秒数替代。

匿名测试题在仓库的 tests/scenarios.json，用来在目标宿主验证回复质量。互评结果见 [互评与验证记录](validation.md)。

## 生成安装包

先提交，再从该提交生成。脚本只用 Python 标准库和 git 命令，未提交的改动不会进入安装包。

```bash
python3 -B scripts/build_release.py --commit HEAD --output OUTPUT_DIR
```

OUTPUT_DIR 须是仓库以外的空目录或新目录。会生成 4 个文件：

- 通用包 `social-reply-v版本号.zip`：根目录为 social-reply/。
- Gemini 包 `social-reply-v版本号-gemini.zip`：SKILL.md 在最外层，去掉 .git 开头的文件、.github、agents/ 和 .svg，LICENSE 改名 LICENSE.txt 并同步包内链接。其余文件内容相同。
- `SHA256SUMS.txt` 和 `manifest.json`：两个包的校验值和文件清单。

文件时间取 CHANGELOG 首条日期。同一提交重复打包，结果逐字节相同。发布日期有变时，先改 CHANGELOG 首条日期并提交，再重新打包。

## 发布步骤

README 会先写上新版本号，而“最新版”链接要到发布后才会更新。所以合并和发布要连续做完，做不到就先别合并。

1. 在 PR 里填好补测结果，把 CHANGELOG 首条日期改成发布当天。确认 CHANGELOG、README 和 docs/validation.md 的本版内容里没有“待补”。
2. 等三系统 CI 全部通过，确认未关闭的 issue 为 0，再合并。
3. 立刻用合并后的提交运行 build_release.py，标签 `v版本号` 也打在这个提交上。
4. 发布 Release 并设为最新版，附上生成的 4 个文件。
5. 打开最新版链接，确认版本号正确。下载两个 zip，与 SHA256SUMS.txt 核对。

发布失败时先补发布。短时间内补不上，就把 README 的版本改动退回，避免用户照着新说明下载到旧版。

公开包仅含通用规则、工具和文档。真实资料、私有数据库、导出、凭据、机器路径、私人定位和原工作区 Git 历史均不进入发行包。自动扫描仍需人工审阅。
