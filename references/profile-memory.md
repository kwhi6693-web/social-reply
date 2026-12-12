# 人物画像与记忆规范

## 数据边界

私有根目录由用户授权，位于发行目录外。使用 Python 标准库的本地 SQLite 文件作为事务容器，不需要数据库服务器。people 与 aliases 负责身份定位；claims 是每人最多48条、每条最多1000字符的决策画像；sources 单独保存授权留存的文本；claim_sources 关联证据。SELF 表示用户自身。人物资料没有共享默认实例。

短期聊天只存在本轮模型上下文中，未经长期保存授权不调用 `source-add` 或 `profile-update`。原始视频由宿主授权位置管理；本地工具不自动复制或删除外部原件。导入转写时保存来源、核对状态和同一案例 event_group，避免把续集当独立证据。

## 晋升与更新

claim 字段：id、person_id、content、evidence_type、source_refs、confidence、status、reason、updated_at。类型为 fact、statement、user_statement、inference、unknown；可信度为 high、medium、low、unknown，是定性判断而非概率。状态为 active、pending、corrected、revoked。有效结论至少关联一条本人已发送的来源，或是用户明确保留的无来源脱敏摘要（`unknown` 类型、`unknown` 可信度、`pending` 状态且无来源关联）。画像读取、容量统计与同文匹配使用这一判定。读取只筛选结论，旧记录和关联保留到写入时修复。

`profile-update`、`claim-upsert` 和 `source-delete` 在写事务开头对当前人物执行一次性的旧数据修复。事务移除无效结论，并从其余结论解绑跨人或未发送的来源，保留来源正文。回执的 `legacy_cleaned` 是本次移除的无效结论数。合法结论的无效关联清理无需删除结论，因此该计数仍可为 0。如果本轮写入失败，旧数据修复也一起回滚。

reason 可用 stable_fact、preference、boundary、correction、stable_pattern、reaction、hypothesis。单次有依据的反应可用 reaction，稳定模式至少需要两个独立 event_group，hypothesis 必须是 pending，inference 和 unknown 不能标为 high。普通问候无需晋升。旧 `claim-upsert` 仍可处理无栏位标签的结论。带七栏标签的新写入应使用 `profile-update`。迁移仍保留旧文本，缺少 statement|high 证据的旧边界标签在读取时归入未分栏。

七栏的新写入只允许用于非 SELF 人物。SELF 保留 `[风格:句长]`、`[风格:标点]`、`[风格:口头禅]`、`[风格:表情]`、`[风格:幽默]` 五个标签，本地工具对写入范围做校验。SELF 旧条目照常可读、可删。个人微调的 `style_tuning` 预留在该人物的 config 作用域，后续版本再提供写入方式。

### profile-update

JSON 请求包含 `identifier`、`expected`（最新人物版本）、`source`（唯一的本轮来源）和 `ops`（结论写入列表，可以为空）。本命令接收一对一私聊。`source` 仅包含 `kind: "chat"`、转写文本 `content` 和独立事件标识 `event_group`，同人物单聊按内容哈希去重。版本在事务内校验一次，冲突返回 `version_conflict`。重复聊天不应用 ops，轮次保持不变。该次事务实际修复旧数据时更新 `revision`，其余重复提交沿用原版本并返回“重复聊天，无变化”。

- 每项 op 传 `content`、`evidence_type`、`confidence`、`reason`，还可传 `claim_id`、`status`（默认 active）、`source_refs`、`merge_from`、`boundary_statement`。人物结论的 content 以[七栏](profile-engine.md)之一开头，SELF 风格结论使用 SELF 专属标签，标签后写结论。相同结论原位更新。要改写成带条件的结论，传旧 claim_id 和新 content。标记 corrected 或 revoked 时必须指向已有结论。纠正原 hypothesis 时用 correction，hypothesis 仍只允许 pending。
- 本轮来源自动关联。单条写入可用 source_refs 选定关联的历史来源，省略时只继承本人已发送的原关联。用 merge_from 归并同栏有效旧结论时，会合并目标、被归入结论、本轮和显式提供的来源。每项操作超出八个来源时，保留本轮和其余最新七个，按来源记录时间排序，同一时刻优先保留后写入的来源。回执的 `unlinked_source_ids` 列出超出限额而未关联到该结论的来源 ID，来源正文仍保留。被归入的冗余结论移除，归并涉及的结论都算入本轮额度，不能整批归并边界。
- 更新旧边界时，用 statement 和 high，并在本轮转写中以“对方：”标出新意愿的原话，同时在 boundary_statement 提供该句原话。宿主负责确认是谁说的，以及原话是否明确表达边界或改变意愿。
- 每轮最多变动 5 条。各栏限额只计 active 和 pending，总量上限为 48 条有效结论，含未分栏和用户批准保留的脱敏摘要。超限会提示先归并哪一栏，或在总量已满时提示可清理的已撤销条目。操作整批回滚，原有边界和来源保留。成功返回 `changes`（added、merged、corrected）、文字 `summary`、`round`（人物的 chat 来源数）和更新后的 `revision`。
- `profile-update` 和 `claim-upsert` 都可写自由文本的 `[反应]`。带卡号前缀（如 `[反应] [V20]`）的结构化条目只能用 `feedback-record` 写入和归并。

### suggestion-record 与 feedback-record

`suggestion-record` 接收 `identifier`、`chat_source_id`（生成建议的本轮已发私聊来源 ID）、`replies`（实际交付的成稿列表）、`cards`（实际用到的 V01–V39，可传空列表）、`topic`、`round` 和 `event_group`。调用顺序为 `profile-update` → `feedback-record`（有可核对的上轮建议时）→ `suggestion-record`。最后一步使用本轮 `profile-update` 返回的来源 ID、轮次，以及写入该来源时使用的事件标识。来源必须属于当前人物，事件标识也必须相符。保存下一条已发私聊后，不能再为上轮追加交付版本。

同一人物同一事件保留一个建议来源 ID。交付内容、卡号和话题一致时幂等返回原版本号。有变化时追加一个版本，每版保留自己的成稿和卡号。每轮最多 10 版，满后拒绝新增，已存版本仍可按原参数重试。单条成稿最多 2000 字符，每版合计最多 8000 字符。通过 `source-add` 提交时，`content` 须为相同入参字段组成的 JSON 文本，人物代号仍在外层。`suggestion` 的 `sent` 固定为 0，不能作为已发证据。无绑定的预览记录只能在同一轮尚未保存下一条已发私聊前，带正确来源重新提交以供回流。

`feedback-record` 接收 `identifier`、`chat_source_id`（本轮已发私聊来源）和 `suggestion_source_id`（当前人物在本轮聊天之前最新的建议）。建议绑定的私聊须早于接受回流的私聊，且两者属于不同的 `event_group`。宿主确认消息对应后，可将 `sent_reply` 传为一段已发送原话，或传为字符串数组。数组只放确认属于同一次发送的连续消息，按发送顺序排列。工具做 NFKC 和大小写折叠，去掉每条的首尾空白和末尾标点，保留句中标点。中日韩文字之间省略空白，拉丁文字词界保留单个空格。归属不清时传 `unknown` 或省略回流。

自动判断比较该轮全部交付版本。首先查找归一化后完全相同的版本，作为 `verbatim` 并使用该版卡号。找不到时，多条连发可在两条消息的断点处跳过建议里的标点或空白，其余逐字匹配。单条消息只做完全匹配。同一层级有多版匹配时取最新一版。仍未找到时按相似度区分，≥0.35 判为改写，<0.35 判为未采用，同分取较新的版本。宿主可显式提交 `result`。显式提交 `verbatim` 同样须提供可核对的 `sent_reply`。未知跳过写入。已明确改写或未采用但未传可比较原话时，若有多版，须提供从 1 开始的 `suggestion_version`。只回流部分卡时，`cards` 必须是匹配版本所用卡号的子集。

原样或改写且有卡时，必须提供 `reaction` 和 `category`。描述使用一行“实际方法 → 对方可见反应”。类别只能选接住展开、平淡回应、冷淡单字、回避转移、主动推进、拒绝收住。同一人物每个卡号与类别只保留一条，采用最新描述，合计两种使用结果的独立事件数。反应栏满时优先复用同卡条目。没有可复用条目时仍保存结果，回执的 `warnings` 包含“反应栏已满，未新增条目”，`skipped_cards` 列出待补写的卡号。用相同请求重试只尝试补写这些卡，沿用原有回流事件和计数。`changes` 返回实际补写的条目。

`context` 的 `last_suggestion` 只含当前人物的最新建议，附来源 ID、`versions` 及是否已有回流的标记。后续表达样本筛选可复用 `sr.feedback.match_suggestion` 对全部版本做同样的比较。若历史版本超过上下文预算，`suggestion_versions_omitted` 为真，可用当前人物代号与来源 ID 执行 `source-get`，从返回的 JSON 文本 `content` 读取完整版本。`card_feedback_summary` 从当前人物留存的回流记录派生，按卡号和类别返回独立事件数、结论 ID（无条目时为 null）及选卡标记。至少两个独立事件后才可在相同语境调整选卡，已撤销的条目不影响选卡。原有证据关联上限仍为八个，回流统计按留存事件计数。这些字段只供宿主使用。

### profile-get 与 profile-card

`profile-get` 的每条结论附加 `dimension`、独立 `event_group_count` 和 `latest_source_date`。这些字段只从已关联的来源派生，SQLite schema 保持 2。没有来源时次数为 0、日期为 null。

`profile-card` 传 `identifier`，成功时从 stdout 输出[纯文本 v2.3 画像卡](profile-engine.md)，失败仍返回 JSON。有待核对的上轮建议时，第 4 行只显示最新一版的卡号和成稿，最多 120 字，截断以“…”标记。完整版本可用 `source-get` 读取。已完成回流时省略此行。卡片使用人物代号，显示有效及待核实条目，旧无标签条目放在末尾的 “[未分栏]”。日期是来源写入存储的 UTC 记录日期，不是消息发送日期。普通结论的 ×次数按已关联来源的独立 event_group 数计算，最多显示到 ×8，回流反应按留存的独立事件计数。卡片不读取原始聊天正文。识别到路径前缀时，从前缀到该条文本末尾统一替换为“[路径已省略]”。路径识别偏向多遮，极少数以斜杠开头的普通用语也会被遮盖。独立导出时“本轮变化”显示“未提供”，本轮变化从写入回执读取。

### card-check

通过 JSON stdin 传 `identifier`（当前目标代号）和 `content`（贴回的文本）。工具识别完整的 PROFILE v2.2 或 v2.3，并跳过同一复制块中的 VOICE v2.3 节。对象直接匹配不依赖本地存储。存在授权库时可只读核对已登记且无歧义的别名。JSON 成功结果的 `matched_by` 为 `identifier` 或 `alias`。错误码 `target_mismatch` 表示对象不匹配，`voice_card_only` 表示只贴了风格节，`invalid_profile_card` 表示画像卡不完整或格式有误。指定或已绑定的库不可读时，别名核对返回 `alias_unverifiable`。宿主跳过旧卡合并，用一句话说明无法核对，照常给回复。

## 关联删除

删除 source：修复当前人物的旧数据后，定位依赖该来源的结论，删除来源和关联。仍有本人有效来源的结论保留，其余结论删除。相关理论引用、分支历史和缓存随事务一起清理。用户明确选择保留脱敏摘要时，须先提供并核对摘要。只有实际存在可读的无来源摘要时才以该摘要身份列入 `claims_retained`。如果同文结论已有本人有效来源，保留其原有证据。

删除 person：同事务清除画像、原始留存、别名、人物配置、分支及历史、缓存，留下不含私密内容的 ID 删除标记，防止旧导入自动重建。重新创建需要 allow_recreate=true 的明确操作。外部原件、既有导出、平台历史版本和备份不能由本地工具保证清除。

删除来源或人物时，如旧库的跨人关联导致其他人物的结论失去全部本人有效来源，同一事务内移除该结论并清除受影响人物的缓存。

删除建议、生成建议的聊天或记录结果的聊天时，在同一事务清除相关回流事件并重建受影响的结构化 `[反应]`。描述取仍有效的最新事件，次数按仍有效的独立事件重算。没有有效事件时删除该条目。

## 恢复与导出

事务失败会回滚，不存在先改画像再改错索引的半成功状态。export 使用 SQLite backup 获取一致快照并核验完整性；导出包含有效数据、保留的版本历史和私人配置，未加密。export 和 storage-backup 的快照保留空的 cache 表，恢复后按需重建缓存。restore 验证 schema 与数据库完整性后写入新的私有目录，不覆盖现有数据。新建目录用于审查或回滚，保留原目录。

旧版 migrate 默认 dry-run；显式 apply 后逐操作事务提交。重试以来源哈希和结论内容去重，可从已保存的迁移映射恢复。旧画像仅作为历史总结，不假装重读了原截图；自动迁移结论标记 unknown/pending，用户明确意愿和确认偏好另行通过私有配置继承。

## 连续使用与时效

storage-bind只把经授权验证的目录定位保存到私人状态文件，使用版本校验、独占写锁和临时文件替换。它不存聊天原文、不扫描工作区，也不代表宿主持久存储。没有有效绑定时context明确降级；缺失数据库不得自动新建。storage-status的available只指文件存在，health才检查数据库。

storage-backup在全新目录生成SQLite快照及恢复清单，含大小、哈希、schema与生成时间。恢复先校验，再复制校验并检查完整性和外键，只发布到新目录，之后单独绑定；中断后不猜测已恢复。两文件均含或关联私人资料，未经授权不得外发。清单哈希只能查损坏，不是加密或真实性签名。外部持久存储依赖宿主授权工具和真实回执。

context只在精简画像上附加temporal读取提示，不写入claims，不改变pending或active。明确“有效至”可按内容日期核对；“今天、这周”使用updated_at估计复核窗口，并注明该时间不是聊天发生时间，因此仍需核实适用性；“最近、暂时”始终要求结合语境，不编造截止日。过期边界继续作为历史边界，必须有明确新意愿才能改变。缓存不存每日时效结果，每次按as_of重新核对，避免隔日命中旧判断。

`context` 保留 `profile.claims` 与 `user_profile.claims`，同时返回按栏有序的 `claim_groups`。各组的 `claim_ids` 引用原列表，边界放第一组，待核实单列，未分栏在末尾。最终输出受 64 KiB 预算限制。

user-status为只读查询，仅合并global、SELF及指定人物的设置，返回逐字段来源和版本；不会读取原始sources正文或遍历其他画像。40条起建议在维护时合并，48条仍为硬上限；不静默删去证据、待核实结论或边界。

## 用户说话样本

用户可以在对话里贴自己平时发的消息作为说话样本，默认只用于本轮。只有用户明确要求长期保存，并且已配置私有存储时，才写入 SELF 资料。样本只用于学习 [说话方式](voice.md) 第 4 节列出的五个表达特征（句长与连发、标点、口头禅、表情频率、幽默程度）；样本里提到的人、地点、经历和关系不是本轮事实，也不晋升为画像结论。
