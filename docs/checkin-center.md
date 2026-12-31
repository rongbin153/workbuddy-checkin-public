# Checkin Center（统一云端签到仓库）

本仓库是 `rongbin153` 的统一云端签到中心，所有平台都跑在 GitHub Actions 上，电脑关机不影响。

## 工作流与平台

| 工作流文件 | 名称 | 平台 | 调度（UTC） | 北京时间 |
| --- | --- | --- | --- | --- |
| `.github/workflows/checkin.yml` | WorkBuddy 每日自动签到与成长中心 | WorkBuddy 积分 + 小小熊旅游 | `15 0,4,8,12,16 * * *` | 00:15 / 08:15 / 12:15 / 16:15 / 20:15 |
| `.github/workflows/checkinhub.yml` | CheckinHub 每日签到（网易云 / B站） | 网易云音乐（乐签 + 会员成长任务 + 云贝签到/任务，已关闭听歌打卡、免费听、小众听歌）、B站（大会员签到 + 经验任务，已关闭投币与粉丝牌点亮） | `0 4 * * *` | 12:00 |
| `.github/workflows/doubaowork.yml` | 豆包每日签到（豆包工作 / 天天领额度） | 豆包每日签到（只需网页 Cookie，自动发现活动） | `10 16 * * *` | 00:10 |

## Secrets 清单

| Secret | 使用方 | 说明 |
| --- | --- | --- |
| `WB_REFRESH_TOKEN` | WorkBuddy | 长效令牌（约 60 天有效） |
| `WB_DOMAIN` | WorkBuddy | `www.workbuddy.cn` |
| `BILIBILI_ACCOUNTS` | B站 | 每行一个账号：`SESSDATA=值; bili_jct=值` |
| `NETEASE_ACCOUNTS` | 网易云 | 每行一个账号：`MUSIC_U=值; __csrf=值`（可选 `\|歌单ID`） |
| `DOUBAOWORK_COOKIE` | 豆包 | 浏览器 doubao.com 的 Cookie 整行（必须含 `sessionid` 或 `sessionid_ss`） |
| `SERVERCHAN_SENDKEY` | 全部 | Server酱 SendKey（可选）：每日汇总 + 失效提醒到微信 |

## Variables（可选，Settings → Secrets and variables → Actions → Variables）

工作流已在 env 中固定以下精简开关，无需额外设置 Variables：
- `NETEASE_SCROBBLE=0`：关闭听歌打卡（不填歌单 ID 也会自动跳过）
- `NETEASE_INDIE_LISTEN=0`：关闭小众听歌
- `NETEASE_FREE_LISTEN_MINUTES=0`：关闭免费听
- `BILIBILI_COIN_MAX=0`：关闭投币（不消耗硬币）
- `BILIBILI_MEDAL_LIGHT=0`：关闭粉丝牌点亮

其余可选项：`BILIBILI_SHARE=0` 关闭 B站视频分享；`NETEASE_YUNBEI_EXTRA=0` 关闭网易云云贝增强任务（预约/宝箱/连签抽奖等）；`NETEASE_VIP_TASK=0` 关闭网易云会员成长值日常任务（自动红心 3 首会员单曲），`NETEASE_VIP_LIKE_KEEP=0` 让红心在领奖后自动取消（默认保留红心，避免进度回滚）。

## 维护

- 失效提醒：配置 `SERVERCHAN_SENDKEY` 后，WorkBuddy 令牌/Cookie 失效会推送到微信；未配置时可看 Actions 失败邮件与运行摘要。
- WorkBuddy 长效令牌约 60 天过期：在本机重新登录 WorkBuddy 后运行 `python scripts/sync_token_to_github.py --repo rongbin153/workbuddy-checkin-public`。
- 网易云 Cookie 约两周过期；B站 Cookie 数周至数月；豆包 Cookie 数周。失效时按 README 重新复制并更新对应 Secret。
- 仓库连续 60 天无提交会被 GitHub 暂停 schedule：触发一次空提交或手动 Run workflow 即可恢复。

## 监控面板（数据面板）

- 在线版（GitHub Pages，手机也能看）：https://rongbin153.github.io/workbuddy-checkin-public/
- 本地版：`dashboard/index.html`（双击用浏览器打开；内嵌离线快照，打开时自动从 GitHub 拉取最新 `status/status.json`）
- 数据链路：`.github/workflows/monitor.yml` 每 2 小时（北京时间偶数整点）运行 `scripts/collect_status.py`，解析各平台最近一次成功运行的日志并生成 `status/status.json` 后自动提交回仓库；面板读取该文件渲染。
- 面板内容：每个平台最近运行 / 下次预计 / 指标（WorkBuddy 积分余额、网易云云贝、B站经验等）/ 检查项 / 待人工活动 / 凭据有效期进度条 / 最近 8 次运行历史；最近一次失败、超过 24 小时无成功记录、凭据剩余不足 7 天时在顶部用红色或黄色提示并附「解决办法」。
- 豆包当前在面板中标记为「已搁置」（活动页要求官方电脑客户端且将于 1 月 15 日下线）。

## 来源与许可

- WorkBuddy 脚本：`chengguihub/workbuddy-checkin-public`（MIT）
- 网易云 / B站：`hzw190/checkinhub`（MIT），仓库内副本见 `docs/checkinhub-README.md`
- 豆包：`L0NE-6/DoubaoWork-Daily`（MIT），仓库内副本见 `doubaowork/README.md`
