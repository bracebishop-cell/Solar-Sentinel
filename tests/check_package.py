"""Exercise the shipped dashboard and match it to the integration's real defaults."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import tempfile
import zipfile

from playwright.sync_api import sync_playwright

from test_model import M

root = Path("custom_components/solar_sentinel")
builder = runpy.run_path("tools/build_release.py")
tag = builder["release_tag"]()
with tempfile.TemporaryDirectory() as folder:
    target = Path(folder) / f"Solar-Sentinel-{tag}.zip"
    builder["build"](tag, Path(folder))
    assert (
        Path(str(target) + ".sha256").read_text().split()[0]
        == hashlib.sha256(target.read_bytes()).hexdigest()
    )
    with zipfile.ZipFile(target) as package:

        def read(item):
            return package.read(str(root / item)).decode()

        card = read("www/solar-sentinel.js")
        for path in ("strings.json", "translations/en.json"):
            labels = json.loads(read(path))["options"]["step"]["init"]["data"]
            assert set(labels) == set(M.DEFAULT_IDS), path
        assert json.loads(read("manifest.json"))["version"] == tag[1:]

M.validate(M.DEFAULT_IDS, M.DEFAULTS)
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_BIN"))
    page = browser.new_page()
    page.route(
        "http://test.local/**",
        lambda route: route.fulfill(content_type="text/html", body="<body></body>"),
    )
    page.goto("http://test.local/")
    page.add_script_tag(content=card, type="module")
    page.wait_for_function("!!customElements.get('solar-sentinel')")
    page.evaluate("""()=>{
        window.card=document.createElement('solar-sentinel');
        card.setConfig({type:'custom:solar-sentinel'});
        document.body.append(card);
    }""")
    page.wait_for_function("card.ready && card.app")
    assert page.evaluate("card.ids") == M.DEFAULT_IDS
    frame = page.frame_locator("iframe")
    assert frame.locator("#ssVersion").text_content() == tag
    inputs = frame.locator('#config input[id^="set-"]').evaluate_all(
        "els=>Object.fromEntries(els.map(el=>[el.id.slice(4),el.valueAsNumber]))"
    )
    inputs["adaptive"] = frame.locator("#adaptive").is_checked()
    inputs["solarMode"] = frame.locator("#solarMode").input_value()
    inputs["mcMode"] = frame.locator("#mcMode").input_value()
    inputs["mcTarget"] = int(frame.locator("#mcTarget").input_value())
    assert inputs == M.DEFAULTS, (inputs, M.DEFAULTS)
    page.evaluate("card.edit()")
    picker = page.evaluate(
        """()=>Array.from(card.shadowRoot.querySelectorAll('dialog .list button small:first-of-type'),el=>el.textContent)"""
    )
    assert sorted(picker) == sorted(M.DEFAULT_IDS.values()), picker
    browser.close()
print(
    f"{tag} package, {len(inputs)} parameters and {len(picker)} entity assignments verified"
)
