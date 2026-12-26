"""Run from repository root after installing Playwright and Chromium."""

import asyncio
import os
from pathlib import Path

from adapter_checks import fixtures
from playwright.sync_api import sync_playwright

records = asyncio.run(fixtures())
source = Path("custom_components/solar_sentinel/www/solar-sentinel.js").read_text()
with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_BIN"))
    for width in (1330, 390, 355):
        ctx = b.new_context(
            viewport={"width": width, "height": 900},
            reduced_motion="reduce" if width == 390 else "no-preference",
            timezone_id="Africa/Johannesburg",
        )
        pg = ctx.new_page()
        pg.route(
            "http://test.local/**",
            lambda r: r.fulfill(
                status=200,
                content_type="text/html",
                body='<!doctype html><body style="margin:0"></body>',
            ),
        )
        errors = []
        pg.on("pageerror", lambda e: errors.append(e.stack[:340]))
        pg.on(
            "console",
            lambda msg: (
                errors.append(msg.text) if msg.type in ["warning", "error"] else None
            ),
        )
        pg.set_default_timeout(5000)
        pg.goto("http://test.local/ha")
        pg.add_script_tag(content=source, type="module")
        pg.wait_for_function("customElements.get('solar-sentinel')!==undefined")
        run = pg.evaluate
        run("""()=>{
  window.card=document.createElement('solar-sentinel');
  card.setConfig({type:'custom:solar-sentinel'});
  document.body.append(card);
  window.calls=[];
  window.h={connected:true,states:{},user:{is_admin:true},services:{solar_sentinel:{configure:{}}},callWS:async msg=>{calls.push(msg);return window.engine}};
  window.frameUpdate=e=>{
    window.engine=e; Date.now=()=>e.ts*1000;
    h.states['sensor.solar_sentinel']={attributes:{engine:e}};
    card.hass=h; card.update();
  };
  }""")
        pg.wait_for_function("card.ready")
        run(
            """()=>{window.d=card.frame.contentDocument;window.el=k=>d.getElementById(k);window.nav=t=>d.querySelector('nav [data-view='+t+']').click()}"""
        )
        for i, e in enumerate(records[:-1]):
            run("e=>frameUpdate(e)", e)
            pg.wait_for_timeout(50)
            assert not run("card.frame.hidden"), run("card.box.innerText")
            assert run("el('future').querySelector('svg')!==null")
            assert run("el('sky').dataset.phase") == ("sun" if 1 <= i <= 4 else "moon")
            if i == 3 or i == 7:
                if os.getenv("SS_CAPTURE"):
                    pg.screenshot(path=f"/tmp/dashboard-{width}-{i}.png")
                for tab in ["solar", "accuracy", "settings", "overview"]:
                    run("t=>nav(t)", tab)
                    pg.wait_for_timeout(90)
                    assert not errors, errors
                    assert run(
                        "d.documentElement.scrollWidth<=card.frame.contentWindow.innerWidth"
                    ), (tab, width)
        run("nav('settings')")
        assert run("el('set-goal').value") == "28"
        run(
            """()=>{el('set-goal').value=30;el('set-goal').dispatchEvent(new Event('input'))}"""
        )
        pg.wait_for_timeout(440)
        assert run("calls.at(-1).type") == "solar_sentinel/preview"
        run("el('commit').click()")
        assert run("calls.at(-1).service_data.settings.inverterLimit") == 5000
        run("e=>frameUpdate(e)", records[-1])
        assert run("el('commit').disabled")
        run("el('revert').click()")
        assert run("el('set-goal').value") == "31"
        run("el('entityButton').click()")
        run("card.shadowRoot.querySelector('.apply').click()")
        assert run("calls.at(-1).service_data.revision") == 1
        assert not errors, errors
        ctx.close()
        print("Dashboard passed", width)
    b.close()
