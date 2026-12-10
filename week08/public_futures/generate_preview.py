"""Optional authoring tool; static hosting and synchronization need no browser."""
from pathlib import Path
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parent
with sync_playwright() as pw:
    browser=pw.chromium.launch(headless=True,channel='msedge')
    page=browser.new_page(viewport={'width':1200,'height':630},device_scale_factor=1)
    page.goto((root/'brand/social-preview.html').as_uri())
    page.screenshot(path=str(root/'web/social-preview.png'))
    browser.close()
print('social-preview.png: 1200 x 630')
