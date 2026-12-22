# 互评与验证记录 · Validation record

[中文](#中文) · [English](#english)

## 中文

### v2.3.1 补测

范围：新题 U1–U8，以及旧题 S17、latest-goal、neutral-location、R2、N3，共 13 题。每个 App 用一个对话，明说「使用 social-reply 技能」，每份答卷由另外两家评审，意见不一致时取较严判定。

默认方向改变后，已逐题核对其余旧题的题面和检查项，没有发现与新规则冲突的要求。这只是书面核对，没有在 App 里重跑。技能能否由 App 自动触发也不在本次补测范围内。

结果：待补。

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

### v2.3.1 follow-up

Scope: 13 questions, covering the new U1–U8 and the earlier S17, latest-goal, neutral-location, R2, and N3. Each app uses one conversation and is told to use the social-reply skill. The other two apps review each answer sheet, and the stricter judgment applies when they disagree.

After the default direction changed, the prompts and checks of the other earlier questions were reviewed one by one, and none conflicts with the new rules. That was a review on paper, not a rerun in the apps. Whether an app selects the skill automatically is also outside this follow-up.

Results: pending.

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
