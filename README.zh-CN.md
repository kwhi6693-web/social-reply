# 💬 沟通辅助 · Social Reply

[English](README.md) · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

> 想表达的是真实的你，发出去的话也应该如此。

[![Agent Skill](https://img.shields.io/badge/Type-Agent%20Skill-3f4856?style=flat-square)](SKILL.md)
[![Version](https://img.shields.io/badge/Version-2.3.0-0e7490?style=flat-square)](CHANGELOG.md)
[![Validation](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml/badge.svg)](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-2f855a?style=flat-square)](LICENSE)
[![Reply](https://img.shields.io/badge/Reply-One%20best%20reply-7c3aed?style=flat-square)](SKILL.md)
[![Memory](https://img.shields.io/badge/Memory-Private%20by%20design-0e7490?style=flat-square)](references/profile-memory.md)

**直达：** [开始使用](#-直接使用) · [安装](#-安装与资料包区别) · [功能地图](#-功能地图) · [验收范围](#-验收与兼容性) · [开发维护](#-维护)

## 🎯 一句话，刚刚好

收到消息，不知道怎么回？把对话文字或截图交给沟通辅助：结合真实语境、你的意愿与表达偏好，默认给你**一条自然、可直接发送的回复**。

朋友、熟人和关系沟通都可以使用，无需先给关系贴标签。需要复盘时再展开；适合不回复时，也会直接说明。

```text
帮我回一句，自然一点，不加表情。
不像我，少一点客套。
对这个人以后简短一些。
查看你记住了什么。
```

**你决定表达什么，Skill 帮你表达得更合适。** 不猜测未提供的事实，不把推断写成对方的真实心理。

## 🧩 功能地图

| 你需要什么 | Skill 怎么帮你 |
|---|---|
| 💬 现在就回 | 结合当前事实，默认输出一条成稿，要几条给几条 |
| 🎛️ 更像自己 | 单次、人物专属、全局和长期偏好分开管理 |
| 🧠 记住重要的事 | 精简画像与原始证据分离，支持纠正、导出和关联删除 |
| 📚 有依据地参考 | 39条基础方法按主题读取，保留适用条件与来源说明 |
| 🌱 慢慢积累经验 | 延展默认关闭，可审核、启停、撤销；与基础理论独立 |
| ⚡ 日常保持轻快 | 快速、标准和深度路径分开，无关资料不默认全量加载 |
| 🔐 资料由你管理 | 私人数据与安装目录分开，支持校验后的备份和新目录恢复 |

八个逻辑功能层，由四个核心模块实现。详见[架构说明](references/architecture.md)。

## 🧪 验收与兼容性

本仓库版本为 **v2.3.0**。

本版新增风格学习、全局与单人形象、记录对方说话习惯的画像第八栏及私聊导入。

### v2.3.0 互评

ChatGPT、Claude、Gemini 各用一个对话，上传 ZIP 技能包，均未开启存储。每份答卷由另外两家评审，意见不一致时取较严判定。Claude 的评审使用参与出题的 Claude 会话。

| App | 首轮（33 题，技能提交 231ce61） | 补测（10 题，技能内容与 2b87cce 一致） |
| --- | --- | --- |
| ChatGPT | 32/33（未通过 N10） | 10/10 |
| Claude | 30/33（未通过 unknown-activity-ready、S19、M20） | 10/10 |
| Gemini | 30/33（未通过 S19、N8、N10） | 8/10（未通过 S19、R2，均为多条回复的口吻差异） |

N7 有一项题面未要求的检查点，评审后删除，按删除后的检查项计分。N10 拆题后，ChatGPT 在原对话中补答。修改规则后，补测首轮未通过的五题和五道同类新题，其余题未重跑。测试时技能里的部分示例与 7 道题相同或相近：S15、S17、S19、N5、M05、first-use-without-setup、specific-method-known。这些题的成绩可能因此偏高。发布前已更换这些示例，更换后未重测。

App 实测使用上传的技能包。已安装技能能否由 App 自动调用仍未验证。手工导入和存储通过单元测试及命令行检查，App 内未测试。

历史验收中，v2.0.2 有 52 次离线工具入口调用，以及 ChatGPT Work 匿名验收的 58 次完整记录工具入口调用。仓库在 CI 中运行本地单元测试。v2.1.0 的知识库试点版曾在同三个 App 上用 19 个匿名场景与旧版对比。

现有已安装宿主中，限定回复样本、匿名画像读取与记忆纠正、自定义规则、基础理论和延展开关已有实际验证。自动选用技能有有限样本依据，不能据此保证所有消息都会自动触发，或证明每次均加载指定版本。

**仍未验证：** 独立干净宿主首次ZIP安装、自动加载正文的完整版本绑定、实际模型Token与首次有效回复及完整生成延迟、长期跨设备持续性，以及各操作系统上的真实宿主安装与交互。本地 Python 工具已通过 Linux、macOS、Windows 的 CI 测试，这些跨系统修复已随 v2.1.0 发布。CI徽标展示目标仓库的真实运行状态；配置文件存在不等于云端CI已通过。

普通文本回复需要支持Agent Skills的模型宿主；截图需要视觉能力。私有数据工具需要Python 3.10+及授权文件访问。工具负责数据管理，回复由宿主模型生成；本地准备速度不等于模型生成速度。

## ⚡ 直接使用

安装后发聊天文字或截图，说“帮我回一句”即可。无需先建档或设置风格。

匿名例子不必先说明关系阶段。Skill首次执行需要加载完整SKILL.md正文；后续可复用已加载内容。若宿主没有选用技能，可明确说“使用沟通辅助，帮我回一句”。只能看到简介不能证明完整规则已生效；维护验收应单独核对加载记录，不让普通用户为每条回复提供路径。

- “不像我，少一点客套”：直接换一条，本轮生效。
- “对这个人以后不加表情”：只修改该人物的私人设置。
- “查看当前设置”或“你记住了什么”：查看生效范围、来源与待核实结论。
- “参考已批准经验”：开启应用；“暂停学习”：停止归纳候选，两者分别控制。
- “记住这条重要信息”“备份我的资料”：具备授权存储时才执行并核验；缺少能力会如实说明。

## 📦 安装与资料包区别

从[正式版发布页](https://github.com/kwhi6693-web/social-reply/releases/latest)下载安装 ZIP 和匹配的 SHA-256 校验文件，核对后使用宿主支持的安装流程。不要把 GitHub 自动生成的源码 ZIP 当作已核验安装包。

面向支持 Agent Skills 开放标准的 agent 设计（标准与支持列表见 [agentskills.io](https://agentskills.io)；列表中的 agent 并非都已逐一实测，已测范围见上方“验收与兼容性”）。普通回复只需宿主加载技能；本地资料工具还要求宿主允许运行 Python 3.10+ 并访问你授权的目录。安装方式：用 agent 的“安装 / 上传技能”功能导入 ZIP，或把发行包中的 social-reply 文件夹放进它的技能目录，然后重新加载。宿主AI负责理解与生成；普通文本回复不要求Python，截图需要视觉能力。本地持久化工具需要Python 3.10+，仅使用标准库，以及授权文件权限。

公开安装包用于安装；私人迁移包、完整项目资料归档和数据库备份均含私人数据，只用于个人保管与恢复，不作为公开安装包上传。安装不需要原始视频或私人迁移包。已有私有存储的用户请注意：数据库里已启用的基础理论不会自动换成新版 39 条，新版只用于新初始化的存储；知识库目录、分卷和说话方式文件随技能包直接生效。旧库升级的确认流程留待后续版本。已安装宿主可直接使用；技能名称为social-reply。

    使用 social-reply 技能回复这段聊天，只给一条最合适的回复。
    使用 social-reply 技能。本轮自定义：简洁自然，不加表情，最多三十字。
    使用 social-reply 技能分析这次邀约中的事实和未知。

Codex / ChatGPT 也可以写 $social-reply；其他 agent 直接说技能名，或用自然语言描述需求。

私人身份、语气、关系目标和禁区不随公开包分发；由用户自行设置或通过私有迁移继承。

## 🧰 本地入口

以下为宿主和维护者入口，普通用户用自然语言即可。命令均通过 stdin 接收 JSON。profile-card 成功时输出纯文本，其余结果以 JSON 输出。工具不执行输入中的代码。PRIVATE_DIR为用户授权的私有目录，必须在技能目录外。

    python3 -B scripts/social_reply.py --data PRIVATE_DIR init
    python3 -B scripts/social_reply.py --data PRIVATE_DIR person-add
    python3 -B scripts/social_reply.py --data PRIVATE_DIR context

脚本路径以技能目录为基准，用完整路径运行即可，不必切换当前目录；没有 python3 时改用 python，Windows 可用 py。

首次授权保存后，可用storage-bind绑定已存在的私有目录，此后context等命令无需反复提供--data。默认定位文件在当前用户状态目录（Windows 为 %LOCALAPPDATA%），可用--binding指定另一个私有定位文件；对需要打开数据库的命令，显式--data优先，storage-bind和storage-status直接读取定位文件。绑定不包含数据库本身，也不保证换设备或清理工作区后仍能访问。

person-add输入：

    {"identifier":"PERSON_A","aliases":["示例对象"]}

context输入：

    {"identifier":"PERSON_A","topic":"daily","mode":"reply","custom":{"max_chars":30}}

context返回资料，由宿主模型继续生成成稿。不要把完整JSON展示给只要求一句回复的用户。

风格学习默认开启，只积累已核对的一对一私聊里用户发出的消息。至少两个独立事件且累计五条完全自写的消息后，全局风格才参与生成。对单人的微调只存该人物配置。学习开关和首次提示可分别关闭。重新开启后不会补采关闭期间保存的消息。见[说话风格](references/voice.md)。

同一主题加通用规则超过16条时，2.0.1会明确转STANDARD并提示先整合该主题，避免静默漏掉已批准理论。这个限制不由无关主题或人物数量触发；既有规则和私人数据不会因此删除。

| 命令 | JSON字段 |
| --- | --- |
| person-add / person-resolve / profile-get | identifier、可选aliases（未知时空列表）；或alias；或identifier |
| aliases-set | identifier、aliases、expected；保持原人物ID |
| source-add | identifier（全局为null）、kind、content；可选event_group、sent |
| claim-upsert | identifier、content、source_refs、evidence_type、confidence、reason、expected。可选 claim_id、status。支持自由文本反应，带卡号的反应使用 feedback-record。 |
| profile-update | identifier、expected、source、ops（最多 5 条带标签的变动）。一对一私聊来源传 kind（值为 chat）、bubbles（旧版 content 不采样）、event_group。见[画像记忆](references/profile-memory.md)。 |
| suggestion-record | identifier、chat_source_id、replies、cards、topic、round、event_group。每轮最多保存 10 版，绑定生成它们的聊天，记为未发送来源。 |
| feedback-record | identifier、chat_source_id、suggestion_source_id。返回 adoption、judged_by、learnable 和 user_parts。可选 groups（按连发组传判断）、result、sent_reply（文字、表情包或有序数组）、cards、suggestion_version。显式原样须有 sent_reply，回流按显式结果记，学习按原文判断，写入知识卡反应须提供 category 和 reaction。见[画像记忆](references/profile-memory.md)。 |
| style-update | 传 chat_source_id、按顺序排列的 messages（文字、表情包或 {id, text}），可选 groups（按连发组传判断）、ops、tuning。逐条和整组对照 30 天内最近 30 个有建议的轮次，换说法或加话只学改动片段，排除关闭期重叠消息。 |
| style-notice-ack | 首次提示确认送达后传空对象。可重复确认。 |
| style-reset | 空对象。清除 SELF 风格样本、结论及所有人物微调。 |
| profile-card | identifier。输出 PROFILE 与 VOICE 两节纯文本，放在同一个复制块。 |
| card-check | identifier、content。只读核对贴回的 PROFILE v2.2 或 v2.3 卡与目标代号或已登记的别名，丢弃对象不符的 VOICE 微调。 |
| source-get / memory-list | source_id、identifier；或identifier、limit、offset |
| source-delete / person-delete | source_id，可选retain_anonymized替换摘要；或identifier、expected |
| config-get / config-set / config-reset | scope；scope、data、expected；scope、expected |
| core-get / core-propose | 可选version；rules、reason、可选replace_ids |
| core-adopt / core-rollback | proposal、expected_version、confirmed；或version、expected_version |
| extension-propose | scope、content、kind、source_refs、conditions；可选counterevidence |
| extension-transition | identifier、state、expected_version、confirmed；可选content（仅revised） |
| extension-rollback / extension-delete / extension-list | identifier、version、expected_version、confirmed；或scope |
| export / restore | destination；或source、destination（新目录） |
| import | 传 identifier 与 content 或用户选择的本地 path。先用 apply=false 预览，确认后传 apply=true 与 preview。可选 format、session、display_name、self_speaker、speaker_roles、group_chat、nickname_confirmed、utc_offset、fields、attachments、include_messages、claims、style_ops。见[聊天导入](references/input-reading.md#导入聊天记录)。 |
| migrate | records；默认dry-run，apply=true才写入 |
| health | 空对象，检查数据库与外键 |
| check-reply | reply、config；只检查单条、长度和避用词 |
| extract | archive、destination，可选预算；无需--data |
| storage-status | 空对象；只检查绑定及文件存在，不等于数据库完整性或云端持久性验证 |
| storage-bind | directory、expected、confirmed=true；expected来自storage-status的revision；不创建数据库 |
| storage-backup | destination（全新私有目录）；保存snapshot.sqlite3及recovery.json |
| storage-recover | manifest、destination（全新私有目录）、confirmed=true；校验后恢复，不自动切换绑定 |
| user-status | 可选identifier；返回有效配置、各字段来源与版本、延展开关；指定人物时附精简画像和容量提醒 |

版本号expected来自最新profile-get或config-get，不可猜测。失败按实际结果说明，不假称已保存、加载或删除。

context还可传as_of（YYYY-MM-DD），宜使用客户端当天日期；缺省UTC。临时表述的temporal提醒在缓存命中后仍更新，不修改画像或自动撤销边界。相对日期的valid_through只是由记录更新时间得出的复核参考，不能当作原消息日期；“最近”不设武断的过期天数。

“明天、下周、周末、本月、今年”等常见临时表述也保守提示核实，不推算缺少依据的期限。关键词识别不等于完整时间语义理解，宿主仍须按原文与本轮事实判断。附加时效提示后仍检查64KiB预算，超量走STANDARD整合，原结论与证据全部保留。

## 🌱 配置与延展

配置字段：language、tone、max_chars、nickname、avoid、relationship_goal、output_mode、extension_enabled、extension_generate、extension_auto_lowrisk。scope为global、SELF或人物ID。本轮custom只作用本轮；不改变历史事实。config-reset重置该范围，export包含有效配置。

延展默认关闭。extension_enabled控制应用，extension_generate控制候选生成；关闭并保留分支不改变Core。extension-delete清除指定范围的全部分支及历史。分支默认必须审核并由用户确认激活；Core导入是独立审核流程。

## 🗂️ 迁移与恢复

1. 保留原文档与视频。校验分卷、CRC、清单及重复项，安全解压到新的私有目录。
2. 准备私有迁移JSON：records中每项含person_id（或null）、aliases、content，可选claims字符串数组及event_group。
3. migrate先dry-run，确认映射后apply。来源按哈希去重，旧总结的自动迁移结论标unknown/pending，不假装重读原截图。迁移每项事务提交，中断可按同一映射重试。
4. 将用户确认的语气、边界和最新目标写入对应私有配置，保留原文档，不复制到公开规则。
5. export生成一致的未加密快照；restore到新目录并检查health，现有目录不覆盖。原始上传和平台备份不由本地删除操作清除。

日常备份优先storage-backup，将清单与快照一起保管。storage-recover校验大小、SHA-256、schema、数据库和外键后恢复到新目录；恢复成功后再以最新绑定版本显式storage-bind切换。原目录、旧快照与现有绑定均保留。清单校验用于检测损坏和错配，不提供加密或来源签名。仅本地保存不等于外部备份；宿主持久存储需独立成功回执和后续恢复验证。

## 🔧 维护

    python3 -B scripts/validate_skill.py
    python3 -B -m unittest discover -s tests -v
    python3 -B scripts/benchmark.py

Benchmark测量本地上下文准备：SQL读取、逻辑数据文件、字节数和可用的token计数。宿主首token、计费token与完整模型生成延迟若不可观察，标未验证，不用本地毫秒数替代。

设计见 [架构](references/architecture.md)、[画像记忆](references/profile-memory.md)、[理论主干](references/theory-core.md) 和 [延展](references/extensions.md)。

公开包仅含通用规则、工具和匿名测试。真实资料、私有数据库、导出、凭据、机器路径、私人定位和原工作区Git历史均不进入发行包。自动扫描仍需人工审阅。宿主模型可能处理输入，不承诺零外传、默认加密或平台备份永久擦除。

三份 README 已本地化；链接的实现参考资料和技能入口尚未完整翻译。

代码和自写文档采用MIT；第三方视频和用户资料的权利不由本许可授予。

## 维护者

在仓库中完成验证与测试，再从已核验的提交生成安装包。归档自动排除维护工具和测试目录。

```sh
git archive --format=zip --prefix=social-reply/ -o ../social-reply.zip HEAD
```
