"""Run a real browser against the compiled UI and a fresh temporary database."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]

def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
    origin=f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as tmp:
        env={**os.environ,"DATABASE_URL":"sqlite:///"+tmp+"/browser.db","SEED_DEMO":"true","MISSION_CONTROL_TOKEN":"","TOOL_TRANSPORT":"direct"}
        proc=subprocess.Popen([sys.executable,"-m","uvicorn","backend.main:app","--host","127.0.0.1","--port",str(port)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(origin+"/api/health",timeout=1).close();break
                except Exception: time.sleep(.2)
            else: raise RuntimeError("API did not start")
            with sync_playwright() as p:
                executable=os.getenv("CHROMIUM_EXECUTABLE")
                browser=p.chromium.launch(headless=True,**({"executable_path":executable} if executable else {}),args=["--no-sandbox"])
                page=browser.new_page(viewport={"width":1440,"height":1000},device_scale_factor=1)
                page.set_default_timeout(10000)
                errors=[]
                page.on("pageerror",lambda error: errors.append(str(error)))
                page.goto(origin)
                expect(page.get_by_role("heading",name="Operations overview")).to_be_visible(timeout=20000)
                expect(page.get_by_role("button",name="Review request")).to_be_visible(timeout=20000)
                screenshot=os.getenv("DEMO_SCREENSHOT")
                if screenshot: page.screenshot(path=screenshot,full_page=True)
                page.get_by_role("button",name="Review request").click()
                expect(page.get_by_text("HUMAN APPROVAL REQUIRED")).to_be_visible()
                expect(page.get_by_text("Handed draft to Relay",exact=False)).to_be_visible()
                page.get_by_role("button",name="Approve",exact=True).click()
                expect(page.get_by_text("Saved to archive")).to_be_visible(timeout=15000)
                print("Approval and archive write passed", flush=True)
                page.get_by_role("button",name="Close execution").click()
                page.get_by_role("button",name="Archive",exact=True).click()
                expect(page.get_by_text("APPROVED RESULT",exact=True)).to_be_visible()
                page.get_by_role("button",name="Agents",exact=True).click()
                page.get_by_role("button",name="New agent").click()
                page.get_by_label("Agent name").fill("Orion")
                page.get_by_label("Role / responsibility").fill("Portfolio acceptance testing")
                page.get_by_role("button",name="Save agent").click()
                expect(page.get_by_role("heading",name="Orion")).to_be_visible()
                print("Agent creation passed", flush=True)
                page.get_by_role("button",name="Run workflow",exact=True).click()
                page.get_by_label("Agent",exact=True).select_option(label="Orion · demo")
                page.get_by_label("Input / evidence").fill("The test verifies that the public demo executes a real workflow.")
                page.get_by_role("button",name="Start execution").click()
                expect(page.get_by_text("Research digest (offline demo)",exact=False)).to_be_visible(timeout=15000)
                expect(page.get_by_text("Completed",exact=True).last).to_be_visible(timeout=15000)
                page.get_by_role("button",name="Close execution").click()
                print("Workflow launch passed", flush=True)
                page.get_by_role("button",name="Schedules",exact=True).click()
                page.get_by_role("button",name="New schedule").click()
                page.get_by_label("Schedule name").fill("Recurring demo")
                page.get_by_role("dialog",name="Create schedule").get_by_role("button",name="Create schedule",exact=True).click()
                expect(page.get_by_text("Recurring demo",exact=True)).to_be_visible()
                page.get_by_role("button",name="Pause",exact=True).click()
                expect(page.get_by_role("button",name="Resume",exact=True)).to_be_visible()
                page.set_viewport_size({"width":390,"height":844})
                page.get_by_role("button",name="Toggle navigation").click()
                page.get_by_role("button",name="Overview",exact=True).click()
                expect(page.get_by_role("heading",name="Operations overview")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),"Mobile layout overflows"
                assert not errors,errors
                browser.close()
            print("Browser acceptance: approval, archive, agent creation, execution, schedule, mobile navigation passed.")
        finally:
            proc.terminate()
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill()

if __name__=="__main__":main()
