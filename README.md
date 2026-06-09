# BiliScraper — B 站首页推荐视频抓取器

[![Python 3.9+](https://img.shields.io/badge/Python-3.9+-blue.svg)](https://www.python.org/)
[![Playwright](https://img.shields.io/badge/Playwright-1.x-green.svg)](https://playwright.dev/)
[![CDP](https://img.shields.io/badge/CDP-Chrome%20DevTools%20Protocol-orange.svg)](https://chromedevtools.github.io/devtools-protocol/)

利用 **Chrome DevTools Protocol (CDP)** 自动获取 [B 站](https://www.bilibili.com/)首页推荐视频的标题、UP 主、播放量、弹幕数等完整信息。

---

## 🎯 功能特性

| 字段 | 说明 |
|------|------|
| `title` | 视频标题 |
| `author` | UP 主名称 |
| `bv_id` | B 站 BV 号 |
| `url` | 视频直链 |
| `cover` | 封面图片 URL |
| `duration` | 视频时长 |
| `play_count` | 播放量（如 `571.4万`） |
| `danmu_count` | 弹幕数 |
| `like_count` | 点赞数 |
| `rcmd_reason` | 推荐理由 |
| `description` | 视频简介 |

- ✅ **反检测** — CDP 注入脚本隐藏自动化特征
- ✅ **双格式导出** — JSON + CSV
- ✅ **无头/有头模式** — 灵活切换
- ✅ **调试模式** — 截图 + HTML Dump
- ✅ **降级提取** — 页面结构变化时自动切换备用方案

---

## 📦 安装

```bash
# 1. 安装 Python 依赖
pip install playwright

# 2. 下载 Chromium 浏览器
playwright install chromium
```

> **要求：** Python 3.9+，Playwright ≥ 1.x

---

## 🚀 快速开始

```bash
# 基础用法（有头模式，抓取 20 条）
python bilibili_scraper.py

# 无头模式（推荐，服务器友好）
python bilibili_scraper.py --headless

# 指定抓取数量
python bilibili_scraper.py --headless -n 30

# 导出 JSON（默认自动生成）
python bilibili_scraper.py --headless -o result.json

# 导出 CSV
python bilibili_scraper.py --headless -n 50 --csv result.csv

# 调试模式（保存截图 + HTML）
python bilibili_scraper.py --headless --debug
```

### 完整参数

```
参数                   简写    默认值     说明
─────────────────────────────────────────────────
--headless                     (false)   无头模式
--count               -n      20        抓取数量
--scroll              -s      5         滚动次数
--output              -o      (auto)    JSON 输出路径
--csv                         (none)    CSV 输出路径
--timeout             -t      90000     页面超时(ms)
--debug                        (false)   调试模式
```

---

## 📊 输出示例

```
[01] 小时候以为的事情 [00:38]
     UP: 西维西师傅 | play: 571.4万 | danmu: 441
     https://www.bilibili.com/video/BV1izVB6TE7i

[02] 盘点硬汉直播带货名场面！ [15:04]
     UP: 文西与阿漆 | play: 1027.0万 | danmu: 2.7万 | like: 28万点赞
     https://www.bilibili.com/video/BV1usQvByEJS
```

### JSON 格式

```json
{
  "source": "bilibili.com - Homepage Recommendations",
  "fetch_time": "2026-06-09T18:38:24",
  "count": 15,
  "videos": [
    {
      "title": "小时候以为的事情",
      "author": "西维西师傅",
      "bv_id": "BV1izVB6TE7i",
      "url": "https://www.bilibili.com/video/BV1izVB6TE7i",
      "cover": "//i0.hdslb.com/bfs/archive/4790a17...jpg",
      "duration": "00:38",
      "play_count": "571.4万",
      "danmu_count": "441",
      "like_count": "",
      "rcmd_reason": "",
      "description": "西维西师傅· 06-02"
    }
  ]
}
```

---

## 🏗️ 技术架构

```
┌─────────────────────────────────────────┐
│         bilibili_scraper.py             │
│  ┌───────────────────────────────────┐  │
│  │     BilibiliScraper (class)       │  │
│  │                                   │  │
│  │  1. _setup_browser()              │  │
│  │     └─ Playwright → CDP Session   │  │
│  │                                   │  │
│  │  2. _navigate_and_wait()          │  │
│  │     └─ CDP: Runtime.evaluate      │  │
│  │        (check page readiness)     │  │
│  │                                   │  │
│  │  3. _scroll_and_await_render()    │  │
│  │     └─ CDP: Runtime.evaluate      │  │
│  │        (smooth scroll + wait)     │  │
│  │                                   │  │
│  │  4. _extract_videos()             │  │
│  │     └─ CDP: Runtime.evaluate      │  │
│  │        (execute JS in page)       │  │
│  │     ├─ Primary: precise selectors │  │
│  │     └─ Fallback: BV link scan     │  │
│  └───────────────────────────────────┘  │
└─────────────────────────────────────────┘
           │
           ▼
┌─────────────────────────────────────────┐
│         Chrome DevTools Protocol         │
│  ┌──────────────┐ ┌──────────────────┐  │
│  │ Page domain   │ │ Runtime domain   │  │
│  │              │ │                  │  │
│  │ • addScript  │ │ • evaluate       │  │
│  │   ToEvaluate │ │   (scroll,       │  │
│  │   OnNewDoc   │ │    extract data) │  │
│  └──────────────┘ └──────────────────┘  │
│  ┌────────────────────────────────────┐  │
│  │ Network domain                     │  │
│  │ • setExtraHTTPHeaders              │  │
│  └────────────────────────────────────┘  │
└─────────────────────────────────────────┘
           │
           ▼
┌─────────────────────────────────────────┐
│          Chromium Browser                │
│  ┌────────────────────────────────────┐  │
│  │       bilibili.com                 │  │
│  │  ┌──────┐ ┌──────┐ ┌──────┐      │  │
│  │  │ Card │ │ Card │ │ Card │ ...   │  │
│  │  └──────┘ └──────┘ └──────┘      │  │
│  └────────────────────────────────────┘  │
└─────────────────────────────────────────┘
```

### CDP 使用点

| CDP 命令 | 用途 | 所在方法 |
|----------|------|---------|
| `Page.addScriptToEvaluateOnNewDocument` | 注入反检测脚本，隐藏 `navigator.webdriver` | `_setup_browser` |
| `Network.setExtraHTTPHeaders` | 设置 Accept-Language、Referer 伪装 | `_setup_browser` |
| `Runtime.evaluate` | 页面滚动、渲染检查、数据提取 | 全部流程 |

---

## 🔍 工作原理

1. **启动 Chromium** — Playwright 通过 CDP 协议启动并控制浏览器
2. **反检测注入** — 在页面加载前通过 CDP 注入脚本，隐藏自动化特征
3. **分段滚动** — 模拟用户行为，逐步滚动以触发 B 站的懒加载
4. **JS 提取** — 在页面上下文中执行 JavaScript，精确匹配 B 站视频卡片的 DOM 选择器
5. **降级兜底** — 主选择器失效时，自动切换为 BV 号全量扫描
6. **去重输出** — 按 URL 去重，过滤空标题，输出 JSON / CSV

---

## 📝 注意事项

- **运行环境：** B 站首页资源较多，建议网络稳定时运行
- **页面超时：** 默认 90 秒，网络慢时可用 `--timeout 120000` 调大
- **选择器更新：** B 站 DOM 结构可能随版本迭代变化。若抓取为空，请使用 `--debug` 保存 HTML 排查，或提 Issue
- **合规使用：** 本工具仅用于学习和技术交流，请遵守 B 站用户协议，勿用于商业爬取

---

## 📄 许可

MIT License

---

## 👤 作者

Created for the AI Efficiency Team interview challenge.

> "Vibe Coding — 用 AI 放大你的价值"
