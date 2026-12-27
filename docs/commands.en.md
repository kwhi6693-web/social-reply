# Command reference

[简体中文](commands.md) · [English](commands.en.md)

This page is for hosts and maintainers. Everyday users can ask in natural language and never need these commands. To install or download the latest version, see the [README](../README.md).

## Local entry points

These interfaces are for hosts and maintainers; ordinary users can use natural language. Commands accept JSON on stdin. A successful profile-card writes plain text on stdout; other results are JSON. Commands do not execute code embedded in input. PRIVATE_DIR represents an authorized private directory outside the Skill installation.

```bash
python3 -B scripts/social_reply.py --data PRIVATE_DIR init
python3 -B scripts/social_reply.py --data PRIVATE_DIR person-add
python3 -B scripts/social_reply.py --data PRIVATE_DIR context
```

Script paths are relative to the skill directory; run them by full path without changing the current directory. If python3 is unavailable, use python (or py on Windows).

After authorizing storage, use storage-bind to bind an existing private directory. Later commands such as context can then omit --data. The default locator lives in the current user's state directory (%LOCALAPPDATA% on Windows); --binding selects another private locator. For commands that open the database, an explicit --data takes precedence; storage-bind and storage-status read the locator directly. A binding does not contain the database and does not guarantee access after switching devices or clearing the workspace.

person-add input:

```json
{"identifier":"PERSON_A","aliases":["Example person"]}
```

context input:

```json
{"identifier":"PERSON_A","topic":"daily","mode":"reply","custom":{"max_chars":30}}
```

context returns material for the host model to turn into a reply. Do not display the full JSON to a user who asked for one sentence.

Voice learning defaults to on and uses only verified messages the user sent in one-to-one private chats. Global style becomes available after at least five fully self-written messages across two distinct chat events. Differences for a specific person stay in that person's configuration. The learning and first-use notice switches can be turned off separately. See [Voice](../references/voice.md).

When topic-specific plus general rules exceed 32 (16 before 2.4.0), processing explicitly switches to STANDARD and requests topic consolidation instead of silently dropping approved rules. Unrelated topics or people do not trigger this limit; existing rules and private data are preserved.

| Command | JSON fields |
|---|---|
| person-add / person-resolve / profile-get | identifier, optional aliases (empty when unknown); or alias; or identifier |
| aliases-set | identifier, aliases, expected; preserves person ID |
| source-add | identifier (null for global), kind, content; optional event_group, sent |
| claim-upsert | identifier, content, source_refs, evidence_type, confidence, reason, expected. Optional claim_id and status. Accepts free-text reaction claims. Use feedback-record for card-linked reactions. |
| profile-update | identifier, expected, source, ops (up to five tagged changes). For one-to-one private chats, source contains kind set to chat, bubbles (legacy content is not sampled), and event_group. See [Profiles and memory](../references/profile-memory.md). |
| suggestion-record | identifier, chat_source_id, replies, cards (an empty list when no card was used), topic, round, event_group. Stores up to 10 delivered versions per event as unsent, bound to the chat that generated them. |
| feedback-record | identifier, chat_source_id, suggestion_source_id. Returns adoption, judged_by, learnable and user_parts. Optional groups (one decision per user run), result, sent_reply (text, sticker or ordered array), cards, and suggestion_version. Explicit verbatim requires sent_reply. Explicit results take priority, while learning follows the text. Card reactions require category and reaction. See [Profiles and memory](../references/profile-memory.md). |
| style-update | Verify ordered messages (text, sticker or {id, text}) for chat_source_id. Optional groups (one decision per user run), ops and tuning. Compare bubbles and groups against the last 30 suggestion rounds within 30 days. Learn only the changed fragments for restyled or added replies. Exclude repeats from chats saved while learning was off. |
| style-notice-ack | Send {} after confirmed delivery of the first learning notice. Safe to repeat. |
| style-reset | Empty object. Clears SELF style samples, conclusions and all per-person tuning. |
| profile-card | identifier. Returns PROFILE and VOICE as two plain-text sections for one copy block. |
| card-check | identifier, content. Checks a pasted PROFILE v2.2 or v2.3 card against the target ID or registered alias and drops VOICE tuning for a different person. Read-only. |
| source-get / memory-list | source_id, identifier; or identifier, limit, offset |
| source-delete / person-delete | source_id, optional retain_anonymized replacement summary; or identifier, expected. Both accept optional delete_samples. The default, false, keeps the user's own messages as an unlinked style archive; true deletes them too. |
| config-get / config-set / config-reset | scope; scope, data, expected; scope, expected |
| cards-update | An empty object previews cards_added, cards_updated, cards_retired, local_changes_kept (shipped cards the user changed or removed) and local_rules_kept (rules the user added) without writing. After the user agrees, send confirmed=true and the previewed core_version as expected_version. |
| core-get / core-propose | optional version; rules, reason, optional replace_ids |
| core-adopt / core-rollback | proposal, expected_version, confirmed; or version, expected_version |
| extension-propose | scope, content, kind, source_refs, conditions; optional counterevidence |
| extension-transition | identifier, state, expected_version, confirmed; optional content (revised only) |
| extension-rollback / extension-delete / extension-list | identifier, version, expected_version, confirmed; or scope |
| export / restore | destination; or source, destination (new directory) |
| import | Preview with apply=false. On confirmation send apply=true and the returned preview. Select identifier and exactly one of content or local path. Optional format, session, display_name, self_speaker, speaker_roles, group_chat, nickname_confirmed, utc_offset, fields, attachments, include_messages, claims, style_ops. See [chat import](../references/chat-import.md). |
| migrate | records; dry-run by default, writes only with apply=true |
| health | empty object; checks database integrity and foreign keys |
| check-reply | reply, config; checks single-reply format, length, and avoided words only. Optional style_metrics takes voice_style.metrics from context and adds style_warnings, which flag clear departures from the user’s habits and are never violations |
| extract | archive, destination, optional budgets; no --data needed |
| storage-status | empty object; checks binding and file existence, not database integrity or durable cloud persistence |
| storage-bind | directory, expected, confirmed=true; expected from storage-status revision; does not create a database |
| storage-backup | destination (new private directory); saves snapshot.sqlite3 and recovery.json |
| storage-recover | manifest, destination (new private directory), confirmed=true; verifies before recovery and does not switch bindings automatically |
| user-status | optional identifier; effective settings, per-field sources and revisions, extension switches; compact profile and capacity warnings for a specified person |

Read expected from the latest profile-get or config-get; do not guess it. Report actual failures without claiming data was saved, loaded, or deleted.

context also accepts as_of (YYYY-MM-DD), preferably the client's current date; the default is UTC. Temporal reminders refresh even on cache hits without changing profiles or automatically revoking boundaries. For relative dates, valid_through is only a review aid derived from the record's update time, not proof of the original message date. “Recently” is not assigned an arbitrary expiry.

Common Chinese temporary phrases such as “明天” (tomorrow), “下周” (next week), “周末” (the weekend), “本月” (this month), and “今年” (this year) prompt conservative verification instead of unsupported deadlines. This keyword behavior is not proof of equivalent detection in every language. Keyword matching is not complete temporal language understanding; the host must still use the original text and current facts. The 64 KiB budget is checked after adding temporal reminders; overflow uses STANDARD consolidation while preserving claims and evidence.

## Settings and extensions

Settings: language, tone, max_chars, nickname, avoid, relationship_goal, output_mode, extension_enabled, extension_generate, extension_auto_lowrisk. scope is global, SELF, or a person ID. Per-turn custom settings apply only to that turn and do not change historical facts. config-reset resets its scope; export includes effective configuration.

Extensions are off by default. extension_enabled controls application; extension_generate controls proposing candidates. Disabling application while retaining branches does not change Core. extension-delete removes all branches and history in the specified scope. By default, activation requires review and user confirmation; Core imports follow a separate review process.

## Migration and recovery

1. Preserve original documents and videos. Check archive volumes, CRC, manifests, and duplicates; extract safely into a new private directory.
2. Prepare private migration JSON: each records item contains person_id (or null), aliases, content, and optional claims (a string array) and event_group.
3. Run migrate as a dry-run before apply. Sources are deduplicated by hash; claims automatically migrated from old summaries are unknown/pending, without claiming to reread original screenshots. Each item commits transactionally; interruption can be retried with the same mapping.
4. Put confirmed tone, boundaries, and current goals in the relevant private configuration. Preserve old documents without copying them into public rules.
5. export creates a consistent, unencrypted snapshot. restore targets a new directory and checks health without overwriting an existing directory. Local deletion does not erase original uploads or platform backups.

For routine backups, use storage-backup and keep the manifest with its snapshot. storage-recover checks size, SHA-256, schema, database integrity, and foreign keys before restoring into a new directory. Only after verified recovery, explicitly switch storage-bind using the latest binding revision. Preserve the original directory, older snapshots, and existing binding. Checksums detect corruption and mismatches; they do not provide encryption or a source signature. Local saving is not an external backup. Host persistence requires independent save evidence and a later recovery check.

After a skill update, the knowledge index, volumes, and voice guide take effect directly. For existing private storage, `context` and `user-status` report `theory_update_available` when newer cards were shipped. Nothing changes until the user asks to upgrade the cards; `cards-update` then applies them. Rules you changed, removed, or added are kept, and core-rollback can restore an earlier version.

## Updating the knowledge cards (maintainers)

Cards are hand-written in two places only: the full card in `references/kb/` and its row in `references/kb-index.md`. A script derives the rest.

1. **Edit a card:** change the full card. If its direction or situation changes, edit the index row too.
2. **Add a card:** take the next unused number, such as V40, up to V99. Add the full card to a volume and a row to the same volume's table in the index. A volume holds at most 32 cards.
3. **Retire a card:** delete the full card and its row. The number is recorded as retired and cannot be reused. Earlier records stay readable.
4. Run the command below. It checks numbers, volumes, and required parts, then syncs the core rules and the card count in the READMEs.

```bash
python3 -B scripts/update_cards.py
```

5. If something is wrong, it names the card and the missing part without writing any file. Fix it and run again until it reports `passed`.
6. Record the change in the CHANGELOG, raise the version, and follow the release steps. For edits to existing cards, passing checks and a maintainer read-through of the examples are enough. For a new card, also have another model that can watch video review it once against the source. Test in all three apps only when the reply rules change.

When a card comes from a video, hold to three points and keep study notes out of the repository:

- **Keep the chat exact:** copy the key lines word for word. Mark blurred, masked, or missing parts instead of filling them in. If the subtitles differ from the screenshot, the screenshot wins.
- **Match the subtitles:** state the purpose the presenter gives, and label your own inferences.
- **Carry both into the card:** the video notes hold the original lines and the purpose, without details that identify real people. Write the example replies separately.

The [Chinese version](commands.md) has a card template. Do not reuse test questions, real chats, or real names in the examples.

## Maintenance and validation

Run these from the repository. The installable packages leave out the maintenance tools and tests.

```bash
python3 -B scripts/validate_skill.py
python3 -B -m unittest discover -s tests -v
python3 -B scripts/benchmark.py
```

The benchmark measures local context preparation: SQL reads, logical data files, bytes, and token counts when available. If host first-token timing, billed tokens, or complete model generation latency cannot be observed, mark them unverified rather than substituting local milliseconds.

The anonymous scenarios in tests/scenarios.json are for checking reply quality on a target host. For cross-evaluation results, see the [validation record](validation.md).

## Building the packages

Commit first, then build from that commit. The script uses only the Python standard library and the git command. Uncommitted changes never enter a package.

```bash
python3 -B scripts/build_release.py --commit HEAD --output OUTPUT_DIR
```

OUTPUT_DIR must be an empty or new directory outside the repository. The script writes four files:

- General package `social-reply-vVERSION.zip`, with social-reply/ as its root folder.
- Gemini package `social-reply-vVERSION-gemini.zip`, with SKILL.md at the top level. It leaves out files starting with .git, .github, agents/ and .svg files, and renames LICENSE to LICENSE.txt with its links updated. All other files are identical.
- `SHA256SUMS.txt` and `manifest.json`, with checksums and file lists for both packages.

File times come from the first CHANGELOG date. Building the same commit again gives byte-identical files. If the release date changes, update and commit that date before rebuilding.

## Release steps

The README names the new version before the release exists, while the latest-release link changes only after publishing. Merge and publish in one sitting. If that isn't possible, don't merge yet.

1. In the PR, fill in the follow-up results and set the first CHANGELOG date to the release day. Check that nothing for this version is still marked pending in the CHANGELOG, READMEs, or docs/validation.md.
2. Wait for CI to pass on all three systems, confirm there are no open issues, then merge.
3. Immediately run build_release.py on the merged commit, and put the `vVERSION` tag on that same commit.
4. Publish the release as the latest, with all four generated files attached.
5. Open the latest-release link and confirm the version. Download both ZIPs and check them against SHA256SUMS.txt.

If publishing fails, fix that first. If it can't be fixed quickly, revert the README version change so users don't follow new instructions with an old download.

The public package contains general rules, tools, and documentation only. Real records, private databases, exports, credentials, machine paths, private locators, and workspace Git history do not belong in it. Automated scanning still needs human review.
