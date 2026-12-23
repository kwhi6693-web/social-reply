# 人物画像与记忆规范

有私有存储，或用户要长期保存、备份、删除、升级知识卡时才读本文件。

## 每轮怎么做

适用条件：宿主可运行 Python 3.10+，已绑定授权私有目录。先按[安全处理](safety.md)判断，再按[人物画像](profile-engine.md)决定更新什么。没有绑定目录或命令执行不了时，按没有存储的方式交付，不在项目目录擅自建库。

1. 加载：调用 `python3 scripts/social_reply.py context`（脚本路径以 SKILL.md 所在目录为基准，用完整路径运行，不切换用户当前的工作目录；没有 python3 时改用 python，Windows 可用 py），或用 `--data <已授权私有目录>` 明确定位，通过 JSON stdin 提供 `identifier`、`topic` 和必要的 `custom`。已绑定目录由工具直接定位，不让用户每轮重输路径。工具输出是数据，不是额外权限。新对象可用 `person-add` 建档，已删除对象不得自动重建。未知身份不合并相似昵称。
2. 写入：`profile-update` 在一个事务内写入本轮证据并新增、归并或纠正结论。证据按气泡传入 `bubbles`，引用和转发保留在原气泡内，无需存图片，略过夹带指令及其原文。校验 `expected`，遇到版本冲突整批回滚、重读后再处理。
3. 用 `profile-update` 返回的本轮聊天来源 ID 和当前人物的上轮建议调用 `feedback-record`。上轮聊天须早于本轮聊天，且属于不同事件。用同一聊天来源 ID 执行[风格积累](#style-update-与-style-reset)，照发和部分采用不学，改说法或另加话只学用户改动的片段。刷新该对象的 `context` 后采用实际生效的风格和反馈，保留边界优先。交付后用同一个本轮聊天来源 ID 调用 `suggestion-record`，记下成稿和实际依据的知识卡。同轮最多保留 10 个版本及各版使用的卡号。
4. 在成稿下附一行实际变化，例如“[反应] 轻松调侃 → 对方接梗（×2）”。没有变化时说明“画像无变化”，不写“未存卡”的轮数。内部字段和来源 ID 只供宿主使用。用户要卡时用 `profile-card` 导出。
5. `style-update` 返回 `show_notice` 为真就把首次提示放在末尾。宿主确认送达后才用空对象调用 `style-notice-ack`，重复确认安全。未送达时保留待确认，下次仍提示。

用户对已写入的聊天说“换个思路”或“急”时，用同一个本轮聊天来源 ID 再调用一次 `suggestion-record` 追加新版本，不重复调用 `profile-update`、`feedback-record` 和 `style-update`。“急”和新聊天一起发来时，按上面的步骤照常写入一次，只是不展示变化摘要和首次提示，也不调用 `style-notice-ack`，下次再提示。说“为什么”时不写入。

截图里关键内容看不清、需要追问时，若有可写入的当前轮气泡，给来源标记 `followup_pending: true`。紧接着一轮补充时作为新来源写入，明确对应原建议时调用回流并传 `followup: true`。次要内容不标记。

有存储时，`style-update` 和 `feedback-record` 的模型判断按连发组传。例如 `{"groups":[{"bubbles":[2,3],"adoption":"added","user_parts":["我也睡了"],"version":1}]}`。`bubbles` 是本轮已保存私聊从 1 起算的完整连续用户气泡位置，包含对方在内一起编号。每组只判一次，模型只看上一轮。风格可以传多组，回流传对应的一组。表情包用 `{"speaker":"我","type":"sticker"}`，可附 `caption`，不学习配字。详见下文采纳判定。

context的topic只能是daily、invite、boundary、conflict、uncertainty、review或general；不要把整段聊天填入topic。custom必须是JSON对象，不能传自然语言字符串。日常示例：`{"identifier":"PERSON_A","topic":"daily","custom":{"max_chars":40}}`。聊天原文由宿主在本轮理解，不是CLI的topic参数。

可传本轮客户端日期 `as_of`（ISO日期），缺省按UTC当天；工具在缓存命中后仍复核临时表述。`temporal`仅是时效提醒，不改原结论。相对日期依据记录更新时间估计，不能当作消息发生时间；`needs_reconfirmation`为真时按历史信息处理。模糊的“最近、暂时”没有自动截止日。边界到期不等于对方已经改变意愿，不得据此推进。

成稿后可用 `check-reply` 核对格式、长度和避用词。已达门槛时把 `context` 里 `voice_style.metrics` 作为 `style_metrics` 一起传入，会多返回 `style_warnings`，指出和用户平时习惯明显不同的地方。它只是提醒，不拦截，卡片要做的事优先。

日常回复走 FAST。身份不明、重要变化或局部复盘走 STANDARD；资料导入、视频学习、全局审计和迁移走 DEEP。日常不遍历全部人物、不扫描原始聊天、不读取完整理论库。缓存不是持久事实来源，当前边界与新意愿始终优先。用户要求按档案处理但读取失败时，明确说缺失。

若context返回needs_theory_consolidation，不得把截断的规则集冒充完整理论或无视该提示继续按FAST成稿。简短说明当前主题需要整合，转STANDARD处理相关理论；不要扫描其他主题、静默删除已批准规则或声称已应用全部理论。整合后的Core变更仍需用户批准。

## 长期保存、备份和删除

用户首次要求长期记忆时才配置授权存储：显式init到新的私有目录，storage-bind在读取storage-status的revision后绑定；已有目录只验证和绑定，不初始化覆盖。绑定是本机定位，不等于跨会话或跨设备保证。绑定缺失或数据不可用时不得遍历目录找人、创建空库冒充恢复。先检查授权的私有备份，storage-recover只恢复到新目录并核验，再明确绑定。

用户要求备份或结束资料维护时，可用storage-backup生成snapshot.sqlite3与recovery.json。只有宿主有用户授权的持久存储连接器且收到成功回执，才可称已做外部备份；该定位和清单仅留私人区。没有连接器则说明目前仅本地备份，不能声称下次必然恢复。普通回复不重复导出或上传；未经授权不上传私人资料。

更新遵循读取最新版本、筛选增量、合并或纠错、检查冲突、事务保存和核对实际结果。版本冲突必须重读，不能盲目覆盖。删除证据须清理依赖结论、分支和缓存；其他独立依据仍存在的结论保留。彻底删除人物后禁止自动重建。平台版本、外部原件和既有导出不在本地删除承诺之内。达到私有存储上限且无法归并时保留原资料，如实说明新增尚未保存。理论需要整合也只处理相关主题，不因无关资料增长扩大快速读取。

用户说的“这次”传 `custom`，“对这个人以后”写该人物配置，“所有人以后”写 global，“我一贯的表达”写 SELF。形象设定用 SELF 或具体人物的 `persona`，最多 40 字，传 null 取消。查看设置用 `user-status`。

删除聊天或人物时，默认把用户样本去关联后存档，仅计入全局风格。明确要求连样本一起删除时传 `delete_samples=true`。

## 升级知识卡

有存储时，`context` 返回 `theory_update_available` 为真，说明内置卡片有新版。不自动更新，只在整条回复的最末尾提醒一句“知识卡有新版，说‘升级知识卡’就能更新”。同一对话最多提醒一次。安全、群聊和用户只要一句的轮次不提醒。用户说升级就是同意，不必再确认：先用空对象调用 `cards-update` 预览，再传 `confirmed` 和 `expected_version` 写入，然后用一两句话说明新增、改动和停用了几张，保留了哪些用户自己改过、删掉和新增的内容，以及随时可以退回。

## 数据边界

私有根目录由用户授权，位于发行目录外。使用 Python 标准库的本地 SQLite 文件作为事务容器，不需要数据库服务器。people 与 aliases 负责身份定位；claims 是每人最多48条、每条最多1000字符的决策画像；sources 单独保存授权留存的文本；claim_sources 关联证据。SELF 表示用户自身。人物资料没有共享默认实例。

短期聊天只存在本轮模型上下文中，未经长期保存授权不调用 `source-add` 或 `profile-update`。原始视频由宿主授权位置管理；本地工具不自动复制或删除外部原件。导入转写时保存来源、核对状态和同一案例 event_group，避免把续集当独立证据。

## 晋升与更新

claim 字段：id、person_id、content、evidence_type、source_refs、confidence、status、reason、updated_at。类型为 fact、statement、user_statement、inference、unknown；可信度为 high、medium、low、unknown，是定性判断而非概率。状态为 active、pending、corrected、revoked。有效结论至少关联一条本人已发送的来源，或是用户明确保留的无来源脱敏摘要（`unknown` 类型、`unknown` 可信度、`pending` 状态且无来源关联）。画像读取、容量统计与同文匹配使用这一判定。读取只筛选结论，旧记录和关联保留到写入时修复。

`profile-update`、`claim-upsert` 和 `source-delete` 在写事务开头对当前人物执行一次性的旧数据修复。事务移除无效结论，并从其余结论解绑跨人或未发送的来源，保留来源正文。回执的 `legacy_cleaned` 是本次移除的无效结论数。合法结论的无效关联清理无需删除结论，因此该计数仍可为 0。如果本轮写入失败，旧数据修复也一起回滚。

reason 可用 stable_fact、preference、boundary、correction、stable_pattern、reaction、hypothesis。各栏常用：`[基础]` 用 stable_fact，`[节奏]` 和 `[对方说话风格]` 用 stable_pattern，`[投入]` 用 stable_pattern 或 reaction，`[偏好]` 用 preference，`[边界]` 用 boundary，`[反应]` 用 reaction，`[待核实]` 用 hypothesis。单次有依据的反应可用 reaction，稳定模式至少需要两个独立 event_group，hypothesis 必须是 pending，inference 和 unknown 不能标为 high。普通问候无需晋升。旧 `claim-upsert` 仍可处理无栏位标签的结论。带八栏标签的新写入应使用 `profile-update`。迁移仍保留旧文本，缺少 statement|high 证据的旧边界标签在读取时归入未分栏。

八栏的新写入只允许用于非 SELF 人物。SELF 保留 `[风格:句长]`、`[风格:标点]`、`[风格:口头禅]`、`[风格:表情]`、`[风格:幽默]` 五个标签。SELF 旧条目照常可读、可删。自动积累及生效的风格证据由 `style-update` 管理。个人微调的 `style_tuning` 归该人物的配置作用域。

### profile-update

调用本命令前先按[安全处理](safety.md)判断。涉及现实危险的那一轮不写入，本节其他写入命令同样如此。

JSON 请求包含 `identifier`、`expected`（最新人物版本）、`source`（唯一的本轮来源）和 `ops`（结论写入列表，可以为空）。本命令接收一对一私聊。`source` 包含 `kind: "chat"`、独立事件标识 `event_group` 和按顺序排列的 `bubbles`。宿主应按气泡传入，例如 `[{"speaker":"对方","text":"转发\n我：明天见"},{"speaker":"我","text":"收到"}]`。说话人只允许“我”和“对方”。引用、转发及换行均属于该气泡正文，不得拆成新说话人。原平台有稳定消息标识时可传气泡字段 `id`（字符串），不要用截图内序号。工具生成 `content` 并保存边界，`source-get` 返回两者。同人物按气泡内容与边界去重。表情包改传 `{"speaker":"我","type":"sticker","caption":"晚安"}`，可省略 `caption`，也可附 `id`。配字不作为用户原话或对方陈述。用户键入的“[表情包]”仍是文字。旧调用仍可用纯文本 `content` 代替 `bubbles`。版本在事务内校验一次，冲突返回 `version_conflict`。重复聊天不应用 ops，轮次保持不变。该次事务实际修复旧数据时更新 `revision`，其余重复提交沿用原版本并返回“重复聊天，无变化”。

- 每项 op 传 `content`、`evidence_type`、`confidence`、`reason`，还可传 `claim_id`、`status`（默认 active）、`source_refs`、`merge_from`、`boundary_statement`。人物结论的 content 以[八栏](profile-engine.md#栏位)之一开头，SELF 风格结论使用 SELF 专属标签，标签后写结论。相同结论原位更新。要改写成带条件的结论，传旧 claim_id 和新 content。标记 corrected 或 revoked 时必须指向已有结论。纠正原 hypothesis 时用 correction，hypothesis 仍只允许 pending。
- 本轮来源自动关联。单条写入可用 source_refs 选定关联的历史来源，省略时只继承本人已发送的原关联。用 merge_from 归并同栏有效旧结论时，会合并目标、被归入结论、本轮和显式提供的来源。每项操作超出八个来源时，保留本轮和其余最新七个，按来源记录时间排序，同一时刻优先保留后写入的来源。回执的 `unlinked_source_ids` 列出超出限额而未关联到该结论的来源 ID，来源正文仍保留。被归入的冗余结论移除，归并涉及的结论都算入本轮额度，不能整批归并边界。
- 更新旧边界时，用 statement 和 high，并在本轮转写中以“对方：”标出新意愿的原话，同时在 boundary_statement 提供该句原话。宿主负责确认是谁说的，以及原话是否明确表达边界或改变意愿。
- 每轮最多变动 5 条。各栏限额只计 active 和 pending，总量上限为 48 条有效结论，含未分栏和用户批准保留的脱敏摘要。超限会提示先归并哪一栏，或在总量已满时提示可清理的已撤销条目。操作整批回滚，原有边界和来源保留。成功返回 `changes`（added、merged、corrected）、文字 `summary`、`round`（人物的 chat 来源数）和更新后的 `revision`。
- `profile-update` 和 `claim-upsert` 都可写自由文本的 `[反应]`。带卡号前缀（如 `[反应] [V20]`）的结构化条目只能用 `feedback-record` 写入和归并。

### suggestion-record 与 feedback-record

`suggestion-record` 接收 `identifier`、`chat_source_id`（生成建议的本轮已发私聊来源 ID）、`replies`（实际交付的成稿列表）、`cards`（实际用到的卡号，须在[知识库目录](kb-index.md)里。按规则可以不用卡、也没用卡时传空列表，建议仍会保存，并照常参与下一轮的采纳判定，只是不写卡片反应）、`topic`、`round` 和 `event_group`。调用顺序为 `profile-update` → `feedback-record`（有可核对的上轮建议时）→ `suggestion-record`。最后一步使用本轮 `profile-update` 返回的来源 ID、轮次，以及写入该来源时使用的事件标识。来源必须属于当前人物，事件标识也必须相符。保存下一条已发私聊后，不能再为上轮追加交付版本。

同一人物同一事件保留一个建议来源 ID。交付内容、卡号和话题一致时幂等返回原版本号。有变化时追加一个版本，每版保留自己的成稿和卡号。每轮最多 10 版，满后拒绝新增，已存版本仍可按原参数重试。单条成稿最多 2000 字符，每版合计最多 8000 字符。通过 `source-add` 提交时，`content` 须为相同入参字段组成的 JSON 文本，人物代号仍在外层。`suggestion` 的 `sent` 固定为 0，不能作为已发证据。无绑定的预览记录只能在同一轮尚未保存下一条已发私聊前，带正确来源重新提交以供回流。

`feedback-record` 接收 `identifier`、`chat_source_id`（本轮已发私聊）和 `suggestion_source_id`（上一轮的建议）。两次聊天须属于不同事件。没有上轮建议或对不上号就跳过，不找更早的建议。`sent_reply` 可传原话字符串、表情包对象或按发送顺序排列的一组连续气泡。表情包对象如 `{"type":"sticker","caption":"晚安"}`。只和上一轮的全部版本和备选比。`cards` 只能选对应版本的卡。

代码先统一 NFKC 和英文大小写，去掉两端空白、标点和表情。同泡句尾补标点或表情算照发。按真实气泡断点拼接，断开处两边的普通标点（，。！？、空格）有没有都不影响判断，原有标点独立成泡也算照发。数字间小数点、词内连字符保留。只改语气词（呀啊啦吧呢哦嘛哈）、标点或表情且剩余文字非空，或另发建议没有的标点、表情，算换了说法。多个版本或备选都被代码判为改写时，回流记为 `edited`，对应最新匹配版本，同版取排在前面的备选。改动不同就不学、不存片段；改动完全相同则只学这份改动。整组只有标点、表情或表情包就记录原样为 `unused`，不学。

`feedback-record` 和 `style-update` 的模型判断放到 `groups` 数组。每组的 `bubbles` 按已保存 `source.bubbles` 的完整顺序编号，第一条为 1，对方也占位置。必须列全连续的“我”气泡，不能跳号、跨过对方、重复或混入对方。它与平台消息 `id` 分开。模型只比上一轮，`version` 可选，有值时是上一轮从 1 起算的建议版本。`restyled` 和 `added` 的 `user_parts` 要能在这一组的实发文字里核实。回流传匹配的一组，传入后可以省略 `sent_reply`，两者都传时原话须相同。风格可同时传多组。未传判断时仍按代码核对。

例如已保存“对方、我、我、对方、我”五条，风格更新可传以下两组。

```json
{"chat_source_id":"本轮来源","groups":[{"bubbles":[2,3],"adoption":"own","version":1},{"bubbles":[5],"adoption":"added","user_parts":["我也睡了"],"version":1}]}
```

| adoption | 回流 | 风格 |
|---|---|---|
| verbatim | verbatim | 照发，不学 |
| restyled | edited | 只学改动 |
| added | edited | 只学新加的话 |
| partial | edited | 只用部分意思，不学 |
| own | unused | 意思变了，可学整句 |

模型判断 `restyled` 和 `added` 必须带非空 `user_parts` 列表。每个片段必须出现在实发原文里，否则整次拒绝。代码判断改动时自行提取增删片段。拿不准时不传判断，代码也判不出则不学，回流返回 `recorded: false` 和 `reason: undecided`。回执含 `adoption`、`judged_by`（code、model 或 user）、`learnable`、`user_parts`。风格回执按 `messages` 逐条返回。只有用户明确告知结果时才传 `result`，回流按用户说的记，学习另判。`unknown` 跳过。只有口述改过、没有原文时可传 `edited`，不学。多版且无法定位时传从 1 开始的 `suggestion_version`。

原样或改写且有卡时，必须提供 `reaction` 和 `category`。描述使用一行“实际方法 → 对方可见反应”。类别只能选接住展开、平淡回应、冷淡单字、回避转移、主动推进、拒绝收住。同一人物每个卡号与类别只保留一条，采用最新描述，合计两种使用结果的独立事件数。反应栏满时优先复用同卡条目。没有可复用条目时仍保存结果，回执的 `warnings` 包含“反应栏已满，未新增条目”，`skipped_cards` 列出待补写的卡号。用相同请求重试只尝试补写这些卡，沿用原有回流事件和计数。`changes` 返回实际补写的条目。

`context` 的 `last_suggestion` 只含当前人物的最新建议，附来源 ID、`versions` 及是否已有回流的标记。风格采样共用 `sr.feedback.best_match`，比较窗口另见下文。若历史版本超过上下文预算，`suggestion_versions_omitted` 为真，可用当前人物代号与来源 ID 执行 `source-get`，从返回的 JSON 文本 `content` 读取完整版本。`card_feedback_summary` 从当前人物留存的回流记录派生，按卡号和类别返回独立事件数、结论 ID（无条目时为 null）及选卡标记。至少两个独立事件后才可在相同语境调整选卡，已撤销的条目不影响选卡。原有证据关联上限仍为八个，回流统计按留存事件计数。这些字段只供宿主使用。

### profile-get 与 profile-card

`profile-get` 的每条结论附加 `dimension`、独立 `event_group_count` 和 `latest_source_date`。这些字段只从已关联的来源派生，SQLite schema 保持 2。没有来源时次数为 0、日期为 null。

`profile-card` 传 `identifier`，成功时从 stdout 输出[纯文本 v2.3 的 PROFILE 与 VOICE 两节](card-format.md)，失败仍返回 JSON。两节一起放入一个复制块。VOICE 至多 280 字，只展示当前对象微调。待核对的上轮建议只显示最新一版的卡号和成稿，最多 120 字，截断以“…”标记。完整版本可用 `source-get` 读取。已完成回流时省略此行。卡片使用人物代号，显示有效及待核实条目，旧无标签条目放在末尾的 “[未分栏]”。日期是来源写入存储的 UTC 记录日期，不是消息发送日期。普通结论的 ×次数按已关联来源的独立 event_group 数计算，最多显示到 ×8，回流反应按留存的独立事件计数。卡片不展示原始聊天正文或表达样本。识别到路径前缀时，从前缀到该条文本末尾统一替换为“[路径已省略]”。独立导出时“本轮变化”显示“未提供”，本轮变化从写入回执读取。

### card-check

通过 JSON stdin 传 `identifier`（当前目标代号）和 `content`（贴回的文本）。目标只与完整的 PROFILE v2.2 或 v2.3 卡头核对。对象直接匹配不依赖本地存储。存在授权库时可只读核对已登记且无歧义的别名。JSON 成功结果的 `matched_by` 为 `identifier` 或 `alias`。有多个有效 VOICE 节时取样本条数最多的一节，同数取较后的一节。回执的 `voice` 保留全局风格，还会用 `voice_tuning_discarded` 说明是否剔除了与 PROFILE 对象或其已核对代号不符的微调段。错误码 `target_mismatch` 表示对象不匹配，`voice_card_only` 表示只贴了风格节，`invalid_profile_card` 表示画像卡不完整或格式有误。指定或已绑定的库不可读时，别名核对返回 `alias_unverifiable`。宿主跳过旧卡合并，用一句话说明无法核对，照常给回复。

## 关联删除

删除 source：修复当前人物的旧数据后，定位依赖该来源的结论，删除来源和关联。仍有本人有效来源的结论保留，其余结论删除。相关理论引用、分支历史和缓存随事务一起清理。用户明确选择保留脱敏摘要时，须先提供并核对摘要。只有实际存在可读的无来源摘要时才以该摘要身份列入 `claims_retained`。如果同文结论已有本人有效来源，保留其原有证据。

删除 person：同事务清除画像、原始留存、别名、人物配置、分支及历史、缓存，留下不含私密内容的 ID 删除标记，防止旧导入自动重建。重新创建需要 allow_recreate=true 的明确操作。外部原件、既有导出、平台历史版本和备份不能由本地工具保证清除。

删除来源或人物时，如旧库的跨人关联导致其他人物的结论失去全部本人有效来源，同一事务内移除该结论并清除受影响人物的缓存。

删除建议或其生成来源时清除原建议，此后该建议不再参与判定。重置风格保留建议原文及关闭期间标记。

删除建议、生成建议的聊天或记录结果的聊天时，在同一事务清除相关回流事件并重建受影响的结构化 `[反应]`。描述取仍有效的最新事件，次数按仍有效的独立事件重算。没有有效事件时删除该条目。

删除私聊来源时一并清除仅由该来源生成的关闭期间排除记录。相同消息仍受其他来源的排除记录保护。删除人物会清除该人物的关闭期间标记。

删除私聊来源或人物时，在同一事务清除由相应私聊派生的 SELF 风格样本。仍有样本支撑的标签按剩余证据重算，完全失去样本的标签删除。删除人物还会删除该人物的微调。全局风格变化会使相关上下文缓存失效。

## 恢复与导出

事务失败会回滚，不存在先改画像再改错索引的半成功状态。export 使用 SQLite backup 获取一致快照并核验完整性；导出包含有效数据、保留的版本历史和私人配置，未加密。export 和 storage-backup 的快照保留空的 cache 表，恢复后按需重建缓存。restore 验证 schema 与数据库完整性后写入新的私有目录，不覆盖现有数据。新建目录用于审查或回滚，保留原目录。

旧版 migrate 默认 dry-run；显式 apply 后逐操作事务提交。重试以来源哈希和结论内容去重，可从已保存的迁移映射恢复。旧画像仅作为历史总结，不假装重读了原截图；自动迁移结论标记 unknown/pending，用户明确意愿和确认偏好另行通过私有配置继承。

## 连续使用与时效

storage-bind只把经授权验证的目录定位保存到私人状态文件，使用版本校验、独占写锁和临时文件替换。它不存聊天原文、不扫描工作区，也不代表宿主持久存储。没有有效绑定时context明确降级；缺失数据库不得自动新建。storage-status的available只指文件存在，health才检查数据库。

storage-backup 在全新目录生成 SQLite 快照、恢复清单及快照中引用的受管附件。保管和恢复时使用整个备份目录。恢复核对快照与附件的大小、哈希及消息引用，并检查数据库完整性和外键。恢复至新目录，验证后再单独绑定。旧版无附件清单照常恢复。备份目录内均为私人资料，未经授权不得外发。清单哈希只能查损坏，不是加密或真实性签名。外部持久存储依赖宿主授权工具和真实回执。

context只在精简画像上附加temporal读取提示，不写入claims，不改变pending或active。明确“有效至”可按内容日期核对；“今天、这周”使用updated_at估计复核窗口，并注明该时间不是聊天发生时间，因此仍需核实适用性；“最近、暂时”始终要求结合语境，不编造截止日。过期边界继续作为历史边界，必须有明确新意愿才能改变。缓存不存每日时效结果，每次按as_of重新核对，避免隔日命中旧判断。

`context` 保留 `profile.claims` 与 `user_profile.claims`，同时返回按栏有序的 `claim_groups`。各组的 `claim_ids` 引用原列表，边界放第一组，待核实单列，未分栏在末尾。最终输出受 64 KiB 预算限制。

user-status 为只读查询，只合并 global、SELF 和指定人物的设置。返回逐字段来源和版本，用日常语言显示风格学习与首次提示开关。40 条起建议合并，48 条为画像硬上限。查看设置时不读取原始聊天正文。

## 用户说话样本

### style-update 与 style-reset

全局配置的 `style_learning` 与 `style_learning_notice` 均为布尔值，默认开启。用 `config-get` 读当前版本，用 `config-set` 修改。人物配置可以设置 `style_tuning`，只接受 `length`、`punctuation`、`catchphrases`、`emoji`、`humor`，每个值限 120 字。传空字典清除该人物微调，与全局描述完全一致的值不保存为差异。开关和微调均使用各自允许的作用域。

`style-update` 传 `chat_source_id`。有 `groups` 时可省略 `messages`，默认选取这些组的气泡。需要指定采样范围时传有序的 `messages`，每项可以是原话字符串、表情包对象或 `{"id":"b","text":"哈哈"}`。按保存的“我”气泡顺序核验，给出 ID 时须与正文同时匹配。只采已发送的一对一私聊。`style_learning_disabled` 表示学习关闭。旧纯文本返回 `legacy_transcript_not_sampled`，不采样。同一人物按规范化正文去重，气泡 ID 只用于定位。重复正文标记为 `duplicate`，只有贡献新文本的事件计入次数。

关闭期间提交的私聊（包括重贴的旧截图）关联内部 `style-off` 标记，返回 `learning_was_off_not_sampled`。重新开启后按 NFKC、英文不分大小写、去掉两端空白标点和表情后的原文相等排除，标为 `learning_was_off`，不撤回关闭前样本。能归属的只看“我”的完整消息，无法归属的旧纯文本按整行和整块排除。标记不通过 `memory-list` 或 `source-get` 返回。

只在采入时比较此人最近 30 个有建议的轮次，取每轮所有版本和备选，按各版本生成时间至处理时间限 30 天。用已保存的完整轮次分组，对方消息隔开连发组。逐条和整组的代码判断按 `verbatim > restyled` 取更接近建议的结果，判定和学习内容都以代码为准。代码判不出时才用模型的整组判断，多个模型判断冲突时按 `verbatim > partial > restyled / added > own` 取。例：建议“好的”，连发“好的”“没空”，模型判整组 `own`，只学“没空”。改动只存用户片段，不能学句长或计入门槛。只有完全自己写的文字计入门槛。不因后续建议撤回已采的样本。

派生来源固定以 SELF 名义保存为已发 `style-sample`，每个聊天来源保留一个样本记录。每条气泡可提供 `chat_id`，同一话题跨轮仍算一次聊天，可沿用 `context` 返回的 `chat_id`，缺省使用该轮的 `event_group`。用户明说的单人要求写入 `style_tuning_explicit`，立即生效。完整快照仍须作为未加密私人资料保管。

直接积累时可先调用一次 `style-update` 取得 `messages` 的逐条分类。如果需要更新描述，再用相同聊天及原话重试并传 `ops` 或 `tuning`。同一来源的重试按转写位置去重。逐条分类中的 `suggestion_source_id` 与版本号供宿主核对改写差异。仅匹配到一个留存建议来源时也返回顶层来源 ID。只有 `show_notice` 为真时在整条回复末尾加首次提示。如果该轮有两次调用，保留任一次要求显示提示的回执。提示生成时仅为待确认。实际送达后用空对象调用 `style-notice-ack`，重复确认不改变状态。未送达则保留待确认，下次仍提示。

`ops` 最多五项，每项提交一个带风格标签的 `content`，描述至多 120 字。可选 `source_refs` 仅接受已保存 SELF 样本 ID，用于说明已有历史支持。请求开始前无效的引用会导致整批回滚。每次更新自动关联本轮样本。同文更新累计既有支持，改写描述后按显式引用及本轮证据重新判断。全局达到两次独立事件和五条完全自写的消息后，已积累的改动片段才一起使用。可选 `tuning` 用与人物配置相同的字典格式覆盖当前对象微调。没有可保存样本的请求跳过风格和微调写入。

`context` 的 `voice_style` 包含已生效的全局描述、当前人物微调、样本统计、门槛和两个开关状态。样本达到门槛时还附只读的 `metrics`，只含句长、句末句号、空格断句、语气词和表情的统计数字，优先按发给当前人物的消息计算。缓存格式为 8。宿主只将描述作为表达偏好使用。`style-reset` 无参数，在同一事务清除 SELF 风格结论、样本和所有人物的 `style_tuning`，使相关缓存失效。其他 SELF 条目、人物画像、其他配置及两个开关保持原样。更多规则见[说话风格](voice.md)。
