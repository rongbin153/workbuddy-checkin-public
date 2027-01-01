# Checkin Center（统一云端签到仓库）

本仓库是 `rongbin153` 的统一云端签到中心。WorkBuddy、网易云、B站、抖音火花跑在 GitHub Actions 上（电脑关机不影响）；豆包每日签到自 2027-01-01 起改为本机 Windows 计划任务（活动页只认电脑版客户端 UA，且 1 月 15 日下线）；抖音续火花自 2027-01-02 起迁到 GitHub Actions 云端运行（每天 23:15 触发，23:30~23:59 只对「我没发」的好友补发；次日 0 点整更新昨日统计面板），本机只用于扫码登录（扫码后登录态自动加密上传到 Secret，云端接管）。

## 工作流与平台

| 工作流文件 | 名称 | 平台 | 调度（UTC） | 北京时间 |
| --- | --- | --- | --- | --- |
| `.github/workflows/checkin.yml` | WorkBuddy 每日自动签到与成长中心 | WorkBuddy 积分 + 小小熊旅游 | `15 0,4,8,12,16 * * *` | 00:15 / 08:15 / 12:15 / 16:15 / 20:15 |
| `.github/workflows/checkinhub.yml` | CheckinHub 每日签到（网易云 / B站） | 网易云音乐（乐签 + 会员成长任务 + 云贝签到/任务，已关闭听歌打卡、免费听、小众听歌）、B站（大会员签到 + 经验任务，已关闭投币与粉丝牌点亮） | `0 0 * * *` | 08:00 |
| 本机计划任务 `DoubaoDailyCheckin`（`D:/programfiles/doubao-checkin/run_daily.py`） | 豆包每日签到（豆包工作 / 天天领额度） | 豆包每日签到 +200 额度（Playwright 驱动系统 Edge 无头 + 网页 Cookie 点「立即签到」，结果发布到 `status/doubao_daily.json`） | 本机 | 每天 08:00 + 登录补跑 |
| `.github/workflows/doubaowork.yml` | 豆包每日签到（备用，已由本机计划任务取代） | 豆包每日签到（云端出口/签名限制，保留但不再依赖） | `0 0 * * *` | 08:00 |
| `.github/workflows/douyin.yml` | 抖音火花自动续火（抖音私信，云端） | 抖音聊天火花：23:15 触发 → 23:30 起检测「亮 / 灰 / 已断 / 重燃中 x/y」+ 今日我与对方是否已发 → 只在「我没发」时补发一条（结果提交 `status/douyin_streak.json`；面板第 5 卡 + 火花列表面板 `docs/douyin.html`） | `15 15 * * *` | 23:15 触发（发送窗口 23:30~23:59）；`monitor.yml` 另有 `0 16 * * *`（北京 0 点）更新昨日统计 |

## Secrets 清单

| Secret | 使用方 | 说明 |
| --- | --- | --- |
| `WB_REFRESH_TOKEN` | WorkBuddy | 长效令牌（约 60 天有效） |
| `WB_DOMAIN` | WorkBuddy | `www.workbuddy.cn` |
| `BILIBILI_ACCOUNTS` | B站 | 每行一个账号：`SESSDATA=值; bili_jct=值` |
| `NETEASE_ACCOUNTS` | 网易云 | 每行一个账号：`MUSIC_U=值; __csrf=值`（可选 `\|歌单ID`） |
| `DOUBAOWORK_COOKIE` | 豆包（备用） | 浏览器 doubao.com 的 Cookie 整行（必须含 `sessionid` 或 `sessionid_ss`）；本机方案改用 `D:/programfiles/doubao-checkin/cookie.txt`，此 Secret 可留空 |
| `DOUYIN_STORAGE_B64` | 抖音火花（云端） | 抖音网页版登录态 storage_state 的 base64（由本机 `D:/programfiles/douyin-spark/登录抖音.vbs` 扫码后自动加密写入，不要明文粘贴） |
| `SERVERCHAN_SENDKEY` | 全部 | Server酱 SendKey（可选）：每日汇总 + 失效提醒到微信 |

## Variables（可选，Settings → Secrets and variables → Actions → Variables）

工作流已在 env 中固定以下精简开关，无需额外设置 Variables：
- `NETEASE_SCROBBLE=0`：关闭听歌打卡（不填歌单 ID 也会自动跳过）
- `NETEASE_INDIE_LISTEN=0`：关闭小众听歌
- `NETEASE_FREE_LISTEN_MINUTES=0`：关闭免费听
- `BILIBILI_COIN_MAX=0`：关闭投币（不消耗硬币）
- `BILIBILI_MEDAL_LIGHT=0`：关闭粉丝牌点亮

其余可选项：`BILIBILI_SHARE=0` 关闭 B站视频分享；`NETEASE_YUNBEI_EXTRA=0` 关闭网易云云贝增强任务（预约/宝箱/连签抽奖等）；`NETEASE_VIP_TASK=0` 关闭网易云会员成长值日常任务（红心 3 首会员单曲），`NETEASE_VIP_LIKE_CANCEL=0` 关闭「到账后自动取消临时红心」（默认开启）；`NETEASE_VIP_EXTRA=0` 关闭成长值补充任务（福利券/分享单曲/浏览活动页，默认开启）。

### 红心任务闭环（`红心3首会员单曲`，+3 成长值/天）

状态文件：`status/vip_task.json`（工作流运行后自动提交回仓库，面板会读取它展示成长值与核验结论）。

实测机制（2027-01-01 云端核验）：
- 进度 = **当前仍在红心的本轮歌曲数**，3/3 才算完成；服务端**异步更新**（红心后约 1～2 分钟才变）。
- 3/3 后任务 `missionStatus=100`，必须再调一次 `POST /vip/growthpoint/getall` 才会把 +3 记入成长值流水（`红心会员单曲 会员任务`）。
- **领取到账后再取消临时红心，进度与成长值不回退、不扣回**（已实测取消 2 首、观察 5 分钟以上，成长值 373 稳定）。

每天 08:00 自动流程（2027-01-01 起由 12:00 调整为 08:00，结果当天可在面板查看）：
1. **红心**：从任务歌单（会员雷达 8402996200，共 31 首）挑 3 首未在红心、且未被历史用过的歌（`used` 记录使用日期），记录到 `today.ids`。
2. **等进度**：轮询任务进度（每 15 秒，最长 180 秒）直到 3/3。
3. **领取并核验**：调 `getall` → 查成长值流水是否出现当天的「红心会员单曲 +3」→ 核验通过才标记 `claimed`。
4. **取消临时红心**：只取消本轮加的（`keep` 里的《词不达意》255858 永不取消），写入 `watch`。
5. **次日复核**：第二天查有没有「红心」负流水。
   - 出现负流水（被扣回）→ 自动停止取消策略、把歌恢复红心并在面板告警。
   - 没有负流水 → 正常继续下一天。
6. **歌单用尽兜底**：31 首用完后，按「最早用过」的顺序复用旧歌（复用是否能重新计入由次日进度验证，进度到不了 3/3 会在面板告警）。

### 成长值补充任务（2027-01-01 云端实测）

`vip_growth_extra()` 在红心任务之后执行，读取 `/vip/tasks/v1` 的任务列表，对未完成任务自动处理：

| 任务 | 分值 | 周期 | 自动化方式 | 实测 |
| --- | --- | --- | --- | --- |
| 福利券（免费领福利） | +2 | 每周 | eapi `/vipnewcenter/app/benefitcenter/benefits/category/list`（category=1291816）→ `/vipcenter/benefits/get` 领未领免费券，并上报一次浏览 | ✅ 完成并到账 |
| 分享单曲到站外 | +2 | 每周 | eapi `/music/song/share/trigger`（songId=会员雷达歌单第一首，channel=wxsession，失败退 copylink），并上报一次浏览 | ✅ 完成并到账 |
| 云贝互相导流（浏览云贝中心） | +2 | 每周 | weapi `/weapi/middle/page/view/report`：viewStart → 模拟停留 15 秒 → viewEnd（pageCode 由 jumpUrl 的 component/route 推导） | ✅ 完成并到账 |
| 查看 AI 调音大师 | +2 | 每周 | 同上浏览上报（pageCode `music_vip_sound_effect_detail` 等，会同时发 path 推导的连字符/下划线候选） | ✅ 完成并到账（次日/下轮领取时计入，有延迟） |
| 设置开机启动图 | +3 | 每周 | 同上浏览上报 | ❌ 未计入（App 端 `startup.set` 原生设置） |
| 关注网易云会员 / 装扮bot 小红书 | 各 +2 | 长期 | 同上浏览上报 | ❌ 未计入（需真实关注） |
| 每日听 3 首 VIP 歌曲 | +3 | 每日 | 已试：播放地址+拉流+等满时长 + eapi trialsong listen / refill listen / scrobble v1 / 旧 scrobble | ❌ 未计入（需客户端真实播放） |

以上任务变为 `missionStatus=100` 后，由 `vip_reward()` 的 `/vip/growthpoint/getall` 统一入账（2027-01-01 实测到账 +8：领取福利券 +2、浏览活动页面 +2、任务获取 +2、查看 AI 调音大师 +2；当天成长值 370→381，今日成长值 +23）。浏览类任务的服务端结算有延迟（约 1～2 轮运行后生效），未完成项次日会继续自动重试。

## 豆包「天天领额度」（2027-01-01 起：本机计划任务）

- 活动页：`https://www.doubao.com/pc/agent-explore`（页面提示 1 月 15 日下线），每日签到 +200 额度，周一翻倍。
- 活动页只认官方电脑客户端：UA 需带 `SamanthaDoubao` 子串（脚本用 `SamanthaDoubaoWork/2.39.12`），否则提示「仅支持在豆包电脑版参与」。
- 实测（2027-01-01）：网页 Cookie + 客户端 UA，Playwright 驱动系统 Edge 无头打开活动页 → 点「立即签到」→ `POST /alice/ug/campaign/landing/checkin` 返回 `{"checked_in":true,"reward_amount":200,"continuous_days":1,"idempotent":false}` → 到账 +200 额度（累计获得额度 2400 点）。
- 幂等判据：签到后重开页面 → 「每日签到」卡片在而「立即签到」按钮消失（页面无「已签到」字样）；脚本点击后会重载页面复核一次。
- 部署：`D:/programfiles/doubao-checkin/`（`run_daily.py` 包装 + `doubaowork_daily.py` + `cookie.txt` + `ledger.json`）；Windows 计划任务 `DoubaoDailyCheckin`：每天 08:00 + 每次登录触发（错过开机自动补跑），日志 `checkin.log`，截图 `screenshots/`。
- 结果面板：脚本从签到接口响应里取 `reward_amount` / `continuous_days`，当天记录写入 `ledger.json` 并发布到仓库 `status/doubao_daily.json`，随后触发 `monitor.yml` 刷新型面板；只保留最近 3 天（今天 / 昨天 / 前天），前第三天及更早自动清理，不长期保存。
- Cookie 过期（数周）：浏览器登录 doubao.com → F12 复制整行 Cookie（含 `sessionid`）覆盖 `cookie.txt` 即可。
- 脚本改动（同步在 `doubaowork/doubaowork_daily.py`）：`DOUBAOWORK_BROWSER_CHANNEL=msedge` 复用系统 Edge（无需下载 Chromium）；首屏轮询等待（页面 SSR 需 10 秒以上才有内容）；点击后重载复核。
- 活动 1 月 15 日下线后脚本会返回 unknown（找不到签到按钮），届时停用计划任务即可。

## 抖音火花（2027-01-02 起：云端 GitHub Actions 运行）

- 云端执行：`.github/workflows/douyin.yml` 每天 23:15（北京）触发 → 还原登录态 → 等待到 23:26 → `scripts/douyin_spark.py` 扫描私信会话并按规则补发 → `scripts/douyin_publish.py` 合并进 `status/douyin_streak.json` → 提交并触发 monitor 刷新；本机不需要开机。
- 登录（只需一次，掉线时重来）：双击 `D:/programfiles/douyin-spark/登录抖音.vbs`（无黑框，弹出 Edge）→ 用抖音 App 扫码 → 登录成功后自动把登录态加密上传到 Secret `DOUYIN_STORAGE_B64` → 自动做一次「只检测不发送」的扫描，打开本地火花列表 `report.html` 并发布到面板。
- 部署目录（仅保留登录工具）：`D:/programfiles/douyin-spark/`：`douyin_spark.py`（核心）、`login_flow.py`（登录 + 上传 Secret + 检测）、`upload_state.py`（写 Secret）、`publish_result.py`（发布首次检测结果）、`report.py`（生成火花列表 HTML）、`登录抖音.vbs`、`config.json`、`gh_token.txt`。旧本机方案（计划任务 `DouyinSparkDaily`、`run_daily.py`、`立即检测.vbs`、`dryrun.bat`、`ledger.json`、`profile/`、`runtime/` 等）已全部删除，本机不再定时运行也不再发送。
- 火花规则：双方连续互发 3 天点亮；之后每天双方各至少发 1 条，当天 24:00 前没完成 → 火花熄灭（断）；断火当天再发也救不回，断火后进入「重燃中 x/y」（x=已连续互发天数，y=所需天数，如 `重燃中 2/3`），续满可恢复火花，超过约 6~7 天标识消失。重燃进度从会话行 / 聊天窗口顶部 / 系统提示文字解析，写入结果 `relight_done/relight_need/relight_progress`。
- 状态判定：会话行火花图标亮 = `lit`（今日已续）；灰 = `dim`（今天还没完成双向互动，还活着）；熄灭/文字标记、或昨天有记录今天标识消失、或天数骤降 = `broken`（已断）；「火花即将熄灭」只是提醒文案，按 `dim` 处理。
- 决策（`decide()`）：

  | 火花 | 今日我发 | 今日对方发 | 动作 | 结果 |
  | --- | --- | --- | --- | --- |
  | lit | - | - | 不发 | done |
  | dim | 是 | 否 | 不发（不重复发） | waiting_peer |
  | dim | 否 | 是 | 补发一条 | sent |
  | dim | 否 | 否 | 补发一条（对方仍不发则 23:59 后断） | sent_risk |
  | dim | 未知 | 未知 | 看最后一条：我发的不发；对方/无消息则补发 | waiting_peer / sent |
  | broken | 任意 | 任意 | 不发（记录断火，即使我今天发过也不算续上） | broken |
  | none | - | - | 不处理 | no_spark |

- 技术实现：云端用 Playwright headless Chromium + `runtime/douyin/storage_state.json` 还原登录态；本机扫码用系统 Edge（`channel=msedge`，有头，`profile/` 持久目录）；只操作 `https://www.douyin.com/chat` 网页版私信；虚拟滚动扫描全部会话；打开「灰火」会话读 `div[data-message-server-id]` 消息行，按气泡左右半区判发送者、按时间标签判是否今日；发送以「输入框清空」确认；每天每人最多一条；发送前实时判断是否在 23:25~23:59 窗口内。
- 数据面板：主面板第 5 张卡「抖音火花」（今日已续 / 自动补发 / 火花总数；名单按状态分组折叠：已续上 / 等对方回 / 已补发 / 重燃中（橙色点，名字后标「重燃中 2/3」）/ 已断·当天断火（红点，昨天还亮/灰、今天 0 点刚断的）/ 发送失败，重燃中与已断组默认展开；每项标「名字 + 重燃进度或火花天数 + 我✓/对方✓」；0 点后展示「昨日统计 <日期>」；断火/失败只给一行摘要；卡片底部有「火花列表 ↗」入口）；完整列表是独立页 `docs/douyin.html`：顶部 7 个 KPI（含重燃中 / 已断·当天）、今日 / 昨日 / 前天切换按钮（也支持 `douyin.html?date=YYYY-MM-DD`）+ 当日火花名单按分组折叠、最近 3 天记录（点击切换查看）；离线有内嵌快照，在线自动拉取最新 `status/douyin_streak.json`。主面板顶部也有「昨日数据」按钮（每张卡片「查看昨日 ›」同入口）：展开面板一次看各平台昨天 0 点统计结果（状态、摘要、昨日指标，抖音含昨日分组完整名单）。
- 分组口径：「重燃中」= 断火后带重燃进度 x/y，或昨天已断仍在重燃/无历史可查；「已断（当天断火）」= 记录日对比前一天记录，昨天还亮或灰、今天 0 点刚断的（当天再发也救不回）；「重燃中」项按进度 x 从高到低排。
- 登录失效：面板显示「登录失效：需要重新扫码登录（双击 登录抖音.vbs）」，双击 `D:/programfiles/douyin-spark/登录抖音.vbs` 重新扫码即可（登录态自动上传，无需手动改 Secret）。
- 补发文案（固定）：`模块检测到未续火花，已自动发送本消息续火花，祝您生活愉快！`（本机 `config.json` 与脚本默认模板、云端 `scripts/douyin_spark.py` 默认模板一致）。
- 限制：GitHub Actions 的 cron 可能延迟数分钟（已提前到 23:15 触发并等到 23:30 再扫描发送，一般 23:45 前完成；若 23:59 后才开始扫描，脚本按时间窗跳过发送并记录）；0 点统计的 monitor 定时也可能晚几分钟到十几分钟。手动立即补发：Actions → 抖音火花续火 → Run workflow → 勾选 force（忽略时间窗立即发送）；只检测不发送勾选 dry_run。云端出口是数据中心 IP，若抖音触发风控/验证码会表现为「等待会话列表超时」，看 Actions 日志，先重新扫码一次，仍有问题再排查选择器。
- 云端状态与重启：每次运行都是全新 runner，通过 Secret `DOUYIN_STORAGE_B64` 还原登录态（不存在「长连接断开」问题）；登录态失效（改密码/退出登录/风控/长期未用）时脚本输出 `need_login`，面板标红「登录失效」→ 双击 `D:/programfiles/douyin-spark/登录抖音.vbs` 重新扫码即可恢复（自动更新 Secret）。工作流被手动禁用或需要重跑：在 GitHub Actions 页面启用 / Run workflow；面板数据手动刷新：Actions → 签到状态监控 → Run workflow。
- 离线自检：`python scripts/douyin_spark.py --selftest`（决策表/时间解析 36 项全过）。

## 维护

- 失效提醒：配置 `SERVERCHAN_SENDKEY` 后，WorkBuddy 令牌/Cookie 失效会推送到微信；未配置时可看 Actions 失败邮件与运行摘要。
- WorkBuddy 长效令牌约 60 天过期：在本机重新登录 WorkBuddy 后运行 `python scripts/sync_token_to_github.py --repo rongbin153/workbuddy-checkin-public`。
- 网易云 Cookie 约两周过期；B站 Cookie 数周至数月；豆包 Cookie 数周（覆盖本机 `D:/programfiles/doubao-checkin/cookie.txt`）。失效时重新复制并更新对应位置。
- 仓库连续 60 天无提交会被 GitHub 暂停 schedule：触发一次空提交或手动 Run workflow 即可恢复。

## 监控面板（数据面板）

- 在线版（GitHub Pages，手机也能看）：https://rongbin153.github.io/workbuddy-checkin-public/
- 本地版：`workbuddy-checkin-public/docs/index.html`（内嵌离线快照，打开时自动从 GitHub 拉取最新 `status/status.json`）
- 数据链路：
  - `.github/workflows/monitor.yml` 每天 08:25 先刷新一次（覆盖 08:00 签到与 08:15 WorkBuddy，让早 8 点结果尽快上屏），之后每 2 小时刷新（北京时间奇数点 20 分，09:20 起）；运行 `scripts/collect_status.py` 生成 `status/status.json` 与 `status/daily_history.json` 并自动提交回仓库；
  - 豆包本机任务在 08:00 运行后主动发布 `status/doubao_daily.json` 并触发一次 monitor 刷新；
  - 抖音云端工作流 `douyin.yml` 在 23:15 跑完后提交 `status/douyin_streak.json` 并触发一次 monitor 刷新；monitor 采集后由 `scripts/embed_snapshots.py` 把 `status/status.json` 与 `status/douyin_streak.json` 快照内嵌进 `docs/index.html` 与 `docs/douyin.html`。
- 数据模型（v2，按「天」看结果）：
  - 每个平台一张卡：**今日状态**（今日成功 / 部分失败 / 今日失败 / 待运行）、**昨日对比**（昨日成功 / 昨日失败 / 较昨日恢复 / 较昨日变差 / 首次记录，右侧「查看昨日 ›」直达昨日详情）、**今日获得 + 当前余额**（每卡 3 个关键指标）、任务检查项、失败明细（红色块单独列出）、**近 3 天结果条**（更早的数据已自动清理）；
  - 顶部 4 个汇总块：今日成功数、今日异常数、今日待运行数、昨日成功数；所有失败 / 部分失败 / 凭据 7 天内到期会汇总到顶部提示条并附处理办法；
  - **昨日数据入口**：顶部「昨日数据 · MM-DD」按钮或每张卡片的「查看昨日 ›」→ 展开面板显示各平台昨天详细结果（`status.json` 各平台 `yesterday.detail`：状态 / 摘要 / 昨日指标 / 失败明细；抖音含昨日分组完整名单）；昨日无记录会提示「历史数据只保留最近 3 天」。
  - **数据保留 3 天**：历史只保留最近 3 天（今天 / 昨天 / 前天），前第三天及更早自动清理，不长期保存——`status/daily_history.json`（monitor 每次采集时清理，只显示近 3 天）、`status/douyin_streak.json`（`douyin_publish.py` / 本机登录发布按日期窗口清理）、`status/doubao_daily.json`（本机豆包脚本清理 3 天）；`status/status.json` 每次重写只含当天与昨日详情；`status/douyin_state.json` 仅作检测账本（识别断火 / 改名 / 天数骤降），不属面板展示数据。
  - `status/daily_history.json` 只保存最近 3 天每日结果，次日自动与昨天对比；每天 00:00 后到 08:00 前显示「今日待运行 · 昨日…」。
- 布局：卡片网格自适应（宽屏一行 4 张、中屏 3 张、窄屏 1 张），每卡指标一行 3 个；已去掉凭据进度条、历史运行列表、长备注等无用信息。
- 豆包卡片数据来自本机发布的 `status/doubao_daily.json`（错误时可在 `D:/programfiles/doubao-checkin/checkin.log` 查原因）；抖音卡片与 `docs/douyin.html` 数据来自 `status/douyin_streak.json`（云端运行日志看 GitHub Actions `douyin.yml`；本机登录日志 `D:/programfiles/douyin-spark/checkin.log`）。

## 来源与许可

- WorkBuddy 脚本：`chengguihub/workbuddy-checkin-public`（MIT）
- 网易云 / B站：`hzw190/checkinhub`（MIT），仓库内副本见 `docs/checkinhub-README.md`
- 豆包：`L0NE-6/DoubaoWork-Daily`（MIT），仓库内副本见 `doubaowork/README.md`
