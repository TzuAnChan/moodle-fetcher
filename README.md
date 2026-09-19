# moodle-fetcher

背景抓取 Moodle 的作業截止日期、課程公告、站內訊息，寫進 Obsidian vault 裡的 `Moodle Todo.md`，不用再一直登入 Moodle 網頁確認。

## 運作方式

```
Playwright (持久化瀏覽器 profile)
    │  沿用已存的 SSO session 呼叫 Moodle 內部 AJAX 服務／讀公告頁面
    ▼
作業（core_calendar）／公告（HTML）／站內訊息（core_message）
    │  轉成統一的 Item 格式，只寫「來自 Moodle」的欄位
    ▼
store（本機 SQLite） ⇄ Turso（選用，跨機器同步）      ←── 唯一真實來源
    │  每次同步都從 store 重新渲染
    ▼
Moodle Todo.md       ←── 本機顯示層，手動打勾＝完成
Moodle Completed.md  ←── 已完成項目，取消打勾＝還原
Moodle Source/       ←── 每則項目的完整內文，todo 裡的連結點進去就到
```

`Moodle Todo.md` 等檔案只是 store 的顯示層，每台機器各自渲染，**不需要也不應該用 git 或雲端硬碟在機器間同步這些檔案**。
跨機器同步的是 store（透過 [todo-sync](../../todo-sync)），衝突以「單一項目的單一欄位」為單位處理，
所以在 A 機器打勾完成，B 機器下次同步就會自動移除，兩台同時抓取同一則公告也不會重複。

因為學校（NTUST）已經把 Moodle 登入整個換成 SSO（OIDC），官方 Web Service token
（`login/token.php`）那條路打不通，改用「瀏覽器 session 復用」：第一次手動走完
SSO 登入一次，之後背景 headless 執行只要 session 沒過期就完全不用再登入。

## 需求

- Python 3.11+
- Windows／macOS／Linux 皆可（跟 CustomSchedule 不同，這支沒有用到 Win32 API）

## 安裝

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
.venv/Scripts/pip install -e .
.venv/Scripts/python -m playwright install chromium
```

`requirements.txt` 第一行用相對路徑安裝同層的 [todo-sync](../../todo-sync)（`git-repos/todo-sync`），
所以那個資料夾要跟這個專案放在預期的相對位置，或自行改成實際路徑。

## 設定

```bash
cp config.yaml.example config.yaml
```

`config.yaml` 在 `.gitignore` 內，每台機器各自設定，主要欄位：

| 欄位 | 說明 |
|---|---|
| `moodle_url` | Moodle 網站根網址 |
| `todo_file` | 輸出的 todo 檔案（vault 內路徑） |
| `source_dir` | 每則項目完整內文的存放資料夾（也要在 vault 內） |
| `source_vault_prefix` | wikilink 用的 vault 相對路徑前綴（Obsidian 連結是相對 vault 根目錄，不是相對 todo_file） |
| `store_path` | 本機 store（SQLite），不要放進雲端同步資料夾 |
| `sync_url` / `sync_auth_token` / `device_id` | 多機同步設定，見下方「多機同步」 |
| `browser_profile_dir` | Playwright 瀏覽器 profile（存 SSO session），不要提交進 git |
| `fetch_assignments` / `fetch_announcements` / `fetch_messages` | 開關各類別 |
| `assignment_lookahead_days` | 作業：多少天內到期才列入 |
| `announcement_lookback_days` / `message_lookback_days` | 公告/訊息：初次執行時回溯抓最近幾天的（之後靠 store 增量抓新項目，已存在的不會因為滑出視窗而被移除） |

## 使用

### 1. 第一次登入

```bash
.venv/Scripts/python -m moodle_fetcher login
```

會跳出一個瀏覽器視窗，手動完成 SSO 登入（帳密／兩階段驗證），完成後終端機會自動偵測到並把 session 存進 `browser_profile_dir`。

### 2. 同步一次

```bash
.venv/Scripts/python -m moodle_fetcher sync
```

### 3. 每隔 N 分鐘自動同步一次

```bash
.venv/Scripts/python -m moodle_fetcher sync --loop 30
```

這只是把 `sync` 包在 `while True` 迴圈裡：跑一次 → 印 log → `sleep(30分鐘)` → 再跑一次，
直到 Ctrl+C 或關掉視窗為止。**它本身不會變成背景服務**，就是一個會一直佔著的前景 process；
要嘛留一個終端機視窗給它跑，要嘛照下面的方式自己掛到開機啟動。

Session 過期時（通常是 SSO 那層的 cookie 失效，週期比 Moodle 自己的 session 長很多），
`Moodle Todo.md` 最上面會出現一行警告，提示你重新執行 `login`；其餘資料不受影響。

### 開機自動執行（選用，手動設定）

兩種常見做法，**建議用 A（Task Scheduler）**：

**A. Windows工作排程器（Task Scheduler，建議）**

工作排程器（`taskschd.msc`）右側「建立工作...」（不是「建立基本工作」，進階版才有重複間隔選項），跳出的「建立工作」視窗：

- **一般** 分頁：
  - 名稱：`MoodleFetcher`
  - 安全性選項維持預設「只有使用者登入時才執行」（session 過期本來就要你手動 `login`，沒必要在沒登入 Windows 時也跑）
- **觸發程序** 分頁 → 新增：
  - 開始：「排定」，設一個起始時間
  - 勾選「重複工作間隔」，選 30 分鐘（或你要的間隔），持續時間選「無限期」
- **動作** 分頁 → 新增，動作選「啟動程式」：
  - 程式/指令碼：`C:\Users\david\OneDrive\git-repos\thought(not repo)\moodle-fetcher\.venv\Scripts\python.exe`
  - 新增引數：`-m moodle_fetcher sync`（單次同步，重複交給排程器負責，不用 `--loop`）
  - 開始位置：`C:\Users\david\OneDrive\git-repos\thought(not repo)\moodle-fetcher`
- **設定** 分頁（選用）：那個「設定為」下拉選單（預設是 Windows Vista™/Server 2008）不用改，那只是相容性模式，跟能不能在 Windows 11 上跑無關，選最舊的反而相容性最寬。可以另外勾「如果工作執行失敗，依照下列頻率重新啟動」增加穩定性。

按確定後 Windows 會跳出密碼確認（因為選了「只有使用者登入時才執行」需要存密碼才能背景執行）。設完可以在工作排程器主畫面右鍵這個工作 →「執行」，手動觸發一次確認真的會更新 `Moodle Todo.md`。

每次觸發都是全新 process，也不用放任何指令碼檔在 Startup 資料夾裡。

**B. 開機啟動資料夾（跟 CustomSchedule 一樣的做法，不建議）**

用 `pythonw.exe`（不是 `python.exe`）+ `.vbs` 掛到
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`：

```vbs
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\david\OneDrive\git-repos\thought(not repo)\moodle-fetcher"
WshShell.Run """C:\Users\david\OneDrive\git-repos\thought(not repo)\moodle-fetcher\.venv\Scripts\pythonw.exe"" -m moodle_fetcher sync --loop 30", 0, False
```

**已知問題：** Startup 資料夾裡的 `.vbs` 常被防毒軟體當成可疑腳本直接攔下／隔離
（VBScript 是老牌後門常用手法），實測會遇到就是走這條路。優先用 A。

兩種都只是把 `sync` 排程起來，SSO session 過期時一樣要手動回來跑一次 `login`。

## 多機同步（Turso）

不設定就只在這台機器上運作。要讓多台機器共享完成狀態：

1. 到 [turso.tech](https://turso.tech) 註冊，在 dashboard 建立一個資料庫（建議這個專案單獨一個，例如 `moodle-fetcher`），
   複製資料庫網址（`libsql://…turso.io`），再產生一組有讀寫權限的 token。
2. 產生端對端加密金鑰（**只做一次**，所有機器共用同一把）：

   ```bash
   .venv/Scripts/python -m todo_sync keygen
   ```

   把輸出的字串存進密碼管理員。金鑰遺失就無法解開遠端資料（本機資料不受影響，可以換新金鑰重建遠端）。

3. 每台機器的 `config.yaml` 填入（有設 `sync_url` 但沒有金鑰時會直接拒絕運作，不會送出明文）：

   ```yaml
   sync_url: "libsql://你的資料庫.turso.io"
   sync_auth_token: "…"           # 或環境變數 TURSO_AUTH_TOKEN
   sync_encryption_key: "…"       # 或環境變數 TODO_SYNC_KEY
   ```

4. 驗證連線：

   ```bash
   .venv/Scripts/python -m moodle_fetcher status
   ```

   應該看到「同步結果：OK」，並且每台機器顯示的「加密金鑰指紋」必須一樣。之後每次 `sync` 都會自動先拉、後推。

加密（AES-256-GCM，項目 id、欄位名稱、內容全部加密後才送出）：Turso 上只有密文。伺服器仍然看得到的只有：
op 的數量與大小、寫入時間、以及 `device_id`（預設含電腦名稱，介意的話在 `config.yaml` 自己設定一個中性的名字）。
金鑰不對或資料被竄改時，同步會失敗並顯示原因，本機資料不受影響。

行為與保證：

- **離線優先**：所有寫入先落在本機並排進待同步佇列，斷線、Turso 掛掉都不會遺失資料，也不會讓 `sync` 失敗，
  下次連上線會自動補送（`Moodle Todo.md` 最下方會顯示「遠端」狀態與「待同步」筆數）。
- **可重複執行**：兩台機器都跑 fetcher 沒問題，同一筆項目只會建立一次。
- **各機專屬的東西不同步**：瀏覽器 session（要在每台機器各自 `login`）、`Moodle Todo.md` 等渲染出來的檔案。
- **沒有 session 的機器**照樣會顯示別台機器抓到、同步過來的內容（並在最上方顯示需要登入的提醒）。
- 遠端資料庫被砍掉重建時，第一台連上的機器會自動把本機資料補回去。
- token 等同這個資料庫的完整權限，請只放在 `config.yaml`（已 gitignore）或環境變數。

## Todo 格式

```markdown
## 作業

- [ ] 2026-09-25 23:59 [[Tool/Moodle Source/assignment-12345|HW3 — 資料結構]] <!--id:assignment-12345-->

## 課程公告

- [ ] (09/16) [[Tool/Moodle Source/announcement-6789|期中考範圍公告 — OOP]] <!--id:announcement-6789-->

## 站內訊息

- [ ] (09/17) [[Tool/Moodle Source/message-999-111|王小明：關於作業繳交]] <!--id:message-999-111-->
```

- `<!--id:...-->` 是內部比對用的隱藏標記，請勿手動刪改
- 這兩個檔案每次同步都會整份重新產生，請不要在裡面手寫其他內容
- 手動打勾 `- [x]` 代表完成／已讀，下次同步時會被搬到 `Moodle Completed.md`（不會再被重新抓回來，且會同步到其他機器）；
  在 `Moodle Completed.md` 把項目取消打勾則會還原回 `Moodle Todo.md`
- 作業：Moodle 不再把它列為待處理（例如已繳交）時，下次同步會自動從清單隱藏，不用手動勾；如果之後又出現會自動回來
- 公告／訊息：只要出現過就會留在 todo 裡，不會因為超出 lookback 天數而消失，只有手動打勾才會移除

## 除錯

Moodle 版本、欄位可能跟預期有出入，用這個指令把某個 ajax method 的原始回傳內容寫進 `debug_output.json`（只有 Moodle 前端本身有在用的 method 才開放）：

```bash
.venv/Scripts/python -m moodle_fetcher debug core_calendar_get_action_events_by_timesort --args "{\"timesortfrom\":0,\"limitnum\":10}"
```

## 開發

```bash
.venv/Scripts/pip install -e ".[dev]"
.venv/Scripts/python -m pytest tests/ -v
```
