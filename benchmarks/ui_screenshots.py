"""Screenshot each Streamlit tab for one run. usage: shots.py RUN_ID_FRAGMENT OUTDIR"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

frag, out = sys.argv[1], Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
CHROME = str(Path.home() / ".cache/ms-playwright/chromium-1243/chrome-linux64/chrome")
TABS = {"Results": "ui_results", "Analysis": "ui_analysis", "Verification & review": "ui_review",
        "Report & export": "ui_report"}

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    pg.goto("http://127.0.0.1:8599/", wait_until="networkidle")
    pg.wait_for_selector('[data-testid="stSelectbox"]', timeout=30000)
    pg.wait_for_timeout(2500)
    # choose the run in the sidebar selectbox
    pg.locator('[data-testid="stSidebar"] [data-testid="stSelectbox"] div[role="combobox"], [data-testid="stSidebar"] [data-testid="stSelectbox"] input').first.click()
    pg.wait_for_timeout(500)
    pg.keyboard.type(frag)
    pg.wait_for_timeout(800)
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(4000)
    pg.screenshot(path=str(out / "ui_research.png"))
    for tab, name in TABS.items():
        pg.get_by_role("tab", name=tab).click()
        pg.wait_for_timeout(4000)
        if name == "ui_review":
            # expanders of other tabs stay in the page but hidden: click the first visible one
            pg.locator('[data-testid="stExpander"] summary >> visible=true').first.click()
            pg.wait_for_timeout(1500)
        pg.screenshot(path=str(out / f"{name}.png"), full_page=False)
        print("saved", name)
    b.close()
