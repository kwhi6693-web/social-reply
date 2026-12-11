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

JSON 请求包含 `identifier`、`expected`（最新人物版本）、`source`（唯一的本轮来源）和 `ops`（结论写入列表，可以为空）。单聊的 `source` 包含 `kind: "chat"`、转写文本 `content` 和独立事件标识 `event_group`，同人物单聊按内容哈希去重。群聊按 `event_group` 与目标消息指纹共同去重。版本在事务内校验一次，冲突返回 `version_conflict`。重复聊天不应用 ops，轮次保持不变。该次事务实际修复旧数据时更新 `revision`，其余重复提交沿用原版本并返回“重复聊天，无变化”。

- 群聊沿用 `kind: "chat"` 和 `event_group`，加上 `chat_type: "group"`，用 `messages` 数组代替 `content`。每条消息提供 `speaker` 和 `content`，重名时用可区分的发言人标识。宿主确认当前对象对应谁后，将同一个标识传给 `source.target_speaker`。未提供或无匹配消息时，工具拒绝整轮。工具只留存目标发言人的消息。每个群聊 op 的 `message_indices` 提供它引用的本轮消息在原始 `messages` 数组中的下标（从 0 开始）。工具拒绝引用其他发言人的下标，宿主负责核对结论是否准确反映引用的消息。
- 每项 op 传 `content`、`evidence_type`、`confidence`、`reason`，还可传 `claim_id`、`status`（默认 active）、`source_refs`、`merge_from`、`boundary_statement`。人物结论的 content 以[七栏](profile-engine.md)之一开头，SELF 风格结论使用 SELF 专属标签，标签后写结论。相同结论原位更新。要改写成带条件的结论，传旧 claim_id 和新 content。标记 corrected 或 revoked 时必须指向已有结论。纠正原 hypothesis 时用 correction，hypothesis 仍只允许 pending。
- 本轮来源自动关联。单条写入可用 source_refs 选定关联的历史来源，省略时只继承本人已发送的原关联。用 merge_from 归并同栏有效旧结论时，会合并目标、被归入结论、本轮和显式提供的来源。每项操作超出八个来源时，保留本轮和其余最新七个，按来源记录时间排序，同一时刻优先保留后写入的来源。回执的 `unlinked_source_ids` 列出超出限额而未关联到该结论的来源 ID，来源正文仍保留。被归入的冗余结论移除，归并涉及的结论都算入本轮额度，不能整批归并边界。
- 更新旧边界时，用 statement 和 high，并在本轮转写中以“对方：”标出新意愿的原话，同时在 boundary_statement 提供该句原话。群聊新增或更新 `[边界]` 时，boundary_statement 必须匹配 message_indices 选中的一条目标消息，content 在标签后也须逐字使用同一句原话。工具核验后以该原话组成条目。宿主负责确认是谁说的，以及原话是否明确表达边界或改变意愿。
- 每轮最多变动 5 条。各栏限额只计 active 和 pending，总量上限为 48 条有效结论，含未分栏和用户批准保留的脱敏摘要。超限会提示先归并哪一栏，或在总量已满时提示可清理的已撤销条目。操作整批回滚，原有边界和来源保留。成功返回 `changes`（added、merged、corrected）、文字 `summary`、`round`（人物的 chat 来源数）和更新后的 `revision`。

### profile-get 与 profile-card

`profile-get` 的每条结论附加 `dimension`、独立 `event_group_count` 和 `latest_source_date`。这些字段只从已关联的来源派生，SQLite schema 保持 2。没有来源时次数为 0、日期为 null。

`profile-card` 传 `identifier`，成功时从 stdout 输出[纯文本画像卡](profile-engine.md)，失败仍返回 JSON。卡片使用人物代号，显示有效及待核实条目，旧无标签条目放在末尾的 “[未分栏]”。日期是来源写入存储的 UTC 记录日期，不是消息发送日期。卡片的 ×次数按已关联来源的独立 event_group 数计算，最多显示到 ×8。卡片不读取来源正文。识别到路径前缀时，从前缀到该条结论末尾统一替换为“[路径已省略]”。路径识别偏向多遮，极少数以斜杠开头的普通用语也会被遮盖。独立导出时“本轮变化”显示“未提供”，本轮结果从 `profile-update` 的回执读取。

### card-check

通过 JSON stdin 传 `identifier`（当前目标代号）和 `content`（贴回的文本）。工具识别完整的 PROFILE v2.2 或 v2.3，并跳过同一复制块中的 VOICE v2.3 节。对象直接匹配不依赖本地存储。存在授权库时可只读核对已登记且无歧义的别名。JSON 成功结果的 `matched_by` 为 `identifier` 或 `alias`。错误码 `target_mismatch` 表示对象不匹配，`voice_card_only` 表示只贴了风格节，`invalid_profile_card` 表示画像卡不完整或格式有误。指定或已绑定的库不可读时，别名核对返回 `alias_unverifiable`。宿主跳过旧卡合并，用一句话说明无法核对，照常给回复。

## 关联删除

删除 source：修复当前人物的旧数据后，定位依赖该来源的结论，删除来源和关联。仍有本人有效来源的结论保留，其余结论删除。相关理论引用、分支历史和缓存随事务一起清理。用户明确选择保留脱敏摘要时，须先提供并核对摘要。只有实际存在可读的无来源摘要时才以该摘要身份列入 `claims_retained`。如果同文结论已有本人有效来源，保留其原有证据。

删除 person：同事务清除画像、原始留存、别名、人物配置、分支及历史、缓存，留下不含私密内容的 ID 删除标记，防止旧导入自动重建。重新创建需要 allow_recreate=true 的明确操作。外部原件、既有导出、平台历史版本和备份不能由本地工具保证清除。

删除来源或人物时，如旧库的跨人关联导致其他人物的结论失去全部本人有效来源，同一事务内移除该结论并清除受影响人物的缓存。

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
