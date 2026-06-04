#!/usr/bin/env python
"""
爬虫入口
用法:
    python run.py                          # 浏览器渲染模式（单次）
    python run.py --api                    # API 直连模式（先浏览器确认API，再HTTP直连）
    python run.py --domain DOMAIN          # 覆盖域名
    python run.py --path /activity/xxx/1   # 覆盖目标路径
    python run.py --schedule               # 定时任务（每 N 分钟）
    python run.py --load data/xxx.json     # 加载已有数据，进入分析模式
    python run.py --headless=false         # 显示浏览器（调试用）
    python run.py --screenshot             # 保存页面截图
"""
import argparse
import asyncio
import logging
import sys
from pathlib import Path

import yaml

from scraper import SpaScraper
from export import export_all, load_data

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("run")


async def schedule_loop(config_path: str, interval_minutes: int, api_mode: bool = False):
    logger.info(f"Schedule started, every {interval_minutes} min")
    while True:
        try:
            scraper = SpaScraper(config_path)
            if api_mode:
                records = await scraper.api_only_scrape()
            else:
                records = await scraper.scrape_all()

            if records:
                export_all(records, scraper.config["output"]["data_dir"])
        except Exception as e:
            logger.error(f"Schedule error: {e}")
        await asyncio.sleep(interval_minutes * 60)


def main():
    parser = argparse.ArgumentParser(description="SPA Web Scraper")
    parser.add_argument("--config", default="config.yaml", help="Config file path")
    parser.add_argument("--domain", help="Override base URL domain")
    parser.add_argument("--path", help="Override target path")
    parser.add_argument("--schedule", action="store_true", help="Enable periodic scraping")
    parser.add_argument("--api", action="store_true", help="API direct mode")
    parser.add_argument("--headless", default="true")
    parser.add_argument("--screenshot", action="store_true", help="Save screenshots")
    parser.add_argument("--load", help="Load saved data for analysis")
    args = parser.parse_args()

    # --- 分析模式：加载已有数据 ---
    if args.load:
        import pandas as pd
        df = load_data(args.load)
        print(f"\nLoaded {len(df)} records")
        print(f"Columns: {list(df.columns)[:20]}...")
        print(df.head(10).to_string())
        print(f"\nShape: {df.shape}")
        return

    # --- 动态修改配置 ---
    with open(args.config, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    if args.domain:
        cfg["base_url"] = args.domain
    if args.path:
        cfg["target_paths"] = [args.path]
    if args.headless.lower() == "false":
        cfg["request"]["headless"] = False
    if args.screenshot:
        cfg["output"]["save_screenshot"] = True

    tmp_config = "config_runtime.yaml"
    with open(tmp_config, "w", encoding="utf-8") as f:
        yaml.dump(cfg, f, allow_unicode=True)

    # --- 执行 ---
    if args.schedule:
        interval = cfg["schedule"]["interval_minutes"]
        asyncio.run(schedule_loop(tmp_config, interval, api_mode=args.api))
    else:
        scraper = SpaScraper(tmp_config)
        if args.api:
            records = scraper.run_api_mode()
        else:
            records = scraper.run()

        if records:
            export_all(records, cfg["output"]["data_dir"])

            success = [r for r in records if "error" not in r]
            failed = [r for r in records if "error" in r]
            print(f"\n{'='*50}")
            print(f"Done: {len(success)} success, {len(failed)} failed")
            for r in success:
                api_count = len(r.get("api_responses", {}))
                sign = r.get("sign_data", {}).get("amounts", [])
                print(f"  [OK] {r['url']}")
                print(f"       APIs captured: {api_count}")
                if sign:
                    # 处理 Windows GBK 控制台编码问题
                    safe_sign = [s.encode("ascii", errors="replace").decode("ascii") for s in sign]
                    print(f"       Sign amounts: {safe_sign}")
            for r in failed:
                print(f"  [FAIL] {r['url']} - {r.get('error', 'unknown')}")
            print(f"Data saved to: {scraper.output_dir}/")
            print(f"{'='*50}")

        # 清理临时配置
        Path(tmp_config).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
