# 💬 沟通辅助 · Social Reply

[English](README.md) · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

[![Version](https://img.shields.io/badge/Version-2.5.1-0e7490?style=flat-square)](CHANGELOG.md)
[![Validation](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml/badge.svg)](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-2f855a?style=flat-square)](LICENSE)

**专做恋爱和暧昧私聊的回复技能：把聊天文字或截图发给 AI，拿到一条像你本人说的、可以直接发送的回复。**

👉 **[下载最新版](https://github.com/kwhi6693-web/social-reply/releases/latest)** · 本页对应版本：**v2.5.1**

## 看看效果

**暧昧期**

> 对方：刚下楼买咖啡，差点被一只柯基绊倒
>
> 回复：它腿那么短 怎么做到的

**约人碰到事**

> 对方：周三晚上不行 要帮朋友搬画架
>
> 回复：那周四吧 画架总不用搬两天

**已经在一起**

> 对方：我把阳台的绿萝浇得水漫金山了
>
> 回复：它是渴 不是想游泳

## 安装

1. 按你用的 App 点一个下载：

   | 你用的 | 点这里下载 | 区别 |
   | --- | --- | --- |
   | ChatGPT、Claude 和其他支持 Agent Skills 的 App | [**通用包** social-reply-v2.5.1.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip) | 文件都在 social-reply 文件夹里 |
   | Gemini | [**Gemini 包** social-reply-v2.5.1-gemini.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1-gemini.zip) | SKILL.md 在最外层 |

2. 在 App 里用“上传技能”或“安装技能”功能导入这个 ZIP。手机上找不到上传入口时，用电脑打开网页版上传。也可以手动解压，再重新加载：
   - 通用包：直接解压到 agent 的技能目录。
   - Gemini 包：先在技能目录里新建 `social-reply` 文件夹，再解压到这个文件夹里。

   放好后，两种包的入口都应是 `技能目录/social-reply/SKILL.md`。
3. 发一段聊天，说“使用 social-reply 技能，帮我回一句”。

**让电脑上的 AI 助手帮你装**：在 Claude Code、Codex 这类能操作文件的助手里，发这一句：

```text
帮我安装这个技能：https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip 。解压到你的技能目录，装好后告诉我版本号。
```

**怎么更新**：技能不会自动更新。问它“你的版本号是多少”，再和[下载页](https://github.com/kwhi6693-web/social-reply/releases/latest)比一下。有新版就下载新的 ZIP，替换旧的。旧对话可能还在用旧规则，更新后请开新对话。有本地存储的，再说一句“升级知识卡”，就能把本地的卡片也换成新版。

请下载发布页附带的安装包，不要用 GitHub 自动生成的 Source code 压缩包。想核对文件，可用同页的 SHA256SUMS.txt。

## 怎么用

发聊天截图或文字，再加一句口令，不用先建档或填问卷。

**最稳的口令**，写明了技能名，各家 App 都建议用这句：

```text
出招，使用 social-reply 技能
```

**嫌长，就让手机自动补全**，以后只打 `cz`：

- iPhone：设置 → 通用 → 键盘 → 文本替换，点 ＋，短语填上面那句，输入码填 `cz`。
- 安卓：在输入法设置里找“个人词典”或“快捷短语”，同样添加。名称因输入法而异。

只说“出招”也可以，但要看 App 认不认。实测 Claude 和 Gemini 各触发过一次，ChatGPT 没认出来。

其他常用说法：

```text
出招。
出招，温柔一点。
不像我，短一点，少点客套。
换个思路。
急。
为什么这样回？
多给我两条，口气不一样的。
对这个人以后不加表情。
你记住了什么？
```

- **换个思路**：换一种做法重写。**急**：只给一句能直接发的。**为什么**：用一两句大白话说理由。
- **同一个人，尽量在同一个对话里聊**，画像会一直接着用。ChatGPT 和 Claude 也可以给每个人建一个“项目”，把 TA 的画像卡放进去。
- 没说明关系时，默认你想和对方更进一步，回复会自然地拉近距离，但不硬撩。
- 只是普通关系，说一声就行，例如“我们只是普通朋友”。
- 同事、客户、师生、家人和工作学业的事，默认正常回。你说明喜欢同事等对象时，才往恋爱方向回。
- 对方已明确拒绝，或任何一方可能是未成年人时，不会往恋爱方向回。
- 只支持一对一私聊，不处理群聊。

## 主要能力

- **回得像你**：从你真实发出的消息里慢慢学你的语气，写完再对照你平时的句子长短、标点和表情。默认开启，随时可以说“关闭风格学习”。
- **记得对方**：每个人一张画像，记下边界、偏好和对玩笑的反应，互不混淆，可以纠正和删除。
- **有方法可依**：41 张方法卡，覆盖日常接梗、邀约、被推脱、被拒绝和判断兴趣等情境。
- **塑造形象**：例如“在她面前我想稳重一点”，同时保留你自己的说话习惯。
- **导入聊天记录**：支持文字、截图、txt、md、csv 和 json。
- **安全优先**：遇到自伤、暴力、跟踪、勒索等现实危险，会停下恋爱话术，先帮你处理安全。

情侣日常目前以自然表达和贴合本人语气为主，专门方法还不多。

## 兼容性与已知限制

- **需要什么**：支持 Agent Skills 的 App 或 agent，看截图还需要识图能力。普通回复不需要 Python。
- **长期保存**：本地保存画像和风格，需要能运行 Python 3.10+ 并获得你授权的目录。没有这些条件时，说“给我卡”，以后开新对话时贴回即可。
- **会出错**：回复由 App 的模型生成，不同 App 结果可能不同。发送前请自己看一眼。
- **不会做**：不自动发送消息，不监听聊天，不保证对方的反应。
- **隐私**：安装包不含任何人的聊天。你发的内容会由所用 App 的模型处理，请看该 App 的隐私说明。

v2.3.0 在 ChatGPT、Claude、Gemini 上做过互评。首轮 33 题，三家依次通过 32、30、30 题。改完规则后补测 10 题，依次通过 10、10、8 题。其中 7 题与当时技能里的示例相近，成绩可能偏高，换掉示例后没有重测。v2.4.0 改了用卡和安全规则，最后一轮 7 题，三家依次通过 7、6、6 题，两道安全题都通过。没过的两题是调侃时补了小细节、悬念接得不紧。v2.5.0 首轮 13 题，三家依次通过 11、11、9 题，安全题都通过。改完规则后补测 8 题，评分更严，依次通过 6、6、5 题。改期、认错和接约都通过，没过的是玩笑带进小细节、“换个思路”没换开，以及看不出照了卡。每一轮的结果见[互评与验证记录](docs/validation.md)。

## 文档与许可

- [更新记录](CHANGELOG.md)
- [命令说明](docs/commands.md)：本地命令、配置字段、迁移、恢复和维护
- [互评与验证记录](docs/validation.md)
- 设计文档：[架构](references/architecture.md)、[画像记忆](references/profile-memory.md)、[说话风格](references/voice.md)、[安全处理](references/safety.md)

代码和自写文档采用 [MIT](LICENSE) 许可。第三方视频和用户资料的权利不由本许可授予。
