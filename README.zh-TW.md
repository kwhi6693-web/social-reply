# 💬 溝通輔助 · Social Reply

[English](README.md) · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

> 想表達的是真實的你，發出去的話也應該如此。

[![Agent Skill](https://img.shields.io/badge/Type-Agent%20Skill-3f4856?style=flat-square)](SKILL.md)
[![Version](https://img.shields.io/badge/Version-2.3.0-0e7490?style=flat-square)](CHANGELOG.md)
[![Validation](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml/badge.svg)](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-2f855a?style=flat-square)](LICENSE)
[![Reply](https://img.shields.io/badge/Reply-One%20best%20reply-7c3aed?style=flat-square)](SKILL.md)
[![Memory](https://img.shields.io/badge/Memory-Private%20by%20design-0e7490?style=flat-square)](references/profile-memory.md)

**直達：** [開始使用](#-直接使用) · [安裝](#-安裝與資料包區別) · [功能地圖](#-功能地圖) · [驗收範圍](#-驗收與相容性) · [開發維護](#-維護)

## 🎯 一句話，剛剛好

收到訊息，不知道怎麼回？把對話文字或截圖交給溝通輔助：結合真實語境、你的意願與表達偏好，預設給你**一條自然、可直接發送的回覆**。

朋友、熟人和關係溝通都可以使用，無需先給關係貼標籤。需要回顧時再展開；適合不回覆時，也會直接說明。

```text
幫我回一句，自然一點，不加表情。
不像我，少一點客套。
對這個人以後簡短一些。
查看你記住了什麼。
```

**你決定表達什麼，Skill 幫你表達得更合適。** 不猜測未提供的事實，不把推斷寫成對方的真實心理。

## 🧩 功能地圖

| 你需要什麼 | Skill 怎麼幫你 |
|---|---|
| 💬 現在就回 | 結合當前事實，預設輸出一條成稿，要幾條給幾條 |
| 🎛️ 更像自己 | 單次、人物專屬、全域和長期偏好分開管理 |
| 🧠 記住重要的事 | 精簡畫像與原始證據分離，支援糾正、匯出和關聯刪除 |
| 📚 有依據地參考 | 39條基礎方法按主題讀取，保留適用條件與來源說明 |
| 🌱 慢慢積累經驗 | 延展預設關閉，可審核、啟停、撤銷；與基礎理論獨立 |
| ⚡ 日常保持輕快 | 快速、標準和深度路徑分開，無關資料不預設全量載入 |
| 🔐 資料由你管理 | 私人資料與安裝目錄分開，支援校驗後的備份和新目錄恢復 |

八個邏輯功能層，由四個核心模組實現。詳見[架構說明](references/architecture.md)。

## 🧪 驗收與相容性

此儲存庫版本為 **v2.3.0**。

本版新增風格學習、全域與單人形象、記錄對方說話習慣的畫像第八欄及私聊匯入。

### v2.3.0 互評

ChatGPT、Claude、Gemini 各用一個對話，上傳 ZIP 技能包，均未啟用儲存。每份答卷由另外兩家評審，意見不一致時採較嚴格的判定。Claude 的評審使用參與出題的 Claude 對話。

| App | 首輪（33 題，技能提交 231ce61） | 補測（10 題，技能內容與 2b87cce 一致） |
| --- | --- | --- |
| ChatGPT | 32/33（未通過 N10） | 10/10 |
| Claude | 30/33（未通過 unknown-activity-ready、S19、M20） | 10/10 |
| Gemini | 30/33（未通過 S19、N8、N10） | 8/10（未通過 S19、R2，均為多條回覆的口吻差異） |

N7 有一項題目未要求的檢查點，評審後移除，按移除後的檢查項目計分。N10 拆題後，ChatGPT 在原對話中補答。修改規則後，補測首輪未通過的五題和五道同類新題，其餘題目未重跑。測試時技能中的部分示例與 7 道題相同或相近：S15、S17、S19、N5、M05、first-use-without-setup、specific-method-known。這些題的成績可能因此偏高。發布前已更換這些示例，更換後未重測。

App 實測使用上傳的技能包。已安裝技能能否由 App 自動呼叫仍未驗證。手動匯入和儲存透過單元測試及命令列檢查，App 內未測試。

歷史驗收中，v2.0.2 有 52 次離線工具入口呼叫，以及 ChatGPT Work 匿名驗收的 58 次完整記錄工具入口呼叫。儲存庫在 CI 中執行本機單元測試。v2.1.0 的知識庫試點版曾在同三個 App 上用 19 個匿名情境與舊版比較。

現有已安裝宿主中，限定回覆樣本、匿名畫像讀取與記憶糾正、自訂規則、基礎理論和延展開關已有實際驗證。自動選用技能有有限樣本依據，不能據此保證所有訊息都會自動觸發，或證明每次均載入指定版本。

**仍未驗證：** 獨立乾淨宿主首次ZIP安裝、自動載入正文的完整版本綁定、實際模型Token與首次有效回覆及完整生成延遲、長期跨設備持續性，以及各作業系統上的真實宿主安裝與互動。本地 Python 工具已通過 Linux、macOS、Windows 的 CI 測試，這些跨系統修復已隨 v2.1.0 發佈。CI徽標展示目標倉庫的真實執行狀態；設定檔案存在不等於雲端CI已通過。

普通文本回覆需要支援Agent Skills的模型宿主；截圖需要視覺能力。私有資料工具需要Python 3.10+及授權檔案訪問。工具負責資料管理，回覆由宿主模型生成；本地準備速度不等於模型生成速度。

## ⚡ 直接使用

安裝後發聊天文字或截圖，說“幫我回一句”即可。無需先建檔或設定風格。

匿名例子不必先說明關係階段。Skill首次執行需要載入完整SKILL.md正文；後續可復用已載入內容。若宿主沒有選用技能，可明確說“使用溝通輔助，幫我回一句”。只能看到簡介不能證明完整規則已生效；維護驗收應單獨核對載入記錄，不讓普通使用者為每條回覆提供路徑。

- “不像我，少一點客套”：直接換一條，本輪生效。
- “對這個人以後不加表情”：只修改該人物的私人設定。
- “查看當前設定”或“你記住了什麼”：查看生效範圍、來源與待核實結論。
- “參考已批准經驗”：開啟應用；“暫停學習”：停止歸納候選，兩者分別控制。
- “記住這條重要信息”“備份我的資料”：具備授權儲存時才執行並核驗；缺少能力會如實說明。

## 📦 安裝與資料包區別

從[正式版發佈頁](https://github.com/kwhi6693-web/social-reply/releases/latest)下載安裝 ZIP 和匹配的 SHA-256 校驗檔案，核對後使用宿主支援的安裝流程。不要把 GitHub 自動生成的原始碼 ZIP 當作已核驗安裝包。

面向支援 Agent Skills 開放標準的 agent 設計（標準與支援清單見 [agentskills.io](https://agentskills.io)；清單中的 agent 並非都已逐一實測，已測範圍見上方「驗收與相容性」）。普通回覆只需宿主載入技能；本地資料工具還要求宿主允許執行 Python 3.10+ 並存取你授權的目錄。安裝方式：用 agent 的「安裝 / 上傳技能」功能匯入 ZIP，或把發行包中的 social-reply 資料夾放進它的技能目錄，然後重新載入。宿主AI負責理解與生成；普通文本回覆不要求Python，截圖需要視覺能力。本地持久化工具需要Python 3.10+，僅使用標準庫，以及授權檔案權限。

公開安裝包用於安裝；私人遷移包、完整專案資料歸檔和資料庫備份均含私人資料，只用於個人保管與恢復，不作為公開安裝包上傳。安裝不需要原始影片或私人遷移包。已有私人儲存的使用者請注意：資料庫裡已啟用的基礎理論不會自動換成新版 39 條，新版只用於新初始化的儲存；知識庫目錄、分卷和說話方式檔案隨技能包直接生效。舊庫升級的確認流程留待後續版本。已安裝宿主可直接使用；技能名稱為social-reply。

    使用 social-reply 技能回覆這段聊天，只給一條最合適的回覆。
    使用 social-reply 技能。本輪自訂：簡潔自然，不加表情，最多三十字。
    使用 social-reply 技能分析這次邀約中的事實和未知。

Codex / ChatGPT 也可以寫 $social-reply；其他 agent 直接說技能名，或用自然語言描述需求。

私人身份、語氣、關係目標和禁區不隨公開包分發；由使用者自行設定或通過私有遷移繼承。

## 🧰 本地入口

以下為宿主和維護者入口，普通使用者用自然語言即可。命令皆透過 stdin 接收 JSON。profile-card 成功時輸出純文字，其餘結果以 JSON 輸出。工具不執行輸入中的程式碼。PRIVATE_DIR為使用者授權的私有目錄，必須在技能目錄外。

    python3 -B scripts/social_reply.py --data PRIVATE_DIR init
    python3 -B scripts/social_reply.py --data PRIVATE_DIR person-add
    python3 -B scripts/social_reply.py --data PRIVATE_DIR context

腳本路徑以技能目錄為基準，用完整路徑執行即可，不必切換目前目錄；沒有 python3 時改用 python，Windows 可用 py。

首次授權儲存後，可用storage-bind綁定已存在的私有目錄，此後context等命令無需反覆提供--data。預設定位檔案在當前使用者狀態目錄（Windows 為 %LOCALAPPDATA%），可用--binding指定另一個私有定位檔案；對需要開啟資料庫的命令，顯式--data優先，storage-bind和storage-status直接讀取定位檔案。綁定不包含資料庫本身，也不保證換設備或清理工作區後仍能訪問。

person-add輸入：

    {"identifier":"PERSON_A","aliases":["示例對象"]}

context輸入：

    {"identifier":"PERSON_A","topic":"daily","mode":"reply","custom":{"max_chars":30}}

context返回資料，由宿主模型繼續生成成稿。不要把完整JSON展示給只要求一句回覆的使用者。

風格學習預設開啟，只累積已核對的一對一私聊裡使用者傳送的訊息。至少兩個獨立事件且累計五則完全自寫的訊息後，全域風格才參與生成。對單人的微調只存該人物設定。學習開關與首次提示可分別關閉。重新開啟後不會補採關閉期間儲存的訊息。見[說話風格](references/voice.md)。

同一主題加通用規則超過16條時，2.0.1會明確轉STANDARD並提示先整合該主題，避免靜默漏掉已批准理論。這個限制不由無關主題或人物數量觸發；既有規則和私人資料不會因此刪除。

| 命令 | JSON欄位 |
| --- | --- |
| person-add / person-resolve / profile-get | identifier、可選aliases（未知時空列表）；或alias；或identifier |
| aliases-set | identifier、aliases、expected；保持原人物ID |
| source-add | identifier（全域為null）、kind、content；可選event_group、sent |
| claim-upsert | identifier、content、source_refs、evidence_type、confidence、reason、expected。可選 claim_id、status。支援自由文字反應，帶卡號的反應使用 feedback-record。 |
| profile-update | identifier、expected、source、ops（最多 5 條帶標籤的變動）。一對一私聊來源傳 kind（值為 chat）、bubbles（舊版 content 不採樣）、event_group。見[畫像記憶](references/profile-memory.md)。 |
| suggestion-record | identifier、chat_source_id、replies、cards、topic、round、event_group。每輪最多儲存 10 版，綁定產生它們的聊天，記為未傳送來源。 |
| feedback-record | identifier、chat_source_id、suggestion_source_id。回傳 adoption、judged_by、learnable 和 user_parts。可選 groups（依連發組傳判斷）、result、sent_reply（文字、貼圖或有序陣列）、cards、suggestion_version。明確指定原樣須有 sent_reply，回流依指定結果記錄，學習依原文判斷，寫入知識卡反應須提供 category 和 reaction。見[畫像記憶](references/profile-memory.md)。 |
| style-update | 傳 chat_source_id、按順序排列的 messages（文字、貼圖或 {id, text}），可選 groups（依連發組傳判斷）、ops、tuning。逐則和整組對照 30 天內最近 30 個有建議的輪次，換說法或加話只學改動片段，排除關閉期重疊訊息。 |
| style-notice-ack | 首次提示確認送達後傳空物件。可重複確認。 |
| style-reset | 空物件。清除 SELF 風格樣本、結論及所有人物微調。 |
| profile-card | identifier。輸出 PROFILE 與 VOICE 兩節純文字，放在同一個複製區塊。 |
| card-check | identifier、content。唯讀核對貼回的 PROFILE v2.2 或 v2.3 卡與目標代號或已登記的別名，丟棄對象不符的 VOICE 微調。 |
| source-get / memory-list | source_id、identifier；或identifier、limit、offset |
| source-delete / person-delete | source_id，可選retain_anonymized替換摘要；或identifier、expected |
| config-get / config-set / config-reset | scope；scope、data、expected；scope、expected |
| core-get / core-propose | 可選version；rules、reason、可選replace_ids |
| core-adopt / core-rollback | proposal、expected_version、confirmed；或version、expected_version |
| extension-propose | scope、content、kind、source_refs、conditions；可選counterevidence |
| extension-transition | identifier、state、expected_version、confirmed；可選content（僅revised） |
| extension-rollback / extension-delete / extension-list | identifier、version、expected_version、confirmed；或scope |
| export / restore | destination；或source、destination（新目錄） |
| import | 傳 identifier 與 content 或使用者選擇的本機 path。先用 apply=false 預覽，確認後傳 apply=true 與 preview。可選 format、session、display_name、self_speaker、speaker_roles、group_chat、nickname_confirmed、utc_offset、fields、attachments、include_messages、claims、style_ops。見[聊天匯入](references/input-reading.md#导入聊天记录)。 |
| migrate | records；預設dry-run，apply=true才寫入 |
| health | 空對象，檢查資料庫與外鍵 |
| check-reply | reply、config；只檢查單條、長度和避用詞 |
| extract | archive、destination，可選預算；無需--data |
| storage-status | 空對象；只檢查綁定及檔案存在，不等於資料庫完整性或雲端持久性驗證 |
| storage-bind | directory、expected、confirmed=true；expected來自storage-status的revision；不創建資料庫 |
| storage-backup | destination（全新私有目錄）；儲存snapshot.sqlite3及recovery.json |
| storage-recover | manifest、destination（全新私有目錄）、confirmed=true；校驗後恢復，不自動切換綁定 |
| user-status | 可選identifier；返回有效設定、各欄位來源與版本、延展開關；指定人物時附精簡畫像和容量提醒 |

版本號expected來自最新profile-get或config-get，不可猜測。失敗按實際結果說明，不假稱已儲存、載入或刪除。

context還可傳as_of（YYYY-MM-DD），宜使用用戶端當天日期；預設UTC。臨時表述的temporal提醒在快取命中後仍更新，不修改畫像或自動撤銷邊界。相對日期的valid_through只是由記錄更新時間得出的復核參考，不能當作原訊息日期；“最近”不設武斷的過期天數。

“明天、下周、週末、本月、今年”等常見臨時表述也保守提示核實，不推算缺少依據的期限。關鍵詞識別不等於完整時間語義理解，宿主仍須按原文與本輪事實判斷。附加時效提示後仍檢查64KiB預算，超量走STANDARD整合，原結論與證據全部保留。

## 🌱 設定與延展

設定欄位：language、tone、max_chars、nickname、avoid、relationship_goal、output_mode、extension_enabled、extension_generate、extension_auto_lowrisk。scope為global、SELF或人物ID。本輪custom只作用本輪；不改變歷史事實。config-reset重置該範圍，export包含有效設定。

延展預設關閉。extension_enabled控制應用，extension_generate控制候選生成；關閉並保留分支不改變Core。extension-delete清除指定範圍的全部分支及歷史。分支預設必須審核並由使用者確認啟用；Core匯入是獨立審核流程。

## 🗂️ 遷移與恢復

1. 保留原文件與影片。校驗分卷、CRC、清單及重複項，安全解壓到新的私有目錄。
2. 準備私有遷移JSON：records中每項含person_id（或null）、aliases、content，可選claims字串陣列及event_group。
3. migrate先dry-run，確認映射後apply。來源按雜湊去重，舊總結的自動遷移結論標unknown/pending，不假裝重讀原截圖。遷移每項交易提交，中斷可按同一映射重試。
4. 將使用者確認的語氣、邊界和最新目標寫入對應私有設定，保留原文件，不複製到公開規則。
5. export生成一致的未加密快照；restore到新目錄並檢查health，現有目錄不覆蓋。原始上傳和平台備份不由本地刪除操作清除。

日常備份優先storage-backup，將清單與快照一起保管。storage-recover校驗大小、SHA-256、schema、資料庫和外鍵後恢復到新目錄；恢復成功後再以最新綁定版本顯式storage-bind切換。原目錄、舊快照與現有綁定均保留。清單校驗用於檢測損壞和錯配，不提供加密或來源簽名。僅本地儲存不等於外部備份；宿主持久儲存需獨立成功回執和後續恢復驗證。

## 🔧 維護

    python3 -B scripts/validate_skill.py
    python3 -B -m unittest discover -s tests -v
    python3 -B scripts/benchmark.py

Benchmark測量本地上下文準備：SQL讀取、邏輯資料檔案、位元組數和可用的token計數。宿主首token、計費token與完整模型生成延遲若不可觀察，標未驗證，不用本地毫秒數替代。

設計見 [架構](references/architecture.md)、[畫像記憶](references/profile-memory.md)、[理論主幹](references/theory-core.md) 和 [延展](references/extensions.md)。

公開包僅含通用規則、工具和匿名測試。真實資料、私有資料庫、匯出、憑據、機器路徑、私人定位和原工作區 Git 歷史均不進入發行包。自動掃描仍需人工審閱。宿主模型可能處理輸入，不承諾零外傳、預設加密或平台備份永久擦除。

三份 README 已本地化；鏈接的實現參考資料和技能入口尚未完整翻譯。

程式碼和自寫文件採用MIT；第三方影片和使用者資料的權利不由本許可授予。

## 維護者

在儲存庫中完成驗證與測試，再從已核驗的提交產生安裝包。封裝自動排除維護工具和測試目錄。

```sh
git archive --format=zip --prefix=social-reply/ -o ../social-reply.zip HEAD
```
