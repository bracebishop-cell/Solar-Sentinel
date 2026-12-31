"""Run from repository root after installing Playwright and Chromium."""

import asyncio
import os
from pathlib import Path

from adapter_checks import active_cycle, fixtures, heavy_load, morning_load
from playwright.sync_api import sync_playwright

records = asyncio.run(fixtures())
heavy = asyncio.run(heavy_load())
morning = asyncio.run(morning_load())
cycle = asyncio.run(active_cycle())
stopped = asyncio.run(active_cycle(stop=True))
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
        pg.on("pageerror", lambda e, errors=errors: errors.append(e.stack[:340]))
        pg.on(
            "console",
            lambda msg, errors=errors: (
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
        # The dashboard must mount even before HA sends the first hass object.
        assert run(
            "!card.frame.hidden && !el('waiting').hidden && el('overview').hidden"
        )
        assert run(
            "[...el('readings').querySelectorAll('b')].every(b=>b.textContent==='—')"
        )
        run("el('editWaiting').click()")
        assert run("card.shadowRoot.querySelector('dialog').open")
        run("card.shadowRoot.querySelector('dialog').close()")
        for tab in ("solar", "accuracy", "settings", "overview"):
            run("t=>nav(t)", tab)
            assert run(
                "d.documentElement.scrollWidth<=card.frame.contentWindow.innerWidth"
            )
            assert not errors, errors
        run("e=>frameUpdate(e)", records[0])
        for key in ("soc", "load"):
            run(
                """key=>{
              h.states[engine.ids[key]]={state:'unavailable'};
              h.states[engine.ids.pv]={state:'1.25',attributes:{unit_of_measurement:'kW'}};
              h.states[engine.ids[key==='soc'?'load':'soc']]={state:'64',attributes:{unit_of_measurement:key==='soc'?'W':'%'}};
              card.update();
            }""",
                key,
            )
            assert run(
                "!el('waiting').hidden && el('overview').hidden && !!el('previousChart').querySelector('svg')"
            )
            assert run("el('readings').innerText.includes('1,250 W')")
            assert run("!d.body.innerText.includes('Reduce load by')")
            if key == "load" and os.getenv("SS_CAPTURE"):
                pg.screenshot(path=f"/tmp/offline-{width}.png")
            run(
                """key=>{
              delete h.states[engine.ids[key]];
              card.update();
              if(el('waiting').hidden)throw Error('Removed entity still shown as live');
              frameUpdate({...engine,inputs:null,result:null,series:null,status:'Check Household load'});
              nav('settings');
            }""",
                key,
            )
            assert run("!el('settings').hidden && !el('cfgChart').querySelector('svg')")
            assert run("el('set-goal').value==='28'")
            run("""()=>{
              el('set-goal').value=29;delete h.states['sensor.solar_sentinel'];card.update();
              h.states[engine.ids.soc]={state:'64',attributes:{unit_of_measurement:'%'}};
              h.states[engine.ids.load]={state:'850',attributes:{unit_of_measurement:'W'}};
            }""")
            run("e=>frameUpdate(e)", records[0])
            assert run("!el('settings').hidden && el('set-goal').value==='29'")
            run("()=>{el('revert').click();nav('overview')}")
            assert run("!el('overview').hidden && el('waiting').hidden")
        for outage in (
            "h.connected=false",
            "h.states={}",
            "Date.now=()=>engine.ts*1000+126000",
            "h.states['sensor.solar_sentinel'].state='unavailable'",
        ):
            run("()=>{" + outage + ";card.update()}")
            assert run("!el('waiting').hidden && !card.frame.hidden")
            run(
                """e=>{h.connected=true;
              h.states[e.ids.soc]={state:'64',attributes:{unit_of_measurement:'%'}};
              h.states[e.ids.load]={state:'850',attributes:{unit_of_measurement:'W'}};
              frameUpdate(e)}""",
                records[0],
            )
            assert run("!el('overview').hidden && el('waiting').hidden")
        assert not errors, errors
        for i, e in enumerate(records[:-1]):
            run("e=>frameUpdate(e)", e)
            pg.wait_for_timeout(50)
            assert not run("card.frame.hidden"), run("d.body.innerText")
            assert run("el('future').querySelector('svg')!==null")
            assert run("el('sky').dataset.phase") == ("sun" if 1 <= i <= 4 else "moon")
            if i == 3 or i == 7:
                if os.getenv("SS_CAPTURE"):
                    pg.screenshot(path=f"/tmp/dashboard-{width}-{i}.png")
                for tab in ["solar", "accuracy", "settings", "overview"]:
                    run("t=>nav(t)", tab)
                    pg.wait_for_timeout(90)
                    if tab == "solar":
                        assert run(
                            "el('pvRest').closest('article').offsetTop===el('pvTomorrow').closest('article').offsetTop"
                        )
                        assert (
                            run("el('pvTomorrow').textContent")
                            == f"{e['tomorrow']['solar_kwh']:.2f} kWh"
                        )
                        assert (
                            run("el('pvRest').textContent")
                            == f"{e['tomorrow']['remaining_kwh']:.2f} kWh"
                        )
                        assert run(
                            "!el('solarBattery') && !el('pvHome') && el('ssLoadBanner').hidden"
                        )
                    if tab == "overview":
                        assert run(
                            "el('overview').querySelector('.engineBrand').textContent==='Haldex Engine'"
                        )
                        assert run(
                            "!el('overview').contains(el('heatPlan')) && el('overview').contains(el('ssTomorrow')) && el('overview').contains(el('solarDetails')) && !el('overview').contains(el('cycleCard'))"
                        )
                        assert run("!d.body.innerText.toLowerCase().includes('geyser')")
                    if tab == "accuracy":
                        assert run(
                            "el('sourceOriginal').classList.contains('selected')"
                        )
                        assert run("el('errorOriginal').textContent==='—'")
                    if (
                        os.getenv("SS_CAPTURE")
                        and i == 3
                        and tab in ("accuracy", "solar")
                    ):
                        pg.screenshot(path=f"/tmp/{tab}-{width}.png")
                    assert not errors, errors
                    assert run(
                        "d.documentElement.scrollWidth<=card.frame.contentWindow.innerWidth"
                    ), (tab, width)
        run(
            """e=>{
            e.profile.solarAccuracy={days:6,hours:34,selected:'adaptive',original:25,adaptive:4.3,learned:.8};
            e.tomorrow.solar_kwh=16.8;
            frameUpdate(e);nav('accuracy');
        }""",
            records[3],
        )
        assert run(
            "el('sourceAdaptive').classList.contains('selected') && el('errorAdaptive').textContent==='4.3%'"
        )
        if os.getenv("SS_CAPTURE"):
            pg.screenshot(path=f"/tmp/active-{width}.png")
        assert run("el('solarMode').value==='auto' && !el('solarMode').disabled")
        for mode in ('original','adaptive','auto'):
            run("""mode=>{
              el('solarMode').value=mode;el('solarMode').dispatchEvent(new Event('change'));
            }""",mode)
            assert run("calls.at(-1).service_data.settings")=={"solarMode":mode}
            run("""mode=>{
              const e=structuredClone(engine);e.revision++;e.settings.solarMode=mode;
              e.profile.solarAccuracy.selected=mode==='original'?'original':'adaptive';
              frameUpdate(e);
            }""",mode)
            assert run("el('solarMode').value")==mode
        run("nav('solar')")
        assert run("el('pvTomorrow').textContent==='16.80 kWh'")
        run("e=>frameUpdate(e)", records[7])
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
        # Verify both paths after a live refresh and after navigating back,
        # with a regular HA user as well as the admin on the same payload.
        run("()=>{nav('overview');h.user.is_admin=false}")
        run("e=>frameUpdate(e)", heavy)
        pg.wait_for_timeout(850)
        for revisit in (False, True):
            if revisit:
                run("()=>{nav('solar');nav('overview')}")
            assert run("""()=>{
                const svg=el('future').querySelector('svg');
                const path=color=>svg.querySelector('path[stroke="'+color+'"][fill="none"]:not([stroke-dasharray])');
                const held=path('#ff575b'),planned=path('#63dab1');
                const start=p=>p.getPointAtLength(0);
                const end=p=>p.getPointAtLength(p.getTotalLength());
                return !el('planKey').hidden && el('planKey').textContent.includes('After reduction')
                  && held && planned && start(planned).x>start(held).x
                  && planned.getTotalLength()>40 && end(planned).y<end(held).y;
            }"""), width
        if os.getenv("SS_CAPTURE"):
            pg.frame_locator("iframe").locator(".hero").screenshot(
                path=f"/tmp/plan-{width}.png"
            )
        assert not errors, errors
        run("e=>{frameUpdate(e);nav('solar')}", cycle)
        assert run("el('warnings').hidden && el('cycle').textContent==='Auto running'")
        assert run("el('cycleNote').textContent.includes('52m') && el('cycleNote').textContent.includes('3,000 W')")
        assert run("el('feedStatus').textContent==='Live'")
        run("e=>frameUpdate(e)", stopped)
        assert run("el('heatPlan').hidden && el('cycle').textContent==='Switched off'")
        assert run("!d.body.innerText.includes('Check the geyser breaker')")
        run("nav('overview')")
        assert run("el('command').textContent!=='Check equipment'")
        # A small overnight reserve miss should not turn a normal morning red.
        run("""e=>{
          Object.assign(e.inputs,{raw:681,steady:681,heater:0,pv:200,pv_known:true,
             battery_w:352,grid:0,grid_live_w:0,soc:32,minute:350});
          Object.assign(e.result,{start:350,base:669,reduce_in:1332,next_w:669});
          Object.assign(e.result.expected,{ok:false,grid:null,low:22,overloaded:false,geyser_ok:true});
          e.settings.goal=25;e.settings.gridLevel=20;
          e.load_banner={detected:false};e.result.planned.ok=true;
          frameUpdate(e);nav('overview');
        }""",morning)
        pg.wait_for_timeout(200)
        assert run("el('deadline').textContent==='On track' && el('planKey').hidden && el('holdKey').style.getPropertyValue('--key')==='#63dab1'")
        assert run("el('ssLoadBanner').innerText.includes('129 W meter difference')")
        run("""()=>{const e=structuredClone(engine);e.result.expected.grid=1400;
             e.result.expected.low=19;frameUpdate(e);nav('overview')}""")
        assert run("el('reason').textContent.includes('tomorrow at 04:02') && !el('planKey').hidden")
        morning["inputs"]["battery_w"] = 758
        run("e=>{frameUpdate(e);nav('overview')}", morning)
        pg.wait_for_timeout(200)
        assert run(
            "el('deadline').textContent==='09:23' && el('reason').innerText.includes('23 min left')"
        )
        assert run(
            "el('ssLoadBanner').innerText.includes('3,561 W') && el('ssLoadBanner').innerText.includes('758 W')"
        )
        assert run(
            "el('batteryNow').textContent==='48%' && el('batteryState').textContent==='Discharging'"
        )
        assert run(
            "el('nightLow').textContent==='25.1%' && el('evening').textContent==='78.1%'"
        )
        assert run(
            "!el('future').querySelector('[stroke=\"#b496ff\"]') && !d.body.innerText.toLowerCase().includes('geyser')"
        )
        assert run(
            "el('heatPlan').getClientRects().length===0 && el('solarDetails').tagName==='SECTION' && el('headroom').checkVisibility()"
        )
        assert run("d.documentElement.scrollWidth<=card.frame.contentWindow.innerWidth")
        if os.getenv("SS_CAPTURE"):
            pg.screenshot(path=f"/tmp/morning-{width}.png")
            if width == 390:
                pg.set_viewport_size({"width": 390, "height": 1350})
                pg.wait_for_timeout(500)
                pg.screenshot(path="/tmp/Solar-Sentinel-5.0.0-Morning.png")
                pg.set_viewport_size({"width": 390, "height": 900})
        # Delayed, valid simulations may start up to four minutes before this
        # forecast. The graph should resample them without moving the deadline.
        run("""e=>{
          const t=e.series.t.map(s=>540+(s-e.series.t[0])/60-3);
          const median=e.series.soc.expected.slice();
          t.push(2160);median.push(median.at(-1));
          e.mc={
            status:'Ready',n:1000,t,median,age:3,start:537,
            low:median.map((v,i)=>Math.max(0,v-Math.min(12,i))),
            high:median.map((v,i)=>Math.min(100,v+Math.min(14,i))),
            options:[[0,99],[3,98.5],[13,97.2],[18,96],[23,94],[26,89.3],[1623,0]],
            cut:18,feasible:true,planSuccess:96,applied:false,gridFree:23.5,
            success:0,reserve:18,heating:26.5,full:22,
            learning:{samples:32,days:3,mae:3.2,baselineMae:3.9,coverage:87.5,scale:1.08}
          };
          e.settings.mcMode='compare';e.settings.mcTarget=95;
          e.revision+=2;
          h.user.is_admin=true;frameUpdate(e);
        }""", morning)
        assert run("!el('mcCard').hidden && el('mcRate').textContent==='23.5%' && el('deadline').textContent==='09:23'")
        assert run("el('mcFan').points.length===engine.series.t.length*2 && !el('mcBandKey').hidden")
        run("""()=>{
          el('future').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight'}));
        }""")
        assert run("el('future').innerText.includes('Median')")
        run("""()=>{
          el('future').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
          el('mcCard').open=true;
        }""")
        assert run("el('mcCutoff').textContent.includes('09:15') && el('mcTimeline').innerText.includes('09:15') && el('mcRows').children.length===4")
        assert run("d.documentElement.scrollWidth<=card.frame.contentWindow.innerWidth")
        if os.getenv("SS_CAPTURE"):
            pg.wait_for_timeout(400)
            pg.frame_locator("iframe").locator("#mcCard").screenshot(path=f"/tmp/mccard-{width}.png")
        run("nav('accuracy')")
        assert run("el('mcScores').innerText.includes('87.5%') && el('mcProgress').textContent==='Learning'")
        if os.getenv("SS_CAPTURE"):
            pg.frame_locator("iframe").locator("#mcAccuracy").screenshot(path=f"/tmp/mcaccuracy-{width}.png")
        run("nav('settings')")
        if os.getenv("SS_CAPTURE"):
            pg.frame_locator("iframe").locator("#mcSettings").screenshot(path=f"/tmp/mcsettings-{width}.png")
        assert run("el('mcMode').value==='compare' && el('mcTarget').value==='95'")
        run("""()=>{
          el('mcMode').value='active';el('mcTarget').value='90';
          el('mcMode').dispatchEvent(new Event('change'));
          el('commit').click();
        }""")
        assert run("calls.at(-1).service_data.settings.mcTarget===90 && calls.at(-1).service_data.settings.mcMode==='active'")
        run("""()=>{
          el('revert').click();nav('overview');
          const e=structuredClone(engine);
          e.settings.mcMode='active';e.settings.mcTarget=90;e.revision++;
          e.mc.applied=true;e.mc.originalCut=23;e.result.reduce_in=15;
          frameUpdate(e);
        }""")
        assert run("el('mcTag').textContent.includes('Guidance') && el('deadline').textContent==='09:15'")
        run("()=>frameUpdate({...engine,mc:{...engine.mc,feasible:false,cut:0}})")
        assert run("el('mcCutoff').textContent.includes('No eligible plan')")
        run("e=>frameUpdate(e)", morning)
        run("""()=>{
          frameUpdate({...engine,mc:{...engine.mc,age:6}});
        }""")
        assert run("el('mcCard').hidden && !el('mcFan') && el('deadline').textContent==='09:23'")
        run("""()=>{
          frameUpdate({...engine,mc:{status:'Error',reason:'Using standard forecast.'}});
          el('healthButton').click();
        }""")
        assert run("el('checks').innerText.includes('Monte Carlo') && el('checks').innerText.includes('Error')")
        run("()=>{el('closeHealth').click();h.user.is_admin=false;el('mcCard').open=false}")
        run("""e=>{
          e.revision+=4;e.settings.mcMode='off';e.mc={status:'Off'};frameUpdate(e);
        }""", morning)
        assert run("el('mcCard').hidden && !el('mcFan')")
        run("e=>frameUpdate(e)", morning)
        run("nav('solar')")
        assert run(
            "el('ssWindows').hidden && el('heatTitle').textContent.includes('13:15–14:45')"
        )
        assert run(
            "el('heatAdvice').textContent.includes('12:47') && el('cycleCard').hidden"
        )
        assert run("!el('solar').contains(el('solarDetails')) && !el('solar').contains(el('flux'))")
        run("nav('overview')")
        assert run("el('flux').offsetWidth>0 && !d.body.innerText.toLowerCase().includes('geyser')")
        run("()=>{engine.inputs.soc=47;frameUpdate(engine)}")
        assert run("el('batteryNow').textContent==='47%' && el('headroom').checkVisibility()")
        assert run(
            "el('headroom').offsetWidth>0 && d.documentElement.scrollWidth<=card.frame.contentWindow.innerWidth"
        )
        assert run("el('ssTomVal').textContent==='24.69 kWh' && el('ssTomFacts').textContent.includes('kW')")
        assert run("el('flux').dataset.mode==='discharging' && el('balance').textContent==='758 W'")
        run("""()=>{
          window.lastChart=el('future').querySelector('svg');
          const sample=(state,unit)=>({state,attributes:{unit_of_measurement:unit},last_updated:new Date(Date.now()).toISOString()});
          h.states[card.ids.batteryPower]=sample('-0.795','kW');
          h.states[card.ids.gridVoltage]=sample('235.7','V');
          h.states[card.ids.grid]=sample('1985','W');
          card.update();
        }""")
        assert run("lastChart && lastChart===el('future').querySelector('svg')")
        assert run("el('balanceLabel').textContent==='Charging' && el('balance').textContent==='795 W' && el('gridLine').dataset.grid==='import'")
        assert run("d.querySelector('.engineBrand.running')!==null")
        if os.getenv("SS_CAPTURE"):
            pg.frame_locator("iframe").locator("#ssTomorrow").scroll_into_view_if_needed()
            pg.evaluate("card.frame.contentWindow.scrollTo(0,d.body.scrollHeight)")
            pg.wait_for_timeout(300)
            pg.screenshot(path=f"/tmp/lower-{width}.png")
            pg.frame_locator("iframe").locator("#solarDetails").screenshot(path=f"/tmp/details-{width}.png")
        run("el('healthButton').click()")
        assert run("el('health').open && el('checks').innerText.includes('Running') && el('checks').innerText.includes('Learning')")
        if os.getenv("SS_CAPTURE"):
            pg.screenshot(path=f"/tmp/health-{width}.png")
        run("""()=>{
          h.states[card.ids.batteryPower].state='0';
          h.states[card.ids.grid].state='0';card.update();
        }""")
        assert run("el('gridLine').dataset.grid==='connected' && el('flux').dataset.mode==='idle'")
        run("""()=>{
          h.states[card.ids.batteryPower].state='unavailable';
          h.states[card.ids.gridVoltage].state='0';card.update();
        }""")
        assert run("el('balance').textContent==='Unavailable' && el('flowGrid').innerText.includes('offline')")
        run("""()=>{const e=structuredClone(engine);e.status='Update failed';frameUpdate(e)}""")
        assert run("el('checks').innerText.includes('Error') && !d.querySelector('.engineBrand.running')")
        run("()=>{el('closeHealth').click();nav('accuracy')}")
        assert run("el('solarMode').disabled")
        run("nav('settings')")
        assert run("el('set-geyserWatts').value==='3000'")
        run("el('entityButton').click()")
        assert run(
            "card.shadowRoot.querySelector('dialog').innerText.includes(card.ids.breaker)"
        )
        assert not errors, errors
        ctx.close()
        print("Dashboard passed", width)
    # The actual HA panel is constructed without Lovelace setConfig.
    page = b.new_page(viewport={"width": 1440, "height": 980})
    issues = []
    page.on("pageerror", lambda err: issues.append(str(err)))
    page.set_content('<style>html,body{height:100%;margin:0}</style>')
    page.add_script_tag(content=source, type="module")
    page.wait_for_function("!!window.customIcons?.['solar-sentinel']")
    mark = page.evaluate("window.customIcons['solar-sentinel'].getIcon('sunrise')")
    assert mark["viewBox"] == "0 0 24 24" and mark["path"].count("M") == 7
    page.wait_for_function("!!customElements.get('solar-sentinel-panel')")
    page.evaluate("""e=>{
      Date.now=()=>e.ts*1000;
      window.opened=0;
      document.addEventListener('hass-toggle-menu',()=>opened++);
      window.panel=document.createElement('solar-sentinel-panel');
      panel.hass={connected:true,states:{'sensor.solar_sentinel':{attributes:{engine:e}}},
        user:{is_admin:true},services:{solar_sentinel:{configure:{}}}};
      document.body.append(panel);
      window.doc=()=>panel.frame.contentDocument;
    }""", morning)
    page.wait_for_function("panel.ready && panel.app")
    for width in (1440, 1000, 850, 430, 390, 375, 355, 320, 1280):
        page.set_viewport_size({"width": width, "height": 980})
        page.wait_for_function("""()=>doc().documentElement.clientWidth===innerWidth &&
            !!doc().querySelector('.overviewGrid #ssOutlookRow')===(innerWidth>=1000)""")
        page.wait_for_timeout(160)
        assert page.evaluate("""()=>{
          const box=q=>doc().querySelector(q).getBoundingClientRect();
          const menu=box('#drawerToggle'), logo=box('header .logo svg'), title=box('header .logo');
          return menu.width>=44 && logo.width>=20 && menu.right<=logo.left &&
            title.right<=box('header .pair').left+1 && box('#healthButton').right<=innerWidth;
        }"""), width
        if os.getenv("SS_CAPTURE"):
            page.screenshot(path=f"/tmp/panel-{width}.png")
        assert page.evaluate("""()=>{
          const d=doc(), hero=d.querySelector('.hero').getBoundingClientRect(),
            power=d.querySelector('#solarDetails').getBoundingClientRect();
          return panel.frame.offsetHeight===innerHeight &&
            d.documentElement.scrollWidth<=innerWidth &&
            (innerWidth>=1000?power.left>=hero.right:power.top>=hero.bottom-1) &&
            d.getElementById('deadline').textContent==='09:23';
        }"""), width
    page.evaluate("doc().getElementById('drawerToggle').click()")
    assert page.evaluate("opened===1")
    page.evaluate("doc().getElementById('healthButton').click()")
    assert page.evaluate("doc().getElementById('health').open")
    page.evaluate("""()=>{doc().getElementById('closeHealth').click();panel.remove()}""")
    assert page.evaluate("panel.app===null")
    page.evaluate("document.body.append(panel)")
    page.wait_for_function("panel.ready && panel.app")
    assert page.evaluate("doc().querySelectorAll('#drawerToggle').length===1")
    assert not issues, issues
    print("Sidebar dashboard passed")
    b.close()
