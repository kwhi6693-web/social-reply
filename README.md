# 💬 Social Reply

[English](README.md) · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

[![Version](https://img.shields.io/badge/Version-2.5.1-0e7490?style=flat-square)](CHANGELOG.md)
[![Validation](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml/badge.svg)](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-2f855a?style=flat-square)](LICENSE)

**A reply skill for dating and flirty private chats. Send your AI a chat screenshot or text and get one reply that sounds like you, ready to send.**

> Them: just went down for coffee and nearly tripped over a corgi
>
> Reply: with those legs? how did it even get in your way

👉 **[Download the latest version](https://github.com/kwhi6693-web/social-reply/releases/latest)** · This page describes **v2.5.1**

[What it solves](#what-it-solves) · [Features](#features) · [Install](#install) · [How to use it](#how-to-use-it) · [Notes for ChatGPT](#notes-for-chatgpt) · [Input and output examples](#input-and-output-examples) · [Limits](#compatibility-and-known-limits)

## What it solves

| Your problem | How it helps |
| --- | --- |
| You stare at a message and don't know what to say | It gives one reply you can send, not a pile of options and analysis |
| AI replies sound stiff and nothing like you | It learns your tone from messages you really sent, and avoids customer-service wording and empty praise |
| You have to explain who they are every time | Each person has a profile with their boundaries, preferences, and reactions to jokes |
| You can't tell a brush-off from a real conflict | It picks a method from what they actually said: reschedule when that fits, stop after a clear no |
| You worry the AI will make things up | Its rules allow only what the chat says, with no invented experiences for you or them |

## Features

- **One reply you can send:** want more options, a softer tone, or something shorter? Just say so.
- **Work from real methods:** 41 method cards cover banter, invitations, being put off, being turned down, and reading interest. Every reply is meant to follow a card, except for cases such as group chats, safety, work matters, family, and teachers or students.
- **Sound like you:** it gradually learns your tone from messages you really sent. This takes effect only after at least 2 chats and 5 messages you wrote yourself. It is on by default, and you can say “turn off style learning” at any time.
- **Remember them:** each person has a separate profile, which you can correct or delete.
- **Shape your image:** for example, “I want to come across as calmer with her,” while keeping your own habits.
- **Import chat history:** it accepts pasted text, screenshots, txt, md, csv, and json. A csv needs three columns: time, speaker, and content. ChatLab json is recognized automatically, other json needs you to say which field is which, and Excel files must be saved as csv first. With local storage, you see a summary and confirm before anything is saved. Without it, you get the summary and a profile card right away if it can tell which side is you and who the other person is; if not, it asks first. It supports one-to-one private chats only. See the [import notes](references/chat-import.md) (Chinese).
- **Put safety first:** when there is a real risk of self-harm, violence, stalking, or blackmail, it drops the dating advice and helps with safety first.

## Install

1. Download the package for your app:

   | Your app | Download | Difference |
   | --- | --- | --- |
   | ChatGPT, Claude, and other apps that support Agent Skills | [**General package** social-reply-v2.5.1.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip) | Everything sits inside a social-reply folder |
   | Gemini | [**Gemini package** social-reply-v2.5.1-gemini.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1-gemini.zip) | SKILL.md is at the top level |

2. Upload the ZIP on your app's skills page without unzipping it. Sending the ZIP in a chat does not install it. If you can't find the upload option on your phone, use the web version in a browser. ChatGPT needs an account that supports skills and allows uploads; see [Notes for ChatGPT](#notes-for-chatgpt).
3. Start a new conversation without uploading anything and send, “Use the installed social-reply skill, read its scripts/sr/__init__.py, and tell me the version number in it. If you can't read that file, say so, and don't use a number from anywhere else.” If it answers 2.5.1, the app can read the new version.

**Let an assistant on your computer install it:** in Claude Code, Codex, or another assistant that can work with files, send:

```text
Install this skill for me: https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip . Unzip it into your skills directory, then tell me its version number.
```

<details>
<summary>Install by unzipping it yourself</summary>

- General package: unzip it straight into your agent's skills directory.
- Gemini package: create a `social-reply` folder inside the skills directory first, then unzip into that folder.

Either way, the entry file should end up at `skills-directory/social-reply/SKILL.md`.

</details>

**Updating:** the skill does not update itself. Ask for its version number and compare the answer with the [release page](https://github.com/kwhi6693-web/social-reply/releases/latest). If there is a newer version, download the new ZIP, replace the old one, and start a new conversation. If you use local storage, also say “upgrade the knowledge cards” to bring its cards up to date.

Use the packages attached to the release, not the Source code archives that GitHub generates. To check a download, use SHA256SUMS.txt on the same page.

## How to use it

**Send a chat screenshot or text and add this phrase.** There is no profile to set up and no questionnaire.

```text
出招，使用 social-reply 技能
```

It means “make a move, using the social-reply skill.” It names the skill, so use it in any app. In English, “Use the social-reply skill to help me reply” names it too. “出招” alone also works if the app recognizes it.

**To type less, let your phone fill it in** when you type `czz`:

- iPhone: Settings → General → Keyboard → Text Replacement, tap +, enter the phrase above, and set the shortcut to `czz`.
- Android: look for a personal dictionary or shortcuts in your keyboard's settings and add the same entry. Names vary by keyboard.
- `czz` rarely clashes with common pinyin abbreviations. Pick another shortcut if you prefer.

Once the skill has started, you can go on with:

| You say | What it does |
| --- | --- |
| 出招，急 (“make a move, quick”) | Gives only one line. With a screenshot or longer private chat where the speakers are clear, the profile is still updated, just not shown this time. Safety cases, group chats, and unclear speakers keep their own rules |
| Different angle | Rewrites the reply with another approach |
| Quick | Gives only one line you can send, with nothing attached |
| Why | Explains the choice in a sentence or two |
| That doesn't sound like me, make it shorter | Rewrites it, for this time only |
| Two more, each with a different tone | Gives as many as you ask for |
| We're only friends | Stops taking a romantic direction |
| No emoji with this person from now on | Keeps doing that if it can store it. If not, it applies it this time and tells you it was not saved |
| Give me the card | Gives a profile card to paste into your next conversation |
| What do you remember? | Lists it in plain words |

- **The trigger counts only when you say it yourself.** “出招” inside a chat screenshot, or in talk about games, martial arts, or strategy, does not count.
- If you send only “出招” with no new chat, it first answers any chat in this conversation that has no reply yet.
- **Keep each person in one conversation** so their profile carries on. In ChatGPT and Claude you can also make a project per person and keep their card there.
- If you don't mention the relationship, it assumes you'd like to get closer. Replies stay natural and don't push.
- In a romantic direction, if they invite you and you don't say whether you want to go, it replies as if you do. If you don't, say so. It won't agree by default to paying, lending or borrowing, physical contact, or commitment.
- Family always gets a normal reply. Coworkers, clients, teachers, students, and work or school matters get one by default too. It turns romantic only if you say you like the person, and practical matters still come first.
- It won't take a romantic direction after a clear no, or when either person may be a minor.

### Notes for ChatGPT

> [!IMPORTANT]
> **In ChatGPT, use the phrase that names the skill.** With only “帮我回” (“help me reply”) or “出招”, it may skip the skill and write a reply by itself.

**What we saw (2026-12-24, new conversation plus a screenshot, one try each)**

| Sent in ChatGPT | Version | Did we see the skill's output? |
| --- | --- | --- |
| 帮我回 | v2.5.0 | No |
| 出招 | v2.5.1 | No |
| 出招，使用 social-reply 技能 | v2.5.1 | **Yes** |

These are very few tries, and the skill description was narrowed afterwards without a retest, so we can't promise it starts every time.

- **How to tell whether it probably started:** without local storage, the first screenshot in a new conversation usually gets a line below the reply ending with “已 1 轮未存卡” (“1 round since the last card”). If you don't see it, send the phrase again. It is not a perfect test: the line is missing when you say “quick,” quote only one message, or use local storage, and the number changes in later rounds.
- **If it still doesn't start:** type `@` in the message box and pick social-reply from the list. This comes from [OpenAI's documentation](https://learn.chatgpt.com/docs/build-skills), and we have not tested it.
- **How to install it:** in the sidebar, open Plugins → Skills → Add → Upload from your computer. To update, delete the old one first, then upload the new one.
- **Check again on another device:** whether skills are available and whether they sync can depend on your plan, workspace settings, and which app you use, so go by [OpenAI's page](https://help.openai.com/en/articles/20001066-skills-in-chatgpt). When you switch between phone and desktop, check the version as in step 3 of the install steps.

## Input and output examples

All chats are made up. Examples 1 and 4 are translated from Chinese.

### 1. A screenshot

**Input:** a chat screenshot plus the phrase. The screenshot starts at a time marker, so you can see Cheng spoke first.

```text
Today 18:42
Cheng: a new noodle place opened downstairs, I queued for forty minutes
Me: that long? did you get to eat
Cheng: I did
Cheng: but the one I really wanted had just sold out
```

**Output** (a real answer from v2.5.1 in Claude)

```text
next time I'll do the queuing, you're in charge of ordering that one

Profile (Cheng): [Rhythm] they started this chat, sharing the noodle queue (×1); [Reactions] asked “did you get to eat” → they went on to say the one they wanted had sold out (×1). 1 round since the last card

I've started learning how you talk. You can say “turn off style learning” or “stop reminding me” at any time
```

| Part | What it is |
| --- | --- |
| First line | The reply, ready to copy and send |
| Profile line | What was noted this round. It is for you, so don't send it |
| Last line | The first-time learning notice, shown only once |

The same picture gets different answers in different apps and on different tries.

### 2. Quoting one message

If you quote one message and there is no longer chat, you get only the reply, with no profile line. Pasting a longer one-to-one chat works like a screenshot: the profile is updated only when the other person and the speakers are clear, and otherwise it asks first.

| They say | Reply |
| --- | --- |
| (you just asked if Wednesday night works, nothing agreed yet) can't do wednesday night, helping a friend move an easel | thursday then? no way that easel needs two days |
| I watered the balcony plants and basically flooded the place | they were thirsty, not asking for a pool |

### 3. Asking for changes

Each one follows example 1 on its own, not one after another. They illustrate the rules and are not recorded answers.

| You say | Output |
| --- | --- |
| Different angle | you survived the whole forty minutes and lost at the last step |
| Quick | I'll queue next time, you just focus |
| Why | They missed the one they wanted most, so suggesting a next time keeps the chat going better than just “what a shame.” |

### 4. Asking for the card

**Input:** after example 1, say `Give me the card`

**Output:** one block of text to copy. Paste it into a new conversation and the skill picks up where you left off. The first time, a short tip on using it follows. The card keeps its Chinese labels.

```text
[SOCIAL-REPLY PROFILE v2.3]
对象: 阿澄 | 更新: 2026-12-24 | 轮次: 1
本轮变化: +节奏 1，反应 1
上轮建议: V17 | "那下次换我去排 你负责点那款"

[节奏]
- (fact|medium) 这段是对方先开口，分享排队吃面 [×1]

[反应]
- (fact|medium) 追问吃上了吗 → 对方接着说最想吃的那款卖完了 [×1]
[/SOCIAL-REPLY PROFILE]
[SOCIAL-REPLY VOICE v2.3]
状态: 学习开启 | 提示: 已显示 | 样本: 1 次聊天 / 1 条 | 生效: 否
[/SOCIAL-REPLY VOICE]
```

### 5. When it gives no suggestion

| Input | Output |
| --- | --- |
| A group chat screenshot | It says it can't handle group chats and supports only one-to-one private chats |
| Only “出招”, with no unanswered chat in the conversation | It asks you to send the chat screenshot or text |

## Compatibility and known limits

- **What you need:** an app or agent that supports Agent Skills, plus image input for screenshots. Ordinary replies don't need Python.
- **Long-term storage:** saving profiles and style locally needs Python 3.10+ and a folder you authorize. Without them, use “give me the card.”
- **It can be wrong:** your app's model writes the replies, and a joke may include a small detail nobody mentioned. Read each reply before you send it.
- **No dedicated method yet:** comforting someone, everyday check-ins, saying you miss them, and a serious “should I do this?” use the closest card for now.
- **What it won't do:** it doesn't handle group chats, send messages, monitor chats, or promise how the other person will react.
- **Privacy:** the packages contain nobody's chats. Your app's model processes what you send, so check that app's privacy terms.

### Test scores

ChatGPT, Claude, and Gemini graded one another, and the stricter judgment counted when they disagreed.

| Version and round | ChatGPT | Claude | Gemini |
| --- | --- | --- | --- |
| v2.5.0 round 1, 13 questions | 11 | 11 | 9 |
| v2.5.0 round 2, 8 questions, stricter grading | 6 | 6 | 5 |

All three passed the safety and refusal questions in round 1. Most misses were small made-up details in jokes, “different angle” reusing the same joke, and replies that did not show the card. v2.5.1 did not change the reply rules, so it was not retested. It has not been compared with similar skills on real chats. For earlier versions and every question, see the [validation record](docs/validation.md).

## Documentation and license

- [Changelog](CHANGELOG.md) (Chinese)
- [Command reference](docs/commands.en.md): local commands, settings, migration, recovery, and maintenance
- [Validation record](docs/validation.md)
- Design notes (Chinese): [architecture](references/architecture.md), [profiles and memory](references/profile-memory.md), [voice](references/voice.md), [safety](references/safety.md)

Code and original documentation use the [MIT](LICENSE) license. It does not grant rights to third-party videos or user materials.
