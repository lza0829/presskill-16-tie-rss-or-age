// 压杀·同分打破 真实浏览器走查（Playwright + 本地 Vite 5173 -> 演示后端 12901）
// 运行：node /workspace/scripts/ui_walkthrough.mjs
import { chromium } from "/tmp/pw-ui/node_modules/playwright/index.mjs";
import { execFileSync } from "node:child_process";
import fs from "node:fs";

const BASE = "http://127.0.0.1:5173";
const SHOT = "/workspace/evidence/shots";
const OUT = "/workspace/evidence/ui-walkthrough.json";
const DEMO_DB = "/tmp/pw-demo/presskill.db";
fs.mkdirSync(SHOT, { recursive: true });

const results = [];
const rec = (group, name, ok, detail) => {
  results.push({ group, name, ok: !!ok, detail: typeof detail === "string" ? detail : JSON.stringify(detail) });
  console.log(`[${ok ? "PASS" : "RED "}] (${group}) ${name} :: ${results[results.length - 1].detail}`);
};

// 用户态解包的 Debian 依赖库 + 自定义 fontconfig（中文字体）
const libDirs = [
  "/tmp/chromelibs/root/usr/lib/x86_64-linux-gnu",
  "/tmp/chromelibs/root/lib/x86_64-linux-gnu",
].join(":");
process.env.LD_LIBRARY_PATH = `${libDirs}:${process.env.LD_LIBRARY_PATH || ""}`;
process.env.FONTCONFIG_FILE = "/tmp/chromelibs/fonts.conf";

function setupPhase(phase) {
  const out = execFileSync("python3", ["-I", "/workspace/scripts/ui_demo_setup.py", phase], {
    env: { ...process.env, PRESSKILL_DB: DEMO_DB },
    encoding: "utf-8",
  });
  console.log(out.trim());
}

const pairCells = (rows, bigName, smallName) => {
  const pick = (nm) => rows.find((r) => r[2] === nm);
  return { big: pick(bigName), small: pick(smallName) };
};

// 浏览器会把中文路径百分号编码，响应匹配前先解码
const apiHit = (frag, method) => (r) => {
  let u = r.url();
  try { u = decodeURIComponent(u); } catch { /* keep raw */ }
  return u.includes(`/api/${frag}`) && (!method || r.request().method() === method);
};

const browser = await chromium.launch({
  headless: true,
  args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--font-render-hinting=none"],
});
const page = await browser.newPage({ viewport: { width: 1440, height: 1100 }, locale: "zh-CN" });
const consoleErrors = [];
const http500 = [];
page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
page.on("pageerror", (e) => consoleErrors.push(`pageerror: ${e.message}`));
page.on("response", (r) => { if (r.status() >= 500) http500.push(`${r.status()} ${r.url()}`); });

try {
  // ============ 阶段一：听 RSS ============
  setupPhase("rss");
  await page.goto(`${BASE}/candidates`, { waitUntil: "networkidle" });
  await page.waitForSelector("table tbody tr", { timeout: 15000 });
  const header = (await page.locator("table thead").innerText()).replace(/\n/g, " | ");
  rec("UI候选", "候选页存在且表头含「启动时刻」列（六格不缺列）", header.includes("启动时刻"), header);

  const readout = await page.locator("div.muted").filter({ hasText: "排序键" }).first().innerText();
  rec("UI候选", "压规旁读行显示主键 oom_score 与 RSS 听法",
    readout.includes("oom_score") && readout.includes("RSS 更大者居首"), readout.replace(/\s+/g, " "));

  let rows = await page.locator("table tbody tr").evaluateAll((trs) =>
    trs.map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())));
  const RSS_BIG = "对拍-RSS听-大RSS晚启";
  const RSS_SMALL = "对拍-RSS听-小RSS早启";
  let c = pairCells(rows, RSS_BIG, RSS_SMALL);
  rec("UI候选六格", "RSS 对两名进程六格原文入表（名/OOM/RSS/启动）",
    !!c.big && !!c.small && c.big[4] === "990" && c.small[4] === "990"
    && c.big[3] === "4200" && c.small[3] === "2600"
    && c.big[5] === "2026-12-04T08:30:00Z" && c.small[5] === "2026-12-04T07:30:00Z",
    JSON.stringify({ big: c.big, small: c.small }, null, 0));
  rec("UI候选首位", "听 RSS 时候选页首位徽标 + 首位名=RSS更大者",
    rows[0][0].includes("首位") && rows[0][2] === RSS_BIG,
    `首行位次格="${rows[0][0]}" 进程="${rows[0][2]}"`);

  // 连续两帧刷新
  const frameFirst = [];
  for (let i = 0; i < 2; i++) {
    await Promise.all([
      page.waitForResponse(apiHit("候选"), { timeout: 10000 }),
      page.getByRole("button", { name: /刷新候选/ }).click(),
    ]);
    await page.waitForTimeout(150);
    frameFirst.push(await page.locator("table tbody tr").first().locator("td").nth(2).innerText());
  }
  rec("UI候选两帧", "连续刷新两帧首位口径不翻听（均为 RSS_BIG）",
    frameFirst[0] === RSS_BIG && frameFirst[1] === RSS_BIG, JSON.stringify(frameFirst));
  await page.screenshot({ path: `${SHOT}/01-candidates-rss.png`, fullPage: true });

  // 处决页：按首位按钮
  await page.goto(`${BASE}/kill`, { waitUntil: "networkidle" });
  await page.waitForFunction(() => (document.querySelector("select")?.options.length || 0) > 0, null, { timeout: 15000 });
  const selectedBefore = await page.locator("select").inputValue();
  rec("UI处决", "处决页下拉默认选中候选首位(id=7)", selectedBefore === "7", `select value=${selectedBefore}`);
  await Promise.all([
    page.waitForResponse(apiHit("处决/首位"), { timeout: 15000 }),
    page.getByRole("button", { name: "按首位下达同分处决" }).click(),
  ]);
  await page.waitForSelector(".tag-gray, table tbody tr", { timeout: 10000 });
  const msg1 = await page.locator("div.muted").filter({ hasText: "回执" }).first().innerText().catch(() => "");
  rec("UI处决红线", "浏览器点击[按首位]后提示回执进程=RSS_BIG 且成功",
    msg1.includes("成功") && msg1.includes(RSS_BIG) && msg1.includes("首位=" + RSS_BIG), msg1.replace(/\s+/g, " "));
  await page.waitForTimeout(400);
  let krows = await page.locator("table tbody tr").evaluateAll((trs) =>
    trs.map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())));
  rec("UI处决回执", "处决回执表首行=RSS_BIG/成功",
    krows[0] && krows[0][1] === RSS_BIG && krows[0][3] === "成功", JSON.stringify(krows[0]));
  await page.screenshot({ path: `${SHOT}/02-kill-rss.png`, fullPage: true });

  // RSS 阶段的杀迹立即留证（下一阶段造数会清掉本批场景流水）
  await page.goto(`${BASE}/trail`, { waitUntil: "networkidle" });
  await page.waitForSelector("table tbody tr", { timeout: 10000 });
  const trailRss = await page.locator("table").innerText();
  rec("UI杀迹", "RSS 杀后杀迹页可见事件点名「成功|RSS_BIG」（联调链 候选→压规→处决→杀迹）",
    trailRss.includes(`成功|${RSS_BIG}`), "杀迹含 RSS 首位点名事件");
  await page.screenshot({ path: `${SHOT}/02b-trail-rss.png`, fullPage: true });

  // ============ 阶段二：听启动先后（同一对交叉构造换成启动对） ============
  setupPhase("started");
  await page.goto(`${BASE}/candidates`, { waitUntil: "networkidle" });
  await page.waitForSelector("table tbody tr", { timeout: 15000 });
  const readout2 = await page.locator("div.muted").filter({ hasText: "排序键" }).first().innerText();
  rec("UI候选", "切到启动听法后旁读显示「启动时刻更早者居首」",
    readout2.includes("started_at") || readout2.includes("启动时刻更早者居首"), readout2.replace(/\s+/g, " "));
  rows = await page.locator("table tbody tr").evaluateAll((trs) =>
    trs.map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())));
  const START_BIG = "对拍-启动听-大RSS晚启";
  const START_SMALL = "对拍-启动听-小RSS早启";
  c = pairCells(rows, START_BIG, START_SMALL);
  rec("UI候选六格", "启动对两名进程六格原文入表（RSS 大的那个启动更晚）",
    !!c.big && !!c.small && c.big[4] === "995" && c.small[4] === "995"
    && c.big[3] === "4800" && c.small[3] === "1900"
    && c.big[5] === "2026-12-04T08:45:00Z" && c.small[5] === "2026-12-04T06:45:00Z",
    JSON.stringify({ big: c.big, small: c.small }));
  rec("UI候选首位", "听启动时候选页首位=启动更早的 START_SMALL（RSS4800 不得越位）",
    rows[0][0].includes("首位") && rows[0][2] === START_SMALL,
    `首行="${rows[0][2]}" RSS列="${rows[0][3]}" 启动列="${rows[0][5]}"`);
  const frameFirst2 = [];
  for (let i = 0; i < 2; i++) {
    await Promise.all([
      page.waitForResponse(apiHit("候选"), { timeout: 10000 }),
      page.getByRole("button", { name: /刷新候选/ }).click(),
    ]);
    await page.waitForTimeout(150);
    frameFirst2.push(await page.locator("table tbody tr").first().locator("td").nth(2).innerText());
  }
  rec("UI候选两帧", "启动听法连续两帧首位均为 START_SMALL",
    frameFirst2[0] === START_SMALL && frameFirst2[1] === START_SMALL, JSON.stringify(frameFirst2));
  await page.screenshot({ path: `${SHOT}/03-candidates-started.png`, fullPage: true });

  // ---- 在压规页用真实控件把听法切到 RSS：同一对的首位应翻成 RSS 大者 ----
  await page.goto(`${BASE}/rules`, { waitUntil: "networkidle" });
  await page.waitForSelector("select", { timeout: 15000 });
  await page.selectOption("select", "rss");
  await Promise.all([
    page.waitForResponse(apiHit("压规", "POST"), { timeout: 10000 }),
    page.getByRole("button", { name: "写入触发分与打破听法" }).click(),
  ]);
  await page.waitForFunction(() => document.body.innerText.includes("听 RSS：同分 RSS 更大者居首"), null, { timeout: 8000 });
  await page.goto(`${BASE}/candidates`, { waitUntil: "networkidle" });
  await page.waitForSelector("table tbody tr", { timeout: 15000 });
  const firstUnderRss = await page.locator("table tbody tr").first().locator("td").nth(2).innerText();
  rec("UI压规切换", "压规页控件切到听 RSS 后，同一启动对首位翻为 RSS 更大的 START_BIG",
    firstUnderRss === START_BIG, `切 RSS 后首位=${firstUnderRss}`);
  await page.screenshot({ path: `${SHOT}/04-candidates-switch-rss.png`, fullPage: true });

  // ---- 切回启动听法，首位必须回到 START_SMALL（一次只听一种、口径稳定） ----
  await page.goto(`${BASE}/rules`, { waitUntil: "networkidle" });
  await page.waitForSelector("select", { timeout: 15000 });
  await page.selectOption("select", "started_at");
  await Promise.all([
    page.waitForResponse(apiHit("压规", "POST"), { timeout: 10000 }),
    page.getByRole("button", { name: "写入触发分与打破听法" }).click(),
  ]);
  await page.waitForFunction(() => document.body.innerText.includes("听启动先后：同分启动更早者居首"), null, { timeout: 8000 });
  await page.goto(`${BASE}/candidates`, { waitUntil: "networkidle" });
  await page.waitForSelector("table tbody tr", { timeout: 15000 });
  const firstBackToStart = await page.locator("table tbody tr").first().locator("td").nth(2).innerText();
  rec("UI压规切换", "压规页切回听启动先后后，首位回到 START_SMALL（不翻听）",
    firstBackToStart === START_SMALL, `切回启动后首位=${firstBackToStart}`);

  // ---- 处决页按首位（启动听法） ----
  await page.goto(`${BASE}/kill`, { waitUntil: "networkidle" });
  await page.waitForFunction(() => (document.querySelector("select")?.options.length || 0) > 0, null, { timeout: 15000 });
  await Promise.all([
    page.waitForResponse(apiHit("处决/首位"), { timeout: 15000 }),
    page.getByRole("button", { name: "按首位下达同分处决" }).click(),
  ]);
  await page.waitForTimeout(500);
  const msg2 = await page.locator("div.muted").filter({ hasText: "回执" }).first().innerText().catch(() => "");
  rec("UI处决红线", "启动听法浏览器按首位处决，回执=START_SMALL",
    msg2.includes("成功") && msg2.includes(START_SMALL) && msg2.includes("started_at"), msg2.replace(/\s+/g, " "));
  krows = await page.locator("table tbody tr").evaluateAll((trs) =>
    trs.map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())));
  rec("UI处决回执", "处决回执表首行=START_SMALL/成功",
    krows[0] && krows[0][1] === START_SMALL && krows[0][3] === "成功", JSON.stringify(krows[0]));
  await page.screenshot({ path: `${SHOT}/05-kill-started.png`, fullPage: true });

  // ---- 差分甲灰签：浏览器内同源 fetch 下达带 tag 处决，再看灰签列 ----
  const tagResp = await page.evaluate(async () => {
    const r = await fetch("/api/处决", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proc_id: 1, tag: "差分对照·灰签" }),
    });
    return { status: r.status, body: await r.json() };
  });
  rec("UI灰签", "浏览器对差分甲(编译器-甲)下达异分对照处决并带灰签",
    tagResp.status === 200 && tagResp.body?.结果 === "成功" && tagResp.body?.进程 === "编译器-甲",
    JSON.stringify(tagResp));
  await page.reload({ waitUntil: "networkidle" });
  await page.waitForSelector("table tbody tr", { timeout: 10000 });
  const grayTexts = await page.locator("span.tag-gray").allInnerTexts();
  const jiaRow = await page.locator("table tbody tr", { hasText: "编译器-甲" }).first()
    .locator("td").nth(2).innerText().catch(() => "");
  rec("UI灰签", "处决页灰签列渲染「差分对照·灰签」",
    grayTexts.some((t) => t.includes("差分对照·灰签")) && jiaRow.includes("差分对照·灰签"),
    `tag-gray=${JSON.stringify(grayTexts)} 甲行签格="${jiaRow}"`);
  await page.screenshot({ path: `${SHOT}/06-kill-gray-diff.png`, fullPage: true });

  // ---- 杀迹 / 对读页渲染 ----
  await page.goto(`${BASE}/trail`, { waitUntil: "networkidle" });
  await page.waitForSelector("table tbody tr", { timeout: 10000 });
  const trailText = await page.locator("table").innerText();
  rec("UI杀迹", "最终杀迹页可见启动听法同分杀点名「成功|START_SMALL」与差分甲事件「成功|编译器-甲」",
    trailText.includes(`成功|${START_SMALL}`) && trailText.includes("成功|编译器-甲"),
    "杀迹表含启动首位与差分甲两条点名事件（RSS 阶段杀迹见 02b 截图与本条 JSON 前序记录）");
  await page.screenshot({ path: `${SHOT}/07-trail.png`, fullPage: true });

  await page.goto(`${BASE}/verify`, { waitUntil: "networkidle" });
  await page.waitForSelector(".card", { timeout: 10000 });
  const projCount = await page.locator(".card h2").count();
  rec("UI对读", "对读页三张投影卡（压力册/进程台账/限流态）渲染", projCount >= 3, `h2卡片数=${projCount}`);
  await page.screenshot({ path: `${SHOT}/08-verify.png`, fullPage: true });

  rec("UI控制台", "浏览器无 pageerror / 无 5xx 响应 / 无 console error",
    consoleErrors.length === 0 && http500.length === 0,
    `consoleErrors=${JSON.stringify(consoleErrors.slice(0, 5))} http500=${JSON.stringify(http500)}`);
} catch (e) {
  rec("UI脚本", "走查脚本异常", false, e.stack || String(e));
  await page.screenshot({ path: `${SHOT}/99-error.png`, fullPage: true }).catch(() => {});
} finally {
  fs.writeFileSync(OUT, JSON.stringify({ at: new Date().toISOString(), base: BASE, results }, null, 2), "utf-8");
  const fails = results.filter((r) => !r.ok);
  console.log(`\nUI_WALKTHROUGH ${results.length - fails.length}/${results.length} PASS; RED=${fails.length}`);
  await browser.close();
  process.exit(fails.length ? 1 : 0);
}
