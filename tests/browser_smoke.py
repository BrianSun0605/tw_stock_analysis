"""Run explicitly in CI with a local web server and Playwright Chromium."""

import threading
from types import SimpleNamespace

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

import webui


def test_mobile_report_languages_and_offline_classroom(monkeypatch):
    calls = []

    def analyze(query, **kwargs):
        calls.append(query)
        return SimpleNamespace(preview={"stock": {"stock_id": query, "name": "台積電"}})

    def generate(result, *, language, **kwargs):
        calls.append(language)
        return f"sample-{language}.pdf"

    monkeypatch.setattr(webui, "analyze_service", analyze)
    monkeypatch.setattr(webui, "generate_report_service", generate)
    app = webui.create_app(testing=True, public_mode=True)
    disconnected = threading.Event()

    class Handler(WSGIRequestHandler):
        def handle(self):
            # Chromium can still send service-worker fetches to loopback when
            # Playwright sets the page offline. Drop those connections too.
            if disconnected.is_set():
                return
            super().handle()

    server = make_server(
        "127.0.0.1",
        0,
        app,
        threaded=True,
        request_handler=Handler,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as runner:
            browser = runner.chromium.launch()
            context = browser.new_context(viewport={"width": 390, "height": 844})
            page = context.new_page()
            url = f"http://127.0.0.1:{server.server_port}/"
            page.goto(url)
            expect(page.locator("#offlineStatus")).to_contain_text("已就緒")
            page.wait_for_function("!!navigator.serviceWorker.controller")
            page.fill("#stockQuery", "2330")
            page.locator("#searchResults li").first.click()
            page.locator("#generatePdf").click()
            expect(page.locator("#downloadPdf")).to_be_visible()
            page.select_option("#languageSelect", "en")
            expect(page.locator("html")).to_have_attribute("lang", "en")
            expect(page.locator("#pdfLanguage")).to_have_value("en")
            page.locator("#generatePdf").click()
            expect(page.locator("#downloadEnglishPdf")).to_be_visible()
            expect(page.locator("#downloadPdf")).to_be_visible()
            assert calls == ["2330", "zh-TW", "en"]

            disconnected.set()
            context.set_offline(True)
            page.close()
            page = context.new_page()
            response = page.goto(url)
            assert response.from_service_worker
            expect(page.locator("#lookup")).to_be_visible()
            expect(page.locator("#shutdownApp")).to_have_count(0)
            page.fill("#lookup", "0050")
            expect(page.locator("#matches")).to_contain_text("元大台灣50")
            page.click("#openLearning")
            page.locator(".course-actions button").first.click()
            page.locator(".lesson-star").click()
            page.reload()
            page.click("#openLearning")
            expect(page.locator(".course-actions")).to_contain_text("Key questions (1)")
            assert not page.evaluate("async () => !!(await caches.match('/'))")
            disconnected.clear()
            context.set_offline(False)
            page.reload()
            expect(page.locator("#stockQuery")).to_be_visible()
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
