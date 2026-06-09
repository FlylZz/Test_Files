#!/usr/bin/env python3
"""
B站首页推荐视频抓取脚本 (Enhanced)
===================================
利用 Playwright (底层 Chrome DevTools Protocol) 自动获取 B 站首页推荐的视频信息。

技术架构:
    Python + Playwright + CDP (Chrome DevTools Protocol)
    - CDP Page.addScriptToEvaluateOnNewDocument → 反检测注入
    - CDP Network.setExtraHTTPHeaders         → 请求头伪装
    - CDP Runtime.evaluate                    → 页面滚动 & 数据提取

使用方式:
    python bilibili_scraper.py                  # 有头模式
    python bilibili_scraper.py --headless       # 无头模式
    python bilibili_scraper.py -n 30            # 抓取 30 条
    python bilibili_scraper.py -o result.json   # 输出 JSON
    python bilibili_scraper.py --csv result.csv # 输出 CSV
    python bilibili_scraper.py --debug          # 调试模式（截图 + HTML 保存）

依赖:
    pip install playwright
    playwright install chromium
"""

import asyncio
import argparse
import json
import csv
import sys
import io
import time
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright


# ── 常量 ────────────────────────────────────────────────────────────────

BILIBILI_URL = "https://www.bilibili.com/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/148.0.0.0 Safari/537.36"
)


# ── JS 提取脚本（在页面内执行）─────────────────────────────────────────

EXTRACT_JS = r"""
(() => {
    // 找到所有非骨架屏的视频卡片
    const cards = document.querySelectorAll('.bili-video-card');
    const seen = new Set();
    const videos = [];

    for (const card of cards) {
        // 跳过骨架屏占位卡片
        if (card.querySelector('.bili-video-card__skeleton')) continue;

        // ── 链接 ──
        const linkEl = card.querySelector('a[href*="/video/"]');
        if (!linkEl) continue;

        const href = linkEl.getAttribute('href');
        if (!href || seen.has(href)) continue;
        seen.add(href);

        const url = href.startsWith('http') ? href : 'https:' + href;

        // ── 标题 ──
        const titEl = card.querySelector('.bili-video-card__info--tit');
        const title = (titEl ? titEl.textContent : '').trim();

        // ── UP 主 ──
        const authorEl = card.querySelector('.bili-video-card__info--author');
        const author = (authorEl ? authorEl.textContent : '').trim();

        // ── 封面图片 ──
        let cover = '';
        // 优先 picture > img > 懒加载 data-src
        const pictureEl = card.querySelector('.bili-video-card__cover picture');
        if (pictureEl) {
            const source = pictureEl.querySelector('source');
            const img = pictureEl.querySelector('img');
            cover = (source && source.getAttribute('srcset')) || (img && (img.getAttribute('src') || img.getAttribute('data-src'))) || '';
        }
        if (!cover) {
            const imgEl = card.querySelector('.bili-video-card__cover img, .bili-video-card__image img, img');
            if (imgEl) {
                cover = imgEl.getAttribute('src') || imgEl.getAttribute('data-src') || '';
            }
        }
        // 去掉 URL 中的 @ 后缀（B 站图片裁剪参数）
        cover = cover.replace(/@[^"'\s]*$/, '');

        // ── 时长 ──
        const durationEl = card.querySelector('.bili-video-card__stats__duration');
        const duration = (durationEl ? durationEl.textContent : '').trim();

        // ── 播放量 (左侧 stats 第一个) ──
        const leftStats = card.querySelector('.bili-video-card__stats--left');
        let play_count = '';
        let danmu_count = '';
        if (leftStats) {
            const statItems = leftStats.querySelectorAll('.bili-video-card__stats--item');
            if (statItems.length >= 1) {
                const playText = statItems[0].querySelector('.bili-video-card__stats--text');
                play_count = playText ? playText.textContent.trim() : '';
            }
            if (statItems.length >= 2) {
                const danmuText = statItems[1].querySelector('.bili-video-card__stats--text');
                danmu_count = danmuText ? danmuText.textContent.trim() : '';
            }
        }

        // ── 点赞数（右侧图标文本）──
        let like_count = '';
        const likeEl = card.querySelector('.bili-video-card__info--icon-text');
        if (likeEl) {
            like_count = likeEl.textContent.trim();
        }

        // ── 推荐理由 ──
        let rcmd_reason = '';
        const rcmdEl = card.querySelector('.bili-video-card__info--rcmd-text');
        if (rcmdEl) {
            rcmd_reason = rcmdEl.textContent.trim();
        }

        // ── 视频 BV 号 ──
        const bvMatch = href.match(/BV[0-9A-Za-z]+/);
        const bv_id = bvMatch ? bvMatch[0] : '';

        // ── 视频描述（info bottom 区域）──
        let description = '';
        const bottomEl = card.querySelector('.bili-video-card__info--bottom');
        if (bottomEl) {
            description = bottomEl.textContent.trim();
        }

        videos.push({
            title: title,
            author: author,
            bv_id: bv_id,
            url: url,
            cover: cover,
            duration: duration,
            play_count: play_count,
            danmu_count: danmu_count,
            like_count: like_count,
            rcmd_reason: rcmd_reason,
            description: description,
        });
    }

    return JSON.stringify(videos);
})()
"""

# ── 降级方案：大类扫描 ─────────────────────────────────────────────────

FALLBACK_JS = r"""
(() => {
    const seen = new Set();
    const videos = [];

    // 所有 BV 号链接
    const links = document.querySelectorAll('a[href*="/video/BV"]');
    for (const link of links) {
        const href = link.getAttribute('href');
        if (!href || seen.has(href)) continue;
        seen.add(href);

        const url = href.startsWith('http') ? href : 'https:' + href;
        const title = (link.getAttribute('title') || link.textContent || '').trim();
        const bvMatch = href.match(/BV[0-9A-Za-z]+/);
        const bv_id = bvMatch ? bvMatch[0] : '';

        // 向上找最近的卡片容器
        const card = link.closest('[class*="card"], [class*="Card"], [class*="item"], [class*="Item"]');

        let author = '';
        let cover = '';
        let duration = '';
        let play_count = '';
        let danmu_count = '';
        let like_count = '';
        let rcmd_reason = '';
        let description = '';

        if (card) {
            // 作者
            const authorEl = card.querySelector('[class*="author"], [class*="up-name"], [class*="owner"]');
            author = authorEl ? authorEl.textContent.trim() : '';

            // 封面
            const imgEl = card.querySelector('img');
            if (imgEl) {
                cover = (imgEl.getAttribute('src') || imgEl.getAttribute('data-src') || '').replace(/@[^"'\s]*$/, '');
            }

            // 时长
            const durEl = card.querySelector('[class*="duration"]');
            duration = durEl ? durEl.textContent.trim() : '';

            // 播放量
            const playEl = card.querySelector('[class*="play"], [class*="view"]');
            play_count = playEl ? playEl.textContent.trim() : '';

            // 推荐理由
            const rcmdEl = card.querySelector('[class*="rcmd"]');
            rcmd_reason = rcmdEl ? rcmdEl.textContent.trim() : '';
        }

        videos.push({
            title, author, bv_id, url, cover, duration,
            play_count, danmu_count, like_count, rcmd_reason, description,
        });
    }

    return JSON.stringify(videos);
})()
"""


# ── 核心抓取类 ─────────────────────────────────────────────────────────

class BilibiliScraper:
    """B 站首页推荐视频抓取器"""

    def __init__(
        self,
        headless: bool = True,
        target_count: int = 20,
        scroll_passes: int = 5,
        timeout: int = 60_000,
        debug: bool = False,
    ):
        self.headless = headless
        self.target_count = target_count
        self.scroll_passes = scroll_passes
        self.timeout = timeout
        self.debug = debug
        self._browser = None
        self._context = None
        self._page = None
        self._cdp = None

    async def _setup_browser(self):
        """启动浏览器并配置 CDP"""
        self._playwright = await async_playwright().__aenter__()
        self._browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )

        self._context = await self._browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent=USER_AGENT,
            locale="zh-CN",
        )

        self._page = await self._context.new_page()

        # ── CDP Session: 直接使用 Chrome DevTools Protocol ──
        self._cdp = await self._context.new_cdp_session(self._page)

        # CDP: 注入反检测脚本（每个新文档加载前执行）
        await self._cdp.send("Page.addScriptToEvaluateOnNewDocument", {
            "source": """
                Object.defineProperty(navigator, 'webdriver', { get: () => false });
                Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
                Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh', 'en'] });
                window.chrome = { runtime: {}, loadTimes: () => {}, csi: () => {} };
            """
        })

        # CDP: 设置额外请求头
        await self._cdp.send("Network.setExtraHTTPHeaders", {
            "headers": {
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Referer": "https://www.bilibili.com/",
            }
        })

        print(f"  [CDP] Browser launched | headless={self.headless} | "
              f"chromium={self._browser.version}")

    async def _navigate_and_wait(self):
        """访问 B 站首页并等待渲染"""
        print(f"  [Navigate] Loading {BILIBILI_URL} ...")
        try:
            await self._page.goto(
                BILIBILI_URL,
                wait_until="domcontentloaded",
                timeout=self.timeout,
            )
        except Exception as e:
            print(f"  [Navigate] Page load timeout (expected for B站), continuing... ({e})")

        # 等待首次渲染
        await asyncio.sleep(2)

        # CDP: 检查页面就绪状态
        try:
            ready = await self._cdp.send("Runtime.evaluate", {
                "expression": "JSON.stringify({readyState: document.readyState, cardCount: document.querySelectorAll('.bili-video-card').length})",
                "returnByValue": True,
            })
            info = json.loads(ready["result"]["value"])
            print(f"  [CDP] Page ready: {info.get('readyState', '?')}, initial cards: {info.get('cardCount', 0)}")
        except Exception:
            print(f"  [CDP] Page ready check skipped")

    async def _scroll_and_await_render(self):
        """分段滚动页面，等待懒加载卡片渲染"""
        for i in range(self.scroll_passes):
            # CDP: 滚动到指定位置
            ratio = (i + 1) / self.scroll_passes
            await self._cdp.send("Runtime.evaluate", {
                "expression": f"window.scrollTo({{top: document.body.scrollHeight * {ratio}, behavior: 'smooth'}})",
            })
            await asyncio.sleep(1.5)

            # 检查当前卡片数量
            cnt = await self._cdp.send("Runtime.evaluate", {
                "expression": str(
                    "document.querySelectorAll('.bili-video-card:not(:has(.bili-video-card__skeleton))').length"
                ),
                "returnByValue": True,
            })
            rendered = cnt["result"]["value"]
            print(f"  [Scroll] {i+1}/{self.scroll_passes} | rendered cards: {rendered}")

        # 滚回顶部
        await self._cdp.send("Runtime.evaluate", {
            "expression": "window.scrollTo({top: 0, behavior: 'instant'})",
        })
        await asyncio.sleep(1)

    async def _extract_videos(self) -> list[dict]:
        """从页面提取视频信息"""
        # 主提取
        result = await self._cdp.send("Runtime.evaluate", {
            "expression": EXTRACT_JS,
            "returnByValue": True,
        })
        raw = result.get("result", {}).get("value", "[]")

        try:
            videos = json.loads(raw)
        except json.JSONDecodeError:
            videos = []

        # 如果主提取失败，用降级方案
        if len(videos) == 0:
            print("  [Extract] Primary extraction returned 0, trying fallback...")
            result = await self._cdp.send("Runtime.evaluate", {
                "expression": FALLBACK_JS,
                "returnByValue": True,
            })
            raw = result.get("result", {}).get("value", "[]")
            try:
                videos = json.loads(raw)
            except json.JSONDecodeError:
                videos = []

        return videos

    async def _get_page_info(self) -> dict:
        """通过 CDP 获取页面元信息"""
        info = await self._cdp.send("Runtime.evaluate", {
            "expression": "JSON.stringify({title: document.title, url: location.href})",
            "returnByValue": True,
        })
        return json.loads(info["result"]["value"])

    async def _save_debug(self):
        """调试模式：保存截图和 HTML"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        screenshot_path = f"debug_bilibili_{timestamp}.png"
        html_path = f"debug_bilibili_{timestamp}.html"

        await self._page.screenshot(path=screenshot_path, full_page=True)
        html = await self._page.content()
        Path(html_path).write_text(html, encoding="utf-8")
        print(f"  [Debug] Screenshot saved: {screenshot_path}")
        print(f"  [Debug] HTML saved: {html_path}")

    async def _cleanup(self):
        """清理资源"""
        if self._cdp:
            try:
                await self._cdp.detach()
            except Exception:
                pass
        if self._browser:
            try:
                await self._browser.close()
            except Exception:
                pass
        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception:
                pass

    # ── 公开接口 ──────────────────────────────────────────────────────

    async def scrape(self) -> list[dict]:
        """执行完整抓取流程，返回视频列表"""
        try:
            await self._setup_browser()
            await self._navigate_and_wait()
            await self._scroll_and_await_render()

            # 获取页面信息
            page_info = await self._get_page_info()
            print(f"  [CDP] Page title: {page_info.get('title', 'N/A')}")

            # 调试模式
            if self.debug:
                await self._save_debug()

            # 提取视频数据
            raw_videos = await self._extract_videos()
            print(f"  [Extract] Raw: {len(raw_videos)} cards found")

            # 去重
            seen = set()
            videos = []
            for v in raw_videos:
                url = v.get("url", "")
                if url and url not in seen:
                    seen.add(url)
                    videos.append(v)

            # 过滤空标题
            videos = [v for v in videos if v.get("title")]

            # 截取目标数量
            if len(videos) > self.target_count:
                videos = videos[:self.target_count]

            print(f"  [Extract] Deduped: {len(videos)} videos (target: {self.target_count})")
            return videos

        finally:
            await self._cleanup()


# ── 输出格式化 ──────────────────────────────────────────────────────────

def print_banner(args) -> None:
    """打印启动横幅"""
    print()
    print("=" * 72)
    print("  B 站首页推荐视频抓取器  |  Enhanced Edition")
    print("  Tech: Python + Playwright + Chrome DevTools Protocol (CDP)")
    print(f"  Mode: {'Headless' if args.headless else 'Visible'} | "
          f"Target: {args.count} | Scrolls: {args.scroll}")
    print("=" * 72)
    print()


def print_table(videos: list[dict]) -> None:
    """终端表格输出"""
    if not videos:
        print("\n  [!] No videos extracted. "
              "Page structure may have changed. Try --debug mode.")
        return

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n{'─' * 72}")
    print(f"  Fetch time: {now}  |  Total: {len(videos)} videos")
    print(f"{'─' * 72}")

    for i, v in enumerate(videos, 1):
        title = v["title"]
        if len(title) > 55:
            title = title[:55] + "..."

        author = v["author"] or "(unknown)"
        duration = f" [{v['duration']}]" if v.get("duration") else ""
        plays = f" | play: {v['play_count']}" if v.get("play_count") else ""
        danmu = f" | danmu: {v['danmu_count']}" if v.get("danmu_count") else ""
        likes = f" | like: {v['like_count']}" if v.get("like_count") else ""

        print(f"  [{i:02d}] {title}{duration}")
        print(f"       UP: {author}{plays}{danmu}{likes}")
        if v.get("rcmd_reason"):
            print(f"       Rec: {v['rcmd_reason']}")
        print(f"       {v['url']}")
        print()

    print(f"{'─' * 72}")


def save_json(videos: list[dict], path: str) -> Path:
    """保存 JSON 文件"""
    out = Path(path)
    data = {
        "source": "bilibili.com - Homepage Recommendations",
        "fetch_time": datetime.now().isoformat(),
        "count": len(videos),
        "videos": videos,
    }
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  [Output] JSON saved: {out.resolve()}")
    return out


def save_csv(videos: list[dict], path: str) -> Path:
    """保存 CSV 文件"""
    out = Path(path)
    fieldnames = [
        "title", "author", "bv_id", "url", "cover",
        "duration", "play_count", "danmu_count", "like_count",
        "rcmd_reason", "description",
    ]
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(videos)
    print(f"  [Output] CSV saved: {out.resolve()}")
    return out


# ── 入口 ────────────────────────────────────────────────────────────────

async def main():
    parser = argparse.ArgumentParser(
        description="B 站首页推荐视频抓取器 (CDP-based)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python bilibili_scraper.py                          # visible mode, 20 videos
  python bilibili_scraper.py --headless -n 30         # headless, 30 videos
  python bilibili_scraper.py --headless -o out.json   # save JSON
  python bilibili_scraper.py --csv out.csv            # save CSV
  python bilibili_scraper.py --debug                  # debug mode
        """,
    )
    parser.add_argument("--headless", action="store_true",
                        help="Run in headless mode (no browser window)")
    parser.add_argument("--count", "-n", type=int, default=20,
                        help="Number of videos to fetch (default: 20)")
    parser.add_argument("--scroll", "-s", type=int, default=5,
                        help="Scroll passes (default: 5, more = more content)")
    parser.add_argument("--output", "-o", type=str, default=None,
                        help="Output JSON file path")
    parser.add_argument("--csv", type=str, default=None,
                        help="Output CSV file path")
    parser.add_argument("--timeout", "-t", type=int, default=90_000,
                        help="Page load timeout in ms (default: 90000)")
    parser.add_argument("--debug", action="store_true",
                        help="Debug mode: save screenshot + HTML")

    args = parser.parse_args()

    # Windows GBK 兼容
    if sys.platform == "win32":
        sys.stdout = io.TextIOWrapper(
            sys.stdout.buffer, encoding="utf-8", errors="replace"
        )
        sys.stderr = io.TextIOWrapper(
            sys.stderr.buffer, encoding="utf-8", errors="replace"
        )

    print_banner(args)

    scraper = BilibiliScraper(
        headless=args.headless,
        target_count=args.count,
        scroll_passes=args.scroll,
        timeout=args.timeout,
        debug=args.debug,
    )

    t0 = time.time()
    videos = await scraper.scrape()
    elapsed = time.time() - t0

    # 输出
    print_table(videos)

    if args.output:
        save_json(videos, args.output)
    else:
        # 默认保存 JSON
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        save_json(videos, f"bilibili_videos_{ts}.json")

    if args.csv:
        save_csv(videos, args.csv)

    print(f"  [Done] {len(videos)} videos in {elapsed:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
