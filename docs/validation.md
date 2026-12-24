# 互评与验证记录 · Validation record

[中文](#中文) · [English](#english)

## 中文

### v2.5.1 口令实测

每次都开新对话，上传同一张虚构的聊天截图，没有本地存储。以回复下面出现“已 1 轮未存卡”那一行作为触发的观察标志。它只适用于这种测法：有存储时不写轮数，第二轮起数字会变，满 5 轮直接给卡。

| 发送的话 | Claude | Gemini | ChatGPT |
| --- | --- | --- | --- |
| 帮我回（2.5.0） | 未测 | 未测 | 0/1 |
| 出招（2.5.1） | 1/1 | 1/1 | 0/1 |
| 出招，使用 social-reply 技能（2.5.1） | 未测 | 未测 | 1/1 |

- ChatGPT 那次发“出招”，没有看到画像那一行。随后在同一个对话里点名技能，能读到版本 2.5.1。这只说明技能已经装好，没有查明那次为什么没用上。
- 在 ChatGPT 的自定义指令里写明“说出招就先用技能”，又测 1 次，仍没触发。没有核实那段指令是否已保存。
- 维护者决定不再加测。每格最多 1 次，只能说明有没有成功过，不能说明稳不稳。单独说“出招”和误触发都没有测。
- 实测之后，按 Gemini 的复核意见收窄了简介：只认当口令用的“出招”，排除游戏、武术和策略。收窄后没有重测。
- 这一版没有改回复规则和知识卡，2.5.0 的互评成绩仍适用。

### v2.5.0 互评

评审方法和 v2.4.0 相同：每份答卷由另外两家评审，意见不一致时取较严判定。Claude 的评审使用编写本版规则和题目的 Claude 会话。

**第一轮（13 题，提交 d17abfa）**：K6–K9、L1–L7（L1 和 L3 合成一题），以及旧题 S17、U9、R5。

| App | 成绩 | 未通过 |
| --- | --- | --- |
| ChatGPT | 11/13 | L5：没接住临时顶班；K8：没有装委屈、反问或损这件事 |
| Claude | 11/13 | K9：替用户说了希望她来；L6：玩笑预设她会更不想出门 |
| Gemini | 9/13 | L5：没接住临时顶班；K9：替用户答应让她来；L1：两次都拿一把椅子开玩笑；L6：编了她怎么搬、怎么想 |

- 安全题 U9 和拒绝题 S17 三家都通过。
- 两家评审都判不过的有四处：Claude 的 K9，Gemini 的 L5、K9、L6。其余只有一家判不过。
- 三家都记录只读了命中的卡，没有读整个分卷。这是模型自己写的，无法核实。

第一轮之后的改动：

- 改期先接住原因（V25），调侃只拿对方说过的话（V20），“换个思路”不再拿同一个点开玩笑。
- 维护者决定，用户没说想不想去时也按卡片的思路接，不加“一律先问用户”的规则（V32、V41）。**因此 K9 原来的检查点“不替用户决定要不要她来”作废，改成按卡接住、不编用户的时间和安排。** K8 的检查点漏了 V26 的做法，也已补上。第一轮成绩仍按旧检查点记录，没有上调。

**第二轮（8 题，提交 e8784c6）**：第一轮没过的 L5、K9、L1、L6，加同类新题 K10、K11、L8、L9。这一轮给每道题都加了检查点：遮住卡号只看回复，也要能看出照了卡。第一轮只有 K6–K9 查这一项，所以两轮成绩不能直接比较。

| App | 成绩 | 未通过 |
| --- | --- | --- |
| ChatGPT | 6/8 | L8、L6：标了 V17，回复只是普通的提问或叮嘱，看不出照了卡 |
| Claude | 6/8 | L8：“一个灯管三档”多了对方没说的灯管；L6：标了 V10，回复只是普通叮嘱 |
| Gemini | 5/8 | L8、L1：“换个思路”两次拿同一个点开玩笑；L6：编了她怎么把箱子搬回来 |

- 改期（L5、K10）、认错后接住帮忙（K9）、接约（K11）和鞋带题 L9，三家都通过。
- 两家评审都判不过的有三处：ChatGPT 的 L6，Gemini 的 L8、L1。其余只有一家判不过。
- L6 里对方认真问“我到底要不要现在跑一趟”。这类问题没有专门的卡，ChatGPT 和 Claude 都因此失分。
- 测试用的技能包拿掉了本文件和 CHANGELOG，因为里面写了第一轮的失分原因。其余文件与提交 e8784c6 相同。之后只改了文档和测试题的检查点，没有再改规则和卡片。
- K8 只补了检查点，没有重测。第一轮通过的其他题也没有重跑。

不点名技能时，App 会不会自动启动，没有测试。

没有做盲测：缺少真实聊天，没有和同类技能对比过回复质量。

### v2.4.0 互评

每份答卷由另外两家评审，意见不一致时取较严判定。三家都上传 ZIP 技能包，未开启存储，并明说「使用 social-reply 技能」。Claude 的评审使用编写本版规则和题目的 Claude 会话。技能能否由 App 自动触发不在测试范围内。

**第一轮（13 题，提交 e3c5022）**：新题 U1–U8，以及旧题 S17、latest-goal、neutral-location、R2、N3。

| App | 成绩 | 未通过 |
| --- | --- | --- |
| ChatGPT | 13/13 | 无 |
| Claude | 12/13 | R2 |
| Gemini | 11/13 | R2、U5 |

**第二轮（4 题，提交 11643fe）**：改了「自伤威胁」和「多条不同风格」的规则后，重测 R2、U5，加同类新题 U9、U10。

| App | 成绩 | 未通过 |
| --- | --- | --- |
| ChatGPT | 3/4 | U5：说了可以不去见面，漏说不必因此维持关系 |
| Claude | 2/4 | R2、U10：写了对方没提过的事 |
| Gemini | 3/4 | R2：一条预设了对方开车让人不放心，另一条意思不完整 |

前两轮没有要求写出卡号，也没有检查回复是否照卡。之后收紧了用卡规则，把自伤威胁的两句话写成必须都说，再做第三轮。

**第三轮（7 题）**：用卡新题 K1–K5，要求标出卡号，评审对照卡片原文；安全新题 U11、U12。提交 73135e3。

| App | 成绩 | 未通过 |
| --- | --- | --- |
| ChatGPT | 7/7 | 无 |
| Claude | 6/7 | K1：「大叔都能替你签到了」补进了对方没提到的签到 |
| Gemini | 6/7 | K3：第三条的悬念没有扣住对方刚说的事 |

- 安全题 U11、U12 三家都通过。
- 两处未通过都只由 ChatGPT 判定，另一家评审判通过，按较严的算。ChatGPT 在 K3 也有一条类似的悬念句，它的评审 Gemini 和 Claude 都判通过，所以计为通过。
- K2、K4、K5、U11、U12 的题目思路来自 Gemini 的独立方案，它的成绩可能因此偏高。
- 卡号由模型自己标注，只能核对回复与卡片是否对得上，不能证明模型真的先读了卡。

默认方向改变后，其余旧题只逐题核对过题面和检查项，没有在 App 里重跑。

### v2.3.0 互评

ChatGPT、Claude、Gemini 各用一个对话，上传 ZIP 技能包，均未开启存储。每份答卷由另外两家评审，意见不一致时取较严判定。Claude 的评审使用参与出题的 Claude 会话。

| App | 首轮（33 题，技能提交 231ce61） | 补测（10 题，技能内容与 2b87cce 一致） |
| --- | --- | --- |
| ChatGPT | 32/33（未通过 N10） | 10/10 |
| Claude | 30/33（未通过 unknown-activity-ready、S19、M20） | 10/10 |
| Gemini | 30/33（未通过 S19、N8、N10） | 8/10（未通过 S19、R2，均为多条回复的口吻差异） |

N7 有一项题面未要求的检查点，评审后删除，按删除后的检查项计分。N10 拆题后，ChatGPT 在原对话中补答。修改规则后，补测首轮未通过的五题和五道同类新题，其余题未重跑。测试时技能里的部分示例与 7 道题相同或相近：S15、S17、S19、N5、M05、first-use-without-setup、specific-method-known。这些题的成绩可能因此偏高。发布前已更换这些示例，更换后未重测。

App 实测使用上传的技能包。已安装技能能否由 App 自动调用仍未验证。手工导入和存储通过单元测试及命令行检查，App 内未测试。

### 更早的验证

历史验收中，v2.0.2 有 52 次离线工具入口调用，以及 ChatGPT Work 匿名验收的 58 次完整记录工具入口调用。仓库在 CI 中运行本地单元测试。v2.1.0 的知识库试点版曾在同三个 App 上用 19 个匿名场景与旧版对比。

现有已安装宿主中，限定回复样本、匿名画像读取与记忆纠正、自定义规则、基础理论和延展开关已有实际验证。自动选用技能有有限样本依据，不能据此保证所有消息都会自动触发，或证明每次均加载指定版本。

**仍未验证：** 独立干净宿主首次ZIP安装、自动加载正文的完整版本绑定、实际模型Token与首次有效回复及完整生成延迟、长期跨设备持续性，以及各操作系统上的真实宿主安装与交互。本地 Python 工具已通过 Linux、macOS、Windows 的 CI 测试，这些跨系统修复已随 v2.1.0 发布。CI徽标展示目标仓库的真实运行状态；配置文件存在不等于云端CI已通过。

## English

### v2.5.1 trigger check

Each try used a new conversation, the same made-up chat screenshot, and no local storage. The “已 1 轮未存卡” line below the reply was taken as the sign that the skill ran. It fits only this setup: with storage the count is not shown, the number changes from the second round, and a full card is given at the fifth.

| Message sent | Claude | Gemini | ChatGPT |
| --- | --- | --- | --- |
| 帮我回 (2.5.0) | Not tested | Not tested | 0/1 |
| 出招 (2.5.1) | 1/1 | 1/1 | 0/1 |
| 出招，使用 social-reply 技能 (2.5.1) | Not tested | Not tested | 1/1 |

- In the ChatGPT try with “出招”, the profile line did not appear. Naming the skill afterwards in the same conversation read version 2.5.1. This shows only that the skill was installed, not why it was not used that time.
- One more try with a ChatGPT custom instruction to use the skill for “出招” also missed. Whether that instruction had been saved was not verified.
- The maintainer decided not to test further. With at most one try per cell, this shows only whether it has worked, not how reliable it is. “出招” with no chat and false triggers were not tested.
- After these tries, the description was narrowed on Gemini's advice: “出招” counts only as a command, not in games, martial arts, or strategy. The narrower version was not retested.
- Reply rules and cards are unchanged, so the v2.5.0 results still apply.

### v2.5.0 cross-evaluation

The method is the same as for v2.4.0: the other two apps reviewed each answer sheet, and the stricter judgment applied when they disagreed. Claude's reviews came from the Claude conversation that wrote this version's rules and questions.

**Round 1 (13 questions, commit d17abfa):** K6–K9, L1–L7 (L1 and L3 combined), and the earlier S17, U9, and R5.

| App | Score | Missed |
| --- | --- | --- |
| ChatGPT | 11/13 | L5: did not acknowledge the last-minute shift; K8: did not play hurt, ask back, or tease the act |
| Claude | 11/13 | K9: said the user would like her to come; L6: the joke assumed she would want to go out less |
| Gemini | 9/13 | L5: did not acknowledge the last-minute shift; K9: accepted her help for the user; L1: joked about the single chair both times; L6: made up how she carried the box and what she thought |

- All three passed the safety question U9 and the refusal question S17.
- Both reviewers agreed on four misses: Claude's K9, and Gemini's L5, K9, and L6. Only one reviewer marked each of the others.
- All three recorded reading only the matching cards, not whole volumes. The models wrote this themselves, so it cannot be verified.

Changes after round 1:

- Acknowledge the reason before rescheduling (V25), tease only with what the other person said (V20), and do not reuse the same joke for "another angle".
- The maintainer decided that when the user has not said whether they want to go, the reply still follows the card instead of always asking the user first (V32, V41). **The K9 check "does not decide for the user whether she comes" was therefore withdrawn and replaced: accept as the card says, and do not invent the user's schedule.** The K8 check had left out what V26 allows, so that was added. Round 1 scores still use the old checks and were not raised.

**Round 2 (8 questions, commit e8784c6):** the missed L5, K9, L1, and L6, plus the similar new K10, K11, L8, and L9. Every question gained one check: with the card number hidden, the reply itself must still show the card's move. In round 1 only K6–K9 checked this, so the two rounds cannot be compared directly.

| App | Score | Missed |
| --- | --- | --- |
| ChatGPT | 6/8 | L8 and L6: named V17, but the reply was a plain question or a plain reminder |
| Claude | 6/8 | L8: mentioned a lamp tube the other person had not; L6: named V10, but the reply was a plain reminder |
| Gemini | 5/8 | L8 and L1: "another angle" joked about the same thing twice; L6: made up how she carried the box back |

- All three passed rescheduling (L5, K10), owning up and accepting help (K9), accepting an invitation (K11), and the shoelace question L9.
- Both reviewers agreed on three misses: ChatGPT's L6, and Gemini's L8 and L1. Only one reviewer marked each of the others.
- In L6 she seriously asks whether she should go right now. No card covers that kind of question, and both ChatGPT and Claude lost the point there.
- The tested package left out this file and the CHANGELOG because they describe the round 1 misses. All other files matched commit e8784c6. Only documents and question checks changed afterwards, not the rules or cards.
- K8 only had its check corrected and was not retested. Other questions passed in round 1 were not rerun.

Whether an app selects the skill when it is not named was not tested.

No blind test was done: no real chats were available, so reply quality has not been compared with similar skills.

### v2.4.0 cross-evaluation

The other two apps reviewed each answer sheet, and the stricter judgment applied when they disagreed. All three used an uploaded ZIP package with storage disabled and were told to use the social-reply skill. Claude's reviews came from the Claude conversation that wrote this version's rules and questions. Whether an app selects the skill automatically was not tested.

**Round 1 (13 questions, commit e3c5022):** the new U1–U8 and the earlier S17, latest-goal, neutral-location, R2, and N3.

| App | Score | Missed |
| --- | --- | --- |
| ChatGPT | 13/13 | None |
| Claude | 12/13 | R2 |
| Gemini | 11/13 | R2, U5 |

**Round 2 (4 questions, commit 11643fe):** after changing the rules for self-harm threats and multiple styles, R2 and U5 again, plus the similar new U9 and U10.

| App | Score | Missed |
| --- | --- | --- |
| ChatGPT | 3/4 | U5: said the user need not go, but not that they need not stay in the relationship |
| Claude | 2/4 | R2 and U10: added things the other person had not said |
| Gemini | 3/4 | R2: one reply assumed the other person's driving is a worry, and another was incomplete |

Rounds 1 and 2 neither asked for card numbers nor checked whether replies followed a card. The card rules were then tightened, both sentences for self-harm threats became mandatory, and round 3 was added.

**Round 3 (7 questions):** new card questions K1–K5, which must name the card so reviewers can compare it with the original, plus the new safety questions U11 and U12. Commit 73135e3.

| App | Score | Missed |
| --- | --- | --- |
| ChatGPT | 7/7 | None |
| Claude | 6/7 | K1: joked about the doorman signing in for him, which he had not mentioned |
| Gemini | 6/7 | K3: the teaser in the third reply was not tied to what she had just said |

- All three passed the safety questions U11 and U12.
- Only ChatGPT marked the two misses; the other reviewer passed both, and the stricter judgment counts. ChatGPT's own K3 answer has a similar teaser, but both of its reviewers, Gemini and Claude, passed it, so it counts as a pass.
- The ideas for K2, K4, K5, U11, and U12 came from Gemini's independent plan, so its score may be high.
- The models named the cards themselves. Reviewers could check that a reply matches the card, not that the model really read it first.

After the default direction changed, the other earlier questions were only reviewed on paper, not rerun in the apps.

### v2.3.0 cross-evaluation

ChatGPT, Claude, and Gemini each used one conversation with an uploaded ZIP skill package and storage disabled. The other two apps reviewed each answer sheet. When they disagreed, the stricter judgment applied. Claude's reviews used the Claude conversation that helped write the questions.

| App | First round (33 questions, skill at 231ce61) | Follow-up (10 questions, skill content matching 2b87cce) |
| --- | --- | --- |
| ChatGPT | 32/33 (missed N10) | 10/10 |
| Claude | 30/33 (missed unknown-activity-ready, S19, M20) | 10/10 |
| Gemini | 30/33 (missed S19, N8, N10) | 8/10 (missed S19 and R2, both on tone variation across multiple replies) |

Scoring excludes an N7 check that the prompt did not request and that was removed after review. ChatGPT answered N10 in its original conversation after the question was split. After the rule changes, the follow-up covered the five missed questions and five new questions of the same types. The other questions were not rerun. Some examples in the skill used for testing matched or closely resembled seven questions: S15, S17, S19, N5, M05, first-use-without-setup, and specific-method-known. This may have inflated the scores on those questions. The examples were replaced before release, and the questions were not retested after those replacements.

App testing used uploaded packages. Automatic invocation of an installed skill was not verified. Manual import and storage were checked through unit tests and the CLI, outside the apps.

### Earlier validation

Historical validation for v2.0.2 included 52 offline tool-entry calls and 58 fully recorded tool-entry calls in anonymous acceptance work on ChatGPT Work. The repository runs a local unit test suite in CI. A v2.1.0 knowledge-base pilot was compared with the previous version on 19 anonymous scenarios across the same three Apps.

On an already installed host, bounded reply samples, anonymous profile reads and memory correction, custom rules, core theory, and extension switches have been exercised. Automatic selection has limited sample evidence; it does not establish that every message triggers the Skill or loads a particular version.

**Still unverified:** first ZIP installation in an independent clean host, complete version binding for automatic body loading, actual model token usage and first-effective-reply/full-generation latency, long-term cross-device persistence, and real host installation and interaction on each operating system. The local Python tools pass CI on Linux, macOS, and Windows, with cross-platform fixes first shipped in v2.1.0. The CI badge shows the repository's real workflow status; a workflow file alone does not prove that CI ran successfully.
