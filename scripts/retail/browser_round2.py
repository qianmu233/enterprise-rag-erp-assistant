"""Exercise the project UI in a separate headless browser and save post-login screenshots."""
import argparse
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from check_api import settings
from eval_retail_round2 import LIBRARY


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--port", type=int, default=28080)
    parser.add_argument("--output", type=Path, default=Path("docs/retail-round2-evidence/screenshots"))
    parser.add_argument("--browser", type=Path, default=Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
                        / "Microsoft/Edge/Application/msedge.exe")
    args = parser.parse_args()
    config = settings(args.env_file)
    args.output.mkdir(parents=True, exist_ok=True)
    outcomes = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(args.browser), headless=True)
        for role in ("finance", "employee"):
            page = browser.new_page(viewport={"width": 1400, "height": 940})
            page.goto(f"http://127.0.0.1:{args.port}/", wait_until="domcontentloaded")
            page.locator('#signin input[name="username"]').fill(role)
            page.locator('#signin input[name="password"]').fill(config[f"RETAIL_{role.upper()}_PASSWORD"])
            page.locator("#signin button").click()
            expect(page.locator("#identity")).to_contain_text(role.upper())
            expect(page.locator("#scale")).to_contain_text("1,067,371")
            page.locator('#business select[name="kind"]').select_option("sku-sales")
            page.locator("#business button").first.click()
            expect(page.locator("#business-result")).to_contain_text(
                "GBP" if role == "finance" else "当前角色无访问权限")
            page.locator('#chat select[name="knowledgeBaseId"]').select_option(label=LIBRARY)
            page.locator('#chat textarea[name="question"]').fill("可用库存等于补货阈值会触发预警吗？")
            page.locator('#chat button[value="search"]').click()
            expect(page.locator("#citations")).to_contain_text("03-stock-threshold.txt")
            page.screenshot(path=str(args.output / f"workbench-{role}.png"), full_page=True)
            outcomes.append({"role": role, "scale": True, "sku_sales_authorized": role == "finance",
                             "accessible_policy_cited": True})
            page.close()
        browser.close()
    (args.output / "browser.json").write_text(json.dumps(outcomes, indent=2), encoding="utf-8")
    print(outcomes)


if __name__ == "__main__":
    main()
