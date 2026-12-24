# 💬 Social Reply

[English](README.md) · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

[![Version](https://img.shields.io/badge/Version-2.5.1-0e7490?style=flat-square)](CHANGELOG.md)
[![Validation](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml/badge.svg)](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-2f855a?style=flat-square)](LICENSE)

**A reply skill for dating and flirty private chats. Send your AI the chat text or a screenshot and get one reply that sounds like you, ready to send.**

👉 **[Download the latest version](https://github.com/kwhi6693-web/social-reply/releases/latest)** · This page describes **v2.5.1**

## See it in action

**Flirting**

> Them: just went down for coffee and nearly tripped over a corgi
>
> Reply: with those legs? how did it even get in your way

**Making plans when something comes up**

> Them: can't do wednesday night, helping a friend move an easel
>
> Reply: thursday then? no way that easel needs two days

**Already together**

> Them: I watered the balcony plants and basically flooded the place
>
> Reply: they were thirsty, not asking for a pool

## Install

1. Download the package for your app:

   | Your app | Download | Difference |
   | --- | --- | --- |
   | ChatGPT, Claude, and other apps that support Agent Skills | [**General package** social-reply-v2.5.1.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip) | Everything sits inside a social-reply folder |
   | Gemini | [**Gemini package** social-reply-v2.5.1-gemini.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1-gemini.zip) | SKILL.md is at the top level |

2. Import the ZIP with your app's upload or install skill feature. If you can't find it on your phone, upload from the web version on a computer. You can also unzip it by hand and reload:
   - General package: unzip it straight into your agent's skills directory.
   - Gemini package: create a `social-reply` folder inside the skills directory first, then unzip into that folder.

   Either way, the entry file should end up at `skills-directory/social-reply/SKILL.md`.
3. Send a chat and say, “Use the social-reply skill to help me reply.”

**Let an assistant on your computer install it:** in Claude Code, Codex, or another assistant that can work with files, send:

```text
Install this skill for me: https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip . Unzip it into your skills directory, then tell me its version number.
```

**Updating:** the skill does not update itself. Ask for its version number and compare the answer with the [release page](https://github.com/kwhi6693-web/social-reply/releases/latest). If there is a newer version, download the new ZIP and replace the old one. Existing conversations may keep using the old rules, so start a new one after updating. If you use local storage, also say “upgrade the knowledge cards” to bring its cards up to date.

Use the packages attached to the release, not the Source code archives that GitHub generates. To check a download, use SHA256SUMS.txt on the same page.

## How to use it

Send a chat screenshot or text and add a trigger phrase. There is no profile to set up and no questionnaire.

**The most reliable phrase** names the skill, so use it in any app:

```text
出招，使用 social-reply 技能
```

(“Make a move, using the social-reply skill.” In English, “Use social-reply to help me reply” names it too.)

**To type less, let your phone fill it in** when you type `cz`:

- iPhone: Settings → General → Keyboard → Text Replacement, tap +, enter the phrase above, and set the shortcut to `cz`.
- Android: look for a personal dictionary or shortcuts in your keyboard's settings and add the same entry. Names vary by keyboard.

“出招” alone also works if the app recognizes it. In our checks it worked once each in Claude and Gemini, and ChatGPT missed it.

Other things you can say:

```text
出招
Help me reply.
That doesn't sound like me. Shorter, less formal.
Try a different angle.
Quick, just the reply.
Why this reply?
Two more options, each with a different tone.
No emoji with this person from now on.
What do you remember?
```

- **Different angle** takes another approach. **Quick** gives only one line you can send. **Why** explains the choice in a sentence or two.
- **Keep each person in one conversation** so their profile carries on. In ChatGPT and Claude you can also make a project per person and keep their card there.
- If you don't mention the relationship, it assumes you'd like to get closer. Replies stay natural and don't push.
- If you're just friends, say so once, for example, “We're only friends.”
- Coworkers, clients, teachers, students, family, and work or school matters get a normal reply by default. It turns romantic only if you say you like someone, such as a coworker.
- It won't take a romantic direction after a clear no, or when either person may be a minor.
- It supports one-to-one private chats only, not group chats.

## What it can do

- **Sound like you:** it gradually learns your tone from messages you really sent, then checks each reply against your usual length, punctuation, and emoji. This is on by default, and you can say “turn off style learning” at any time.
- **Remember them:** each person has a separate profile for boundaries, preferences, and how they react to jokes. You can correct or delete it.
- **Work from real methods:** 41 method cards cover banter, invitations, being put off, being turned down, and reading interest.
- **Shape your image:** for example, “I want to come across as calmer with her,” while keeping your own habits.
- **Import chat history:** it accepts text, screenshots, txt, md, csv, and json.
- **Put safety first:** when there is a real risk of self-harm, violence, stalking, or blackmail, it drops the dating advice and helps with safety first.

For everyday couple chats, it currently focuses on natural wording and your own voice. It does not have many dedicated methods for them yet.

## Compatibility and known limits

- **What you need:** an app or agent that supports Agent Skills, plus image input for screenshots. Ordinary replies don't need Python.
- **Long-term storage:** saving profiles and style locally needs Python 3.10+ and a folder you authorize. Without them, say “give me the card” and paste it in whenever you start a new conversation.
- **It can be wrong:** your app's model writes the replies, so results vary between apps. Read each one before you send it.
- **What it won't do:** it doesn't send messages, monitor chats, or promise how the other person will react.
- **Privacy:** the packages contain nobody's chats. Your app's model processes what you send, so check that app's privacy terms.

v2.3.0 was cross-evaluated on ChatGPT, Claude, and Gemini. In the first round of 33 questions they passed 32, 30, and 30. After rule changes, a 10-question follow-up gave 10, 10, and 8. Seven questions resembled examples in the skill at the time, so those scores may be high, and they were not retested after the examples were replaced. v2.4.0 changed the card and safety rules. In its last round of 7 questions they passed 7, 6, and 6, and all three passed both safety questions. The two misses were an added detail in a joke and a loosely tied teaser. In the first v2.5.0 round of 13 questions they passed 11, 11, and 9, and all passed the safety question. After rule changes, an 8-question follow-up with stricter grading gave 6, 6, and 5. All three passed rescheduling, owning up, and accepting invitations. The misses were small made-up details in jokes, "another angle" reusing the same joke, and replies that did not show the card. For every round, see the [validation record](docs/validation.md).

## Documentation and license

- [Changelog](CHANGELOG.md) (Chinese)
- [Command reference](docs/commands.en.md): local commands, settings, migration, recovery, and maintenance
- [Validation record](docs/validation.md)
- Design notes (Chinese): [architecture](references/architecture.md), [profiles and memory](references/profile-memory.md), [voice](references/voice.md), [safety](references/safety.md)

Code and original documentation use the [MIT](LICENSE) license. It does not grant rights to third-party videos or user materials.
