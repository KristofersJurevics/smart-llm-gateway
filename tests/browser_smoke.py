import os,subprocess,sys,time,tempfile
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright,expect
with tempfile.TemporaryDirectory() as t:
    env={**os.environ,"GATEWAY_DB":str(Path(t)/"db.sqlite"),"GATEWAY_TEAMS_JSON":"{}"}
    server=subprocess.Popen([sys.executable,"-m","uvicorn","llm_gateway.api:app","--host","127.0.0.1","--port","8769"],env=env)
    try:
        for _ in range(50):
            try:
                with urlopen("http://127.0.0.1:8769/health",timeout=1):break
            except OSError:time.sleep(.2)
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
            page=browser.new_page(viewport={"width":1440,"height":950})
            page.goto("http://127.0.0.1:8769/");page.locator("#run").click()
            expect(page.locator("#trace")).to_contain_text("demo-backup")
            expect(page.locator("#trace")).to_contain_text("http_503")
            expect(page.locator("#success")).to_have_text("1/1")
            if os.getenv("BROWSER_SCREENSHOT"):page.screenshot(path=os.getenv("BROWSER_SCREENSHOT"),full_page=True)
            page.locator("#scenario").select_option("rate_limit");page.locator("#run").click()
            expect(page.locator("#trace")).to_contain_text("rate_limited")
            page.locator("#scenario").select_option("budget");page.locator("#run").click()
            expect(page.locator("#trace")).to_contain_text("budget_blocked")
            page.set_viewport_size({"width":390,"height":844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            browser.close()
    finally:server.terminate();server.wait(15)
