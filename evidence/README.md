# 压杀 · 同分打破（tie-break）验收证据索引

本目录是「压杀」本拍（OOM 分相同后的首位打破，两种听法一次只听一种）的全部验收证据。
结论：**API 对拍 55/55 全绿；真实浏览器走查 22/22 全绿；重启后六格复读可读。**

## 一、代码契约（单一排序口径）

- 主键恒为 `oom_score DESC`（`rules.sort_key` 旁读固定 `oom_score`，提交其他值 → 400）。
- 同分打破只有一条持久化轴 `rules.tie_break`：
  - `rss`：`(-oom_score, -rss_mb, id)` —— 同分 RSS 更大者居首；
  - `started_at`：`(-oom_score, started_at ASC, -rss_mb, id)` —— 同分启动更早者居首（RSS 再大不越位）。
- 排序后再做受护沉底（稳定排序，不参与同分比较）；候选页与处决页共用
  `backend/app/services/oom.py::rank_candidates / list_candidates / first_killable / execute_kill`。
- 处决首位由服务端 `POST /api/处决/首位` 权威选出并回显 `首位名/打破听法`，
  前端处决页「按首位下达同分处决」按钮只调它 —— 两页不可能各排各的。
- 冻结下改键/改听法 → 409；非法 `sort_key`/`tie_break` → 400，校验先于写库，无半更新。
- `kill_log.tag` 承载灰签（差分对照·灰签）；`rules.tie_break`、`kill_log.tag` 均有 SQLite 轻量迁移。

## 二、证据文件

| 文件 | 内容 |
| --- | --- |
| `同分打破对拍台账.md` | 人读台账：两听法六格表、红线对拍、差分灰签、负向控制、备节点隔离、重启复读、55 项明细 |
| `tiebreak-ledger.json` | 同一战役的机器可读全量结果（checks 55/55、modes、controls、standby、diff、restart_check） |
| `campaign-run.log` | 55 项战役完整控制台日志（结尾 `55/55 通过；RED 0`） |
| `ui-walkthrough.json` / `ui-walkthrough.log` | 真实 Chromium（Playwright）走查 22/22 断言与逐项明细 |
| `shots/01-candidates-rss.png` | 听 RSS：候选页六列（含启动时刻），首位红徽 `对拍-RSS听-大RSS晚启`（990/4200/08:30） |
| `shots/02-kill-rss.png` | RSS 处决回执：`成功 · 对拍-RSS听-大RSS晚启`，回显候选首位与听法 rss |
| `shots/02b-trail-rss.png` | RSS 杀后杀迹页点名 `成功|对拍-RSS听-大RSS晚启` |
| `shots/03-candidates-started.png` | 听启动：首位 `对拍-启动听-小RSS早启`（995/1900/06:45），RSS 4800 者居次 |
| `shots/04-candidates-switch-rss.png` | 压规页控件切到听 RSS 后，同一启动对首位翻为 RSS 大者 `对拍-启动听-大RSS晚启` |
| `shots/05-kill-started.png` | 启动听法按首位处决回执 = `对拍-启动听-小RSS早启`（听法 started_at） |
| `shots/06-kill-gray-diff.png` | 差分甲 `编译器-甲` 灰签 `差分对照·灰签` 渲染于处决页灰签列 |
| `shots/07-trail.png` | 最终杀迹：两次改压规留痕 + `成功|对拍-启动听-小RSS早启` + `成功|编译器-甲` |
| `shots/08-verify.png` | 对读页三张投影卡（压力册/进程台账/限流态） |
| `uvicorn-12900-restart.log` | canonical 后端重启日志（同一 `/workspace/data/presskill.db`） |
| `uvicorn-12901-ui.log` / `vite-5173-ui.log` | 浏览器走查专用隔离栈日志（DB=`/tmp/pw-demo/presskill.db`） |

## 三、复现方式（本机无 Docker）

```bash
# 1) 后端（canonical 库，端口 12900）
cd /workspace/backend
PRESSKILL_DB=/workspace/data/presskill.db \
  /home/node/.venv-presskill/bin/uvicorn app.main:app --host 127.0.0.1 --port 12900

# 2) API 对拍战役（stdlib，独立参考排序；幂等可重跑）
PRESSKILL_BASE=http://127.0.0.1:12900 PRESSKILL_DB=/workspace/data/presskill.db \
  /home/node/.venv-presskill/bin/python -I /workspace/scripts/verify_tiebreak.py run
# 重启后端后复读六格：
/home/node/.venv-presskill/bin/python -I /workspace/scripts/verify_tiebreak.py reread

# 3) 真实浏览器走查（自带造数 rss→started、切听法、灰签、截图）
cd /workspace/frontend
VITE_API_TARGET=http://127.0.0.1:12901 npm run dev        # 或指向 12900
cd /workspace/backend && PRESSKILL_DB=/tmp/pw-demo/presskill.db \
  /home/node/.venv-presskill/bin/uvicorn app.main:app --host 127.0.0.1 --port 12901
node /workspace/scripts/ui_walkthrough.mjs                # 22/22，截图落 shots/
```

浏览器依赖为用户态解包的 Debian 库（`/tmp/chromelibs/root`）与 `/tmp/chromelibs/fonts.conf`
（含文泉驿/Noto CJK）；`ui_walkthrough.mjs` 已自行注入 `LD_LIBRARY_PATH`/`FONTCONFIG_FILE`。
