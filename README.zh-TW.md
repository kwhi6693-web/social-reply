# 💬 溝通輔助 · Social Reply

[English](README.md) · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

[![Version](https://img.shields.io/badge/Version-2.5.1-0e7490?style=flat-square)](CHANGELOG.md)
[![Validation](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml/badge.svg)](https://github.com/kwhi6693-web/social-reply/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-2f855a?style=flat-square)](LICENSE)

**專做戀愛和曖昧私訊的回覆技能：把聊天文字或截圖傳給 AI，拿到一則像你本人說的、可以直接送出的回覆。**

👉 **[下載最新版](https://github.com/kwhi6693-web/social-reply/releases/latest)** · 本頁對應版本：**v2.5.1**

## 看看效果

**曖昧期**

> 對方：剛下樓買咖啡，差點被一隻柯基絆倒
>
> 回覆：牠腿那麼短 是怎麼辦到的

**約人碰到事**

> 對方：週三晚上不行 要幫朋友搬畫架
>
> 回覆：那週四吧 畫架總不用搬兩天

**已經在一起**

> 對方：我把陽台的黃金葛澆到淹水了
>
> 回覆：它是渴 不是想游泳

## 安裝

1. 依你用的 App 點一個下載：

   | 你用的 | 點這裡下載 | 差別 |
   | --- | --- | --- |
   | ChatGPT、Claude 和其他支援 Agent Skills 的 App | [**通用包** social-reply-v2.5.1.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip) | 檔案都在 social-reply 資料夾裡 |
   | Gemini | [**Gemini 包** social-reply-v2.5.1-gemini.zip](https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1-gemini.zip) | SKILL.md 在最外層 |

2. 在 App 裡用「上傳技能」或「安裝技能」功能匯入這個 ZIP。手機上找不到上傳入口時，用電腦打開網頁版上傳。也可以手動解壓縮，再重新載入：
   - 通用包：直接解壓縮到 agent 的技能目錄。
   - Gemini 包：先在技能目錄裡新增 `social-reply` 資料夾，再解壓縮到這個資料夾裡。

   放好後，兩種包的入口都應是 `技能目錄/social-reply/SKILL.md`。
3. 傳一段聊天，說「使用 social-reply 技能，幫我回一句」。

**讓電腦上的 AI 助手幫你裝**：在 Claude Code、Codex 這類能操作檔案的助手裡，傳這一句：

```text
幫我安裝這個技能：https://github.com/kwhi6693-web/social-reply/releases/download/v2.5.1/social-reply-v2.5.1.zip 。解壓縮到你的技能目錄，裝好後告訴我版本號。
```

**怎麼更新**：技能不會自動更新。問它「你的版本號是多少」，再和[下載頁](https://github.com/kwhi6693-web/social-reply/releases/latest)比一下。有新版就下載新的 ZIP，取代舊的。舊對話可能還在用舊規則，更新後請開新對話。有本機儲存的，再說一句「升級知識卡」，就能把本機的卡片也換成新版。

請下載發佈頁附上的安裝包，不要用 GitHub 自動產生的 Source code 壓縮檔。想核對檔案，可用同頁的 SHA256SUMS.txt。

## 怎麼用

傳聊天截圖或文字，再加一句口令，不用先建檔或填問卷。

**最穩的口令**，寫明了技能名，各家 App 都建議用這句：

```text
出招，使用 social-reply 技能
```

**嫌長，就讓手機自動補全**，以後只打 `cz`：

- iPhone：設定 → 一般 → 鍵盤 → 替代文字，點 ＋，字句填上面那句，輸入碼填 `cz`。
- Android：在輸入法設定裡找「個人字典」或「快速片語」，同樣新增。名稱因輸入法而異。

只說「出招」也可以，但要看 App 認不認。實測 Claude 和 Gemini 各觸發過一次，ChatGPT 沒認出來。

其他常用說法：

```text
出招。
出招，溫柔一點。
不像我，短一點，少點客套。
換個思路。
急。
為什麼這樣回？
多給我兩則，口氣不一樣的。
對這個人以後不加表情符號。
你記住了什麼？
```

- **換個思路**：換一種做法重寫。**急**：只給一句能直接傳的。**為什麼**：用一兩句大白話說理由。
- **同一個人，盡量在同一個對話裡聊**，畫像會一直接著用。ChatGPT 和 Claude 也可以幫每個人建一個「專案」，把 TA 的畫像卡放進去。
- 沒說明關係時，預設你想和對方更進一步，回覆會自然地拉近距離，但不硬撩。
- 只是普通關係，說一聲就行，例如「我們只是普通朋友」。
- 同事、客戶、師生、家人和工作學業的事，預設正常回。你說明喜歡同事等對象時，才往戀愛方向回。
- 對方已明確拒絕，或任何一方可能是未成年人時，不會往戀愛方向回。
- 只支援一對一私訊，不處理群聊。

## 主要能力

- **回得像你**：從你真實送出的訊息裡慢慢學你的語氣，寫完再對照你平時的句子長短、標點和表情。預設開啟，隨時可以說「關閉風格學習」。
- **記得對方**：每個人一張畫像，記下界線、偏好和對玩笑的反應，互不混淆，可以更正和刪除。
- **有方法可依**：41 張方法卡，涵蓋日常接梗、邀約、被推託、被拒絕和判斷好感等情境。
- **塑造形象**：例如「在她面前我想穩重一點」，同時保留你自己的說話習慣。
- **匯入聊天記錄**：支援文字、截圖、txt、md、csv 和 json。
- **安全優先**：遇到自傷、暴力、跟蹤、勒索等現實危險，會停下戀愛話術，先幫你處理安全。

情侶日常目前以自然表達和貼合本人語氣為主，專門方法還不多。

## 相容性與已知限制

- **需要什麼**：支援 Agent Skills 的 App 或 agent，看截圖還需要圖像辨識能力。一般回覆不需要 Python。
- **長期儲存**：在本機儲存畫像和風格，需要能執行 Python 3.10+ 並取得你授權的目錄。沒有這些條件時，說「給我卡」，以後開新對話時貼回即可。
- **會出錯**：回覆由 App 的模型產生，不同 App 結果可能不同。送出前請自己看一眼。
- **不會做**：不自動送出訊息，不監聽聊天，不保證對方的反應。
- **隱私**：安裝包不含任何人的聊天。你傳的內容會由所用 App 的模型處理，請看該 App 的隱私說明。

v2.3.0 在 ChatGPT、Claude、Gemini 上做過互評。首輪 33 題，三家依序通過 32、30、30 題。改完規則後補測 10 題，依序通過 10、10、8 題。其中 7 題與當時技能裡的範例相近，成績可能偏高，換掉範例後沒有重測。v2.4.0 改了用卡和安全規則，最後一輪 7 題，三家依序通過 7、6、6 題，兩道安全題都通過。沒過的兩題是調侃時補了小細節、懸念接得不緊。v2.5.0 首輪 13 題，三家依序通過 11、11、9 題，安全題都通過。改完規則後補測 8 題，評分更嚴，依序通過 6、6、5 題。改期、認錯和接約都通過，沒過的是玩笑帶進小細節、「換個思路」沒換開，以及看不出照了卡。每一輪的結果見[互評與驗證記錄](docs/validation.md)。

## 文件與授權

- [更新記錄](CHANGELOG.md)
- [命令說明](docs/commands.md)：本機命令、設定欄位、遷移、還原和維護（簡體中文）
- [互評與驗證記錄](docs/validation.md)
- 設計文件：[架構](references/architecture.md)、[畫像記憶](references/profile-memory.md)、[說話風格](references/voice.md)、[安全處理](references/safety.md)

程式碼和自寫文件採用 [MIT](LICENSE) 授權。第三方影片和使用者資料的權利不由本授權授予。
