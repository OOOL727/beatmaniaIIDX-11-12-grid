import functools
import csv
import http.server
import io
import json
import mimetypes
import os
from pathlib import Path
import struct
import threading
import unittest
from urllib.parse import parse_qs, unquote, urlsplit

from playwright.sync_api import sync_playwright
import yaml


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = "https://oool727.github.io/beatmaniaIIDX-11-12-grid/"
MARKER = "PRIVATE_SCORE_MARKER_714"
CSV = (
    "タイトル,HYPER 難易度,HYPER クリアタイプ,HYPER ミスカウント,"
    "ANOTHER 難易度,ANOTHER クリアタイプ,ANOTHER ミスカウント\n"
    + MARKER + ",12,HARD CLEAR,27,12,CLEAR,31"
)
SCORE_KEYS = ["lampgrid.csv", "lampgrid.at", "lampgrid.snap", "lampgrid.opt"]
ASSETS = {
    "/", "/index.html", "/sw.js", "/manifest.webmanifest", "/demo.js", "/social-preview.png",
    "/icon-180.png", "/icon-192.png", "/icon-512.png", "/icon-512-maskable.png",
}

def score_csv(charts):
    buffer=io.StringIO()
    writer=csv.writer(buffer,lineterminator="\n")
    names=["HYPER","ANOTHER","LEGGENDARIA"]
    writer.writerow(["タイトル",*[name+" "+field for name in names for field in ["難易度","クリアタイプ","ミスカウント"]]])
    for title,chart,level,lamp,bp in charts:
        row=[title]+[""]*9
        slot=["H","A","L"].index(chart)*3+1
        row[slot:slot+3]=[level,lamp,bp]
        writer.writerow(row)
    return buffer.getvalue()


class AssetHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if unquote(urlsplit(self.path).path) not in ASSETS:
            self.send_error(404)
            return
        super().do_GET()

    def log_message(self, *_):
        pass


class AssetServer(http.server.ThreadingHTTPServer):
    request_queue_size = 32


class GrowthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = AssetServer(
            ("127.0.0.1", 0), functools.partial(AssetHandler, directory=str(ROOT))
        )
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}/"
        cls.playwright = sync_playwright().start()
        chrome = os.environ.get(
            "LAMPGRID_BROWSER_PATH", r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        )
        options = {"executable_path": chrome} if Path(chrome).is_file() else {}
        cls.browser = cls.playwright.chromium.launch(**options)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join()

    def setUp(self):
        self.contexts, self.errors, self.remote = [], [], []

    def tearDown(self):
        for context in self.contexts:
            context.close()
        self.assertEqual(self.errors, [], "Application JavaScript errors")

    def page(self, seed=None, query="", mobile=False, service_worker=False, public_origin=False):
        context = self.browser.new_context(
            service_workers="allow" if service_worker else "block",
            viewport={"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900},
        )
        self.contexts.append(context)
        if seed:
            context.add_init_script(
                "(() => {const values=" + json.dumps(seed)
                + "; for(const [k,v] of Object.entries(values))"
                + " if(localStorage.getItem(k)===null) localStorage.setItem(k,v);})();"
            )
        base = PUBLIC if public_origin else self.base

        def route(request_route):
            request = request_route.request
            if request.url.startswith(base):
                if public_origin:
                    path = "/" + unquote(urlsplit(request.url).path[len(urlsplit(base).path):])
                    if path not in ASSETS:
                        request_route.fulfill(status=404)
                    else:
                        file = ROOT / (path.lstrip("/") or "index.html")
                        request_route.fulfill(
                            content_type=mimetypes.guess_type(str(file))[0] or "application/octet-stream",
                            body=file.read_bytes(),
                        )
                else:
                    request_route.continue_()
            else:
                self.remote.append(request.url)
                request_route.abort()

        context.route("**/*", route)
        page = context.new_page()
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.goto(base + query, wait_until="domcontentloaded")
        page.wait_for_function("typeof enterDemo==='function' && window.LampGridDemo")
        return page

    def storage(self, page):
        return page.evaluate(
            "(keys)=>Object.fromEntries(keys.map(k=>[k,localStorage.getItem(k)]))", SCORE_KEYS
        )

    def test_no_analytics_with_legacy_consent_on_public_origin(self):
        page = self.page(
            public_origin=True,
            seed={"lampgrid.analyticsConsent.v1": "granted"},
            query="?utm_source=x&utm_campaign=" + MARKER + "#" + MARKER,
        )
        page.locator("#demoStart").click()
        page.locator("#q").fill(MARKER)
        page.locator(".tab[data-lv='10']").click()
        page.locator(".tab[data-mode='hard']").click()
        page.evaluate("render(); render()")
        self.assertTrue(page.evaluate(
            "typeof window.gtag==='undefined' && typeof window.dataLayer==='undefined'"
            " && typeof window.LampGridAnalytics==='undefined'"
        ))
        self.assertEqual(page.locator("[data-analytics-choice], #analyticsChoice").count(), 0)
        self.assertEqual(page.locator("script[src*='analytics']").count(), 0)
        self.assertEqual(page.context.cookies(), [])
        self.assertEqual(self.remote, [])

    def test_demo_preserves_all_real_storage_and_view_state(self):
        page = self.page()
        page.evaluate("(csv)=>start(csv)", CSV)
        page.locator(".tab[data-lv='10']").click()
        page.locator(".tab[data-mode='hard']").click()
        page.locator("#q").fill("ORIGINAL_SEARCH")
        page.locator("#names").check()
        before = self.storage(page)
        original = page.evaluate(
            "()=>({score:JSON.stringify(SCORE),lv:LV,mode:MODE,q:q.value,open:[...OPEN]})"
        )
        page.locator("#demoAgain").click()
        self.assertIn("架空", page.locator("#loadedat").inner_text())
        self.assertTrue(page.evaluate("DIFFTEXT===null"))
        for level in ["9", "10", "11", "12"]:
            page.locator(f".tab[data-lv='{level}']").click()
            if level != "9":
                for mode in ["hard", "normal"]:
                    page.locator(f".tab[data-mode='{mode}']").click()
                    self.assertGreater(page.evaluate("rowsFor(LV).length"), 0)
            if level == "10":
                for author in ["胡椒", "NASK"]:
                    page.locator("#source10Button").click()
                    page.locator("#source10Menu button").filter(has_text=author).click()
        page.locator("#onlyun").check()
        page.locator("#scrweak").check()
        page.locator("#q").fill(MARKER)
        page.evaluate("OPEN.add('test-tier'); saveOpt()")
        self.assertEqual(self.storage(page), before)
        page.locator("#clear").click()
        self.assertEqual(self.storage(page), before)
        restored = page.evaluate(
            "()=>({score:JSON.stringify(SCORE),lv:LV,mode:MODE,q:q.value,open:[...OPEN]})"
        )
        self.assertEqual(restored, original)
        self.assertEqual(self.remote, [])

    def test_demo_has_level_and_tier_dependent_lamps_for_a_level_11_player(self):
        page=self.page()
        before=self.storage(page)
        page.locator("#demoStart").click()
        self.assertIn("☆11適正",page.locator("#loadedat").inner_text())
        self.assertEqual(page.evaluate("LV"),"11")
        result=page.evaluate("""()=>{
          const stats={};
          const rates=rows=>({
            count:rows.length,
            clear:rows.filter(r=>r.rank>=2).length/rows.length,
            hard:rows.filter(r=>r.rank>=5).length/rows.length,
            unplayed:rows.filter(r=>r.rank===0).length/rows.length,
            failed:rows.filter(r=>r.rank===1).length/rows.length
          });
          for(const lv of [9,10,11,12]){
            const rows=Object.values(SCORE).filter(r=>r.lv===lv);
            const failed=rows.filter(r=>r.rank===1);
            const bands=skillBandsFor(lv);
            const split=Math.ceil(bands.length/2);
            const reference=skillRowsFor(lv);
            stats[lv]={
              ...rates(rows),
              failedBp:failed.reduce((sum,r)=>sum+r.bp,0)/failed.length,
              easier:rates(reference.filter(r=>bands.indexOf(r.tier)>=0 && bands.indexOf(r.tier)<split)),
              harder:rates(reference.filter(r=>bands.indexOf(r.tier)>=split))
            };
          }
          const tables=[KOSHO9,TABLES.t10,KOSHO10,TABLES.t11,TABLES.t12];
          const expected=new Set(tables.flatMap(table=>table.map(row=>keyOf(row[2]).join('|'))));
          return {
            stats,proper:calculateSkillRating().proper,
            expected:expected.size,actual:Object.keys(SCORE).length,
            bpValid:Object.values(SCORE).every(r=>r.rank===0?r.bp===null:
              r.rank===7?r.bp===0:Number.isFinite(r.bp)&&r.bp>0)
          };
        }""")
        stats=result["stats"]
        self.assertEqual(result["proper"],11,json.dumps(result,ensure_ascii=False))
        self.assertEqual(result["actual"],result["expected"])
        self.assertTrue(result["bpValid"])
        self.assertGreater(stats["9"]["clear"],0.75)
        self.assertGreater(stats["10"]["clear"],0.55)
        self.assertGreater(stats["10"]["clear"],stats["11"]["clear"]+0.2)
        self.assertGreater(stats["11"]["clear"],stats["12"]["clear"]+0.15)
        self.assertLess(stats["12"]["clear"],0.2)
        for easier,harder in [("9","10"),("10","11"),("11","12")]:
            self.assertGreater(stats[easier]["hard"],stats[harder]["hard"])
            self.assertLess(stats[easier]["unplayed"],stats[harder]["unplayed"])
            self.assertLess(stats[easier]["failedBp"],stats[harder]["failedBp"])
        for lv in ["9","10","11","12"]:
            self.assertGreater(stats[lv]["unplayed"],0)
            self.assertGreater(stats[lv]["failed"],0)
            self.assertGreater(stats[lv]["easier"]["clear"],stats[lv]["harder"]["clear"])
            self.assertGreater(stats[lv]["easier"]["hard"],stats[lv]["harder"]["hard"])
        sample=page.evaluate("JSON.stringify(SCORE)")
        self.assertEqual(self.storage(page),before)
        page.locator("#demoExit").click()
        page.locator("#demoStart").click()
        self.assertEqual(page.evaluate("JSON.stringify(SCORE)"),sample)
        self.assertEqual(self.storage(page),before)
        self.assertEqual(self.remote,[])

    def test_manual_import_failure_and_restore_stay_local(self):
        page = self.page()
        page.locator("#demoStart").click()
        page.locator("#f2").set_input_files({
            "name": MARKER + ".csv", "mimeType": "text/csv", "buffer": CSV.encode("utf-8"),
        })
        page.wait_for_function("!IS_DEMO && Object.keys(SCORE).length===2")
        page.locator("#q").fill(MARKER)
        page.locator("#topaste2").click()
        page.locator("#pastearea").fill(MARKER + "_RAW_ERROR")
        page.locator("#doPaste").click()
        self.assertIn(MARKER, page.locator("#err").inner_text())
        page.locator("#pastearea").fill("")
        page.locator("#doPaste").click()
        self.assertIn("空", page.locator("#err").inner_text())
        page.locator("#pastearea").fill(CSV)
        page.locator("#doPaste").click()
        page.evaluate("()=>{File.prototype.text=()=>Promise.reject(new Error('" + MARKER + "'));}")
        page.locator("#f2").set_input_files({
            "name": MARKER + "_unreadable.csv", "mimeType": "text/csv", "buffer": b"synthetic",
        })
        page.wait_for_function("err.textContent.includes('ファイルを読み込めません')")
        self.assertEqual(page.evaluate("(key)=>localStorage.getItem(key)", SCORE_KEYS[0]), CSV)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("Object.keys(SCORE).length===2")
        self.assertTrue(page.locator("#app").is_visible())
        self.assertEqual(self.remote, [])
        self.assertEqual(page.context.cookies(), [])

    def test_import_counts_bp_improvements_independently_and_saves_baseline(self):
        previous = [
            ("BP only", "H", 12, "HARD CLEAR", 27),
            ("BP only", "A", 12, "CLEAR", 10),
            ("Both", "A", 12, "CLEAR", 31),
            ("Same", "A", 12, "CLEAR", 12),
            ("Worse", "A", 12, "CLEAR", 20),
            ("Missing before", "A", 12, "CLEAR", ""),
            ("Missing now", "A", 12, "CLEAR", 15),
            ("Zero", "A", 12, "FULLCOMBO CLEAR", 0),
        ]
        current = [
            ("BP only", "H", 12, "HARD CLEAR", 20),
            ("BP only", "A", 12, "CLEAR", 9),
            ("Both", "A", 12, "HARD CLEAR", 0),
            ("Same", "A", 12, "CLEAR", 12),
            ("Worse", "A", 12, "CLEAR", 21),
            ("Missing before", "A", 12, "CLEAR", 5),
            ("Missing now", "A", 12, "CLEAR", "---"),
            ("Zero", "A", 12, "FULLCOMBO CLEAR", 0),
            ("New", "A", 12, "HARD CLEAR", 0),
        ]
        page = self.page(mobile=True)
        page.locator("#f").set_input_files({
            "name": "previous.csv", "mimeType": "text/csv",
            "buffer": score_csv(previous).encode("utf-8"),
        })
        page.wait_for_function("Object.keys(SCORE).length===8")
        self.assertEqual(page.locator("#diff").inner_text(), "")
        page.locator("#topaste2").click()
        page.locator("#pastearea").fill(score_csv(current))
        page.locator("#doPaste").click()
        self.assertEqual(page.evaluate("DIFFTEXT"), {
            "count": 1, "byLamp": {"HARD": 1}, "bpCount": 3,
        })
        self.assertIn("HARD に上がった譜面 … 1", page.locator("#diff").inner_text())
        self.assertIn("BPが減った譜面 … 3", page.locator("#diff").inner_text())
        snapshot = json.loads(self.storage(page)["lampgrid.snap"])
        self.assertEqual(snapshot["both|A"], {"rank": 5, "bp": 0})
        self.assertEqual(snapshot["missingnow|A"]["bp"], None)
        page.locator("#unlistedCharts summary").click()
        for title, text in [
            ("Both", "31 → 0"), ("Worse", "20 → 21"),
            ("Same", "12"), ("Missing before", "5"), ("Missing now", "—"), ("New", "0"),
        ]:
            row = page.locator("#unlistedRows tr").filter(has=page.get_by_text(title, exact=True))
            self.assertEqual(row.locator("td").last.inner_text(), text)
        bp_rows = page.locator("#unlistedRows tr").filter(has=page.get_by_text("BP only", exact=True))
        self.assertEqual(bp_rows.locator(".bp-improved").all_text_contents(), ["27 → 20", "10 → 9"])
        self.assertEqual(page.locator("#unlistedRows .bp-worsened").inner_text(), "20 → 21")
        page.locator("#demoAgain").click()
        self.assertEqual(page.locator("#diff").inner_text(), "")
        self.assertEqual(page.locator(".bp-change").count(), 0)
        page.locator("#demoExit").click()
        self.assertIn("BPが減った譜面 … 3", page.locator("#diff").inner_text())
        self.assertEqual(bp_rows.locator(".bp-improved").all_text_contents(), ["27 → 20", "10 → 9"])
        page.reload(wait_until="domcontentloaded")
        page.evaluate("(csv)=>start(csv)", score_csv(current))
        self.assertIn("ランプの更新はありませんでした。", page.locator("#diff").inner_text())
        self.assertIn("BPが減った譜面 … 0", page.locator("#diff").inner_text())
        self.assertEqual(page.locator(".bp-change").count(), 0)
        self.assertEqual(self.remote, [])

    def test_chart_bp_changes_use_colors_in_details_and_next_targets(self):
        page = self.page(mobile=True)
        charts = page.evaluate("""()=>TABLES.t12.slice(0,7).map(r=>({
          title:r[2],csvTitle:r[2].replace(/\\((H|L)\\)\\s*$/,''),chart:keyOf(r[2])[1]
        }))""")
        before = [27, 20, 12, "", 15, 0]
        after = [0, 21, 12, 5, "", 0, 4]
        previous = score_csv([
            (r["csvTitle"], r["chart"], 12, "FAILED", bp) for r, bp in zip(charts, before)
        ])
        current = score_csv([
            (r["csvTitle"], r["chart"], 12, "FAILED", bp) for r, bp in zip(charts, after)
        ])
        page.evaluate("(csv)=>start(csv)", previous)
        self.assertEqual(page.locator(".bp-change").count(), 0)
        page.evaluate("(csv)=>start(csv)", current)
        page.evaluate("()=>{OPEN=new Set(rowsFor('12').map(r=>r.tier));render();}")
        expected = ["27 → 0", "20 → 21", "12", "5", "—", "0", "4"]
        for chart, text in zip(charts, expected):
            row = page.locator("#tiers .detail tbody tr").filter(
                has=page.get_by_text(chart["title"], exact=True)
            )
            self.assertEqual(row.locator("td.bp").inner_text(), text)
            next_row = page.locator("#next tr").filter(
                has=page.get_by_text(chart["title"], exact=True)
            )
            if text == "—":
                self.assertEqual(next_row.count(), 0)
            else:
                self.assertEqual(next_row.locator("td").last.inner_text(), text)
        for container in ["#tiers .detail", "#next"]:
            for selector, color, label in [
                (".bp-improved", "rgb(67, 224, 125)", "BP 27から0に減少"),
                (".bp-worsened", "rgb(255, 95, 112)", "BP 20から21に増加"),
            ]:
                change = page.locator(container + " " + selector)
                self.assertEqual(change.count(), 1)
                self.assertEqual(change.evaluate("(el)=>getComputedStyle(el).color"), color)
                self.assertEqual(change.get_attribute("aria-label"), label)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
        self.assertEqual(self.remote, [])

    def test_bp_only_import_compares_legacy_snapshot_using_saved_csv(self):
        previous = score_csv([
            ("Legacy", "H", 12, "HARD CLEAR", 27),
            ("Legacy", "A", 12, "CLEAR", 31),
        ])
        page = self.page(seed={
            "lampgrid.csv": previous,
            "lampgrid.snap": json.dumps({"legacy|H": 5, "legacy|A": 4}),
        })
        page.locator("#f2").set_input_files({
            "name": "updated.csv", "mimeType": "text/csv",
            "buffer": score_csv([
                ("Legacy", "H", 12, "HARD CLEAR", 0),
                ("Legacy", "A", 12, "CLEAR", 31),
            ]).encode("utf-8"),
        })
        page.wait_for_function("DIFFTEXT && DIFFTEXT.bpCount===1")
        self.assertEqual(page.evaluate("DIFFTEXT"), {
            "count": 0, "byLamp": {}, "bpCount": 1,
        })
        self.assertIn("ランプの更新はありませんでした。", page.locator("#diff").inner_text())
        self.assertIn("BPが減った譜面 … 1", page.locator("#diff").inner_text())
        page.locator("#unlistedCharts summary").click()
        self.assertEqual(page.locator("#unlistedRows .bp-improved").inner_text(), "27 → 0")
        self.assertEqual(json.loads(self.storage(page)["lampgrid.snap"])["legacy|H"], {
            "rank": 5, "bp": 0,
        })
        page = self.page(seed={"lampgrid.snap": '{"legacy|H":4}'})
        page.evaluate("(csv)=>start(csv)", previous)
        self.assertEqual(page.evaluate("DIFFTEXT"), {
            "count": 1, "byLamp": {"HARD": 1}, "bpCount": 0,
        })
        self.assertEqual(self.remote, [])

    def test_failed_import_during_demo_can_exit_without_changing_data(self):
        page = self.page(seed={
            "lampgrid.csv": CSV, "lampgrid.at": "1700000000000",
            "lampgrid.snap": '{"preserve":5}', "lampgrid.opt": '{"lv":"11","mode":"hard"}',
        })
        before = self.storage(page)
        page.locator("#demoAgain").click()
        page.locator("#topaste2").click()
        page.locator("#pastearea").fill(MARKER)
        page.locator("#doPaste").click()
        self.assertTrue(page.evaluate("IS_DEMO"))
        self.assertEqual(self.storage(page), before)
        page.locator("#demoExit").click()
        self.assertEqual(page.evaluate("LV"), "11")
        self.assertEqual(self.storage(page), before)

    def test_real_score_deletion_requires_confirmation_and_clears_snapshot(self):
        page = self.page()
        page.evaluate("(csv)=>start(csv)", CSV)
        page.evaluate("saveOpt()")
        before = self.storage(page)
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.locator("#clear").click()
        self.assertEqual(self.storage(page), before)
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.locator("#clear").click()
        self.assertEqual(self.storage(page), {
            "lampgrid.csv": None, "lampgrid.at": None, "lampgrid.snap": None,
            "lampgrid.opt": before["lampgrid.opt"],
        })
        self.assertTrue(page.locator("#intro").is_visible())

    def test_mobile_privacy_feedback_and_share_without_tracking(self):
        page = self.page(mobile=True)
        page.locator("footer [data-open-privacy]").click()
        self.assertIn("アクセス解析・広告タグは組み込んでいません", page.locator("#privacyDialog").inner_text())
        self.assertEqual(page.locator("#privacyDialog button").count(), 1)
        page.keyboard.press("Escape")
        page.locator("[data-open-feedback='header']").click()
        self.assertIn("公開", page.locator("#feedbackDialog").inner_text())
        page.keyboard.press("Escape")
        page.locator("#demoStart").click()
        page.locator("[data-open-feedback='toolbar']").click()
        for kind, filename in [
            ("bug", "bug_report.yml"), ("feature", "feature_request.yml"), ("feedback", "feedback.yml")
        ]:
            link = page.locator(f"[data-feedback-kind='{kind}']")
            parsed = urlsplit(link.get_attribute("href"))
            self.assertEqual(parsed.netloc, "github.com")
            self.assertEqual(parse_qs(parsed.query), {"template": [filename]})
            form = yaml.safe_load((ROOT / ".github" / "ISSUE_TEMPLATE" / filename).read_text(encoding="utf-8"))
            self.assertNotIn("labels", form)
            self.assertIn("公開", form["body"][0]["attributes"]["value"])
        page.keyboard.press("Escape")
        page.locator("#demoExit").click()
        page.evaluate("(csv)=>start(csv)", CSV)
        page.locator("#q").fill(MARKER)
        share = urlsplit(page.locator("a[href^='https://x.com/intent/post']").get_attribute("href"))
        self.assertEqual(parse_qs(share.query)["url"], [PUBLIC])
        self.assertIn("#IIDX",parse_qs(share.query)["text"][0])
        self.assertIn("#LAMPGRID",parse_qs(share.query)["text"][0])
        self.assertNotIn(MARKER, share.query)
        self.assertEqual(self.remote, [])
        self.assertEqual(page.context.cookies(), [])

    def test_offline_cache_excludes_removed_scripts_and_preserves_other_apps(self):
        page = self.page(service_worker=True)
        page.evaluate("()=>navigator.serviceWorker.ready")
        page.wait_for_function("navigator.serviceWorker.controller")
        page.evaluate("()=>caches.open('another-app-v1').then(c=>c.put('/unrelated',new Response('keep')))")
        cached = page.evaluate(
            "()=>caches.open('lampgrid-v30').then(c=>c.keys()).then(rs=>rs.map(r=>r.url))"
        )
        self.assertTrue(any(url.endswith("/demo.js") for url in cached))
        self.assertTrue(all(url.startswith(self.base) and "analytics" not in url for url in cached))
        self.assertEqual(self.remote, [])
        page.context.set_offline(True)
        page.reload(wait_until="domcontentloaded")
        page.locator("#demoStart").click()
        page.locator(".tab[data-lv='10']").click()
        page.locator(".tab[data-mode='hard']").click()
        self.assertEqual(page.evaluate("rowsFor(LV).length"), 1018)
        self.assertTrue(page.evaluate("()=>caches.has('another-app-v1')"))
        results = page.evaluate("""async ()=>{
          const failed=[];
          for(const url of ['analytics.js','analytics-config.js','https://www.googletagmanager.com/gtag/js?id=G-TEST123']){
            try {const response=await fetch(url); failed.push(!response.ok);}
            catch {failed.push(true);}
          }
          return failed;
        }""")
        self.assertEqual(results, [True, True, True])
        page.context.set_offline(False)

    def test_preview_metadata_and_image(self):
        page = self.page()
        self.assertEqual(page.locator("meta[property='og:image']").get_attribute("content"), PUBLIC + "social-preview.png")
        self.assertEqual(page.locator("meta[name='twitter:card']").get_attribute("content"), "summary_large_image")
        image = page.request.get(self.base + "social-preview.png")
        self.assertTrue(image.ok)
        body = image.body()
        self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", body[16:24]), (1200, 630))

    def test_mobile_update_revalidates_cached_html_and_preserves_saved_data(self):
        state={"updated":False}
        html=(ROOT/"index.html").read_text(encoding="utf-8")
        worker=(ROOT/"sw.js").read_text(encoding="utf-8")
        previous_worker="""
          self.addEventListener('install',()=>self.skipWaiting());
          self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
          self.addEventListener('fetch',e=>{
            if(e.request.method==='GET') e.respondWith(fetch(e.request));
          });
        """

        class ReleaseHandler(AssetHandler):
            def do_GET(handler):
                path=urlsplit(handler.path).path
                if path in ["/","/index.html"]:
                    release="new" if state["updated"] else "old"
                    body=html.replace("<body>",f'<body data-release="{release}">',1)
                    content_type="text/html; charset=utf-8"
                elif path=="/sw.js":
                    body=worker if state["updated"] else previous_worker
                    content_type="application/javascript"
                else:
                    super().do_GET()
                    return
                payload=body.encode("utf-8")
                handler.send_response(200)
                handler.send_header("Content-Type",content_type)
                handler.send_header("Content-Length",str(len(payload)))
                handler.send_header("Cache-Control","no-cache" if path=="/sw.js" else "max-age=3600")
                handler.end_headers()
                handler.wfile.write(payload)

        server=AssetServer(("127.0.0.1",0),functools.partial(ReleaseHandler,directory=str(ROOT)))
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        context=self.browser.new_context(viewport={"width":390,"height":844})
        self.contexts.append(context)
        try:
            page=context.new_page()
            page.on("pageerror",lambda error:self.errors.append(str(error)))
            navigations=[]
            page.on("framenavigated",lambda frame:navigations.append(frame.url) if frame==page.main_frame else None)
            page.goto(f"http://127.0.0.1:{server.server_port}/index.html",wait_until="domcontentloaded")
            page.wait_for_function("navigator.serviceWorker.controller")
            page.evaluate("(text)=>start(text)",CSV)
            before=self.storage(page)
            self.assertEqual(len(navigations),1,"First worker install must not reload the app")
            page.evaluate("()=>caches.open('another-app-v1').then(c=>c.put('/unrelated',new Response('keep')))")
            page.evaluate("()=>fetch('index.html').then(r=>r.text())")
            state["updated"]=True
            cached=page.evaluate("()=>fetch('index.html').then(r=>r.text())")
            self.assertIn('data-release="old"',cached,"Fixture must reproduce a fresh-but-stale HTTP entry")
            page.evaluate("()=>{navigator.serviceWorker.getRegistration().then(r=>r.update());}")
            page.wait_for_function("document.body.dataset.release==='new'",timeout=15000)
            self.assertEqual(self.storage(page),before)
            self.assertEqual(len(navigations),2,"Worker upgrade must reload exactly once")
            self.assertTrue(page.evaluate("()=>caches.has('another-app-v1')"))
            context.set_offline(True)
            page.reload(wait_until="domcontentloaded")
            self.assertEqual(page.locator("body").get_attribute("data-release"),"new")
            self.assertEqual(self.storage(page),before)
        finally:
            context.close()
            self.contexts.remove(context)
            server.shutdown()
            server.server_close()
            thread.join()

    def test_unlisted_distinguishes_source_chart_and_unrated_rows(self):
        page=self.page()
        entries=page.evaluate("""()=>{
          const naskKeys=new Set(TABLES.t10.map(r=>keyOf(r[2]).join('|')));
          const koshoOnly=KOSHO10.find(r=>!naskKeys.has(keyOf(r[2]).join('|')));
          const blank=TABLES.t10.find(r=>r[0]&&!r[1]);
          const unrated=TABLES.t10.find(r=>r[1]==='未定');
          const another=TABLES.t10.find(r=>keyOf(r[2])[1]==='A'&&!naskKeys.has(keyOf(r[2])[0]+'|H'));
          return [koshoOnly,blank,unrated,another].map(r=>({
            title:r[2].replace(/\\((H|L)\\)\\s*$/,''),chart:keyOf(r[2])[1]
          }));
        }""")
        charts=[(entry["title"],entry["chart"],10,"EX HARD CLEAR",12) for entry in entries]
        charts.extend([
            (entries[-1]["title"],"H",10,"FAILED",70),
            ("__TEST_UNKNOWN","A",10,"NO PLAY",""),
            ("__TEST_UNKNOWN","L",11,"CLEAR",10),
        ])
        page.evaluate("(text)=>start(text)",score_csv(charts))
        page.locator(".tab[data-lv='10']").click()
        page.locator("#unlistedCharts summary").click()
        self.assertEqual(page.locator("#unlistedRows tr").count(),3)
        rows=page.locator("#unlistedRows").inner_text()
        self.assertIn(entries[0]["title"],rows)
        self.assertIn("__TEST_UNKNOWN",rows)
        self.assertNotIn(entries[1]["title"],rows)
        self.assertNotIn(entries[2]["title"],rows)
        for mode in ["hard","normal"]:
            page.locator(f".tab[data-mode='{mode}']").click()
            self.assertEqual(page.locator("#unlistedRows tr").count(),3)
        chart=entries[-1]
        self.assertEqual(page.evaluate("(title)=>rowsFor('10').find(r=>r.title===title).rank",chart["title"]),6)
        page.locator("#source10Button").click()
        page.locator("#source10Menu button").filter(has_text="胡椒").click()
        self.assertNotIn(entries[0]["title"],page.locator("#unlistedRows").inner_text())
        page.locator(".tab[data-lv='11']").click()
        self.assertEqual(page.locator("#unlistedCount").inner_text(),"1")
        self.assertIn("__TEST_UNKNOWN",page.locator("#unlistedRows").inner_text())

    def test_unlisted_safe_text_filters_pagination_and_unchanged_metrics(self):
        page=self.page(mobile=True)
        base=page.evaluate("""()=>LampGridDemo.createCsv([
          {level:9,table:KOSHO9},{level:10,table:TABLES.t10},
          {level:10,table:KOSHO10},{level:11,table:TABLES.t11},{level:12,table:TABLES.t12}
        ],keyOf,skillBandsFor)""")
        page.evaluate("(text)=>start(text)",base)
        before=page.evaluate("""()=>({
          sum:sum.innerHTML,dist:dist.innerHTML,verdict:verdict.innerHTML,
          reco:reco.innerHTML,next:next.innerHTML,rating:calculateSkillRating().rating
        })""")
        unsafe='<img src=x onerror="window.__csvExecuted=true">'
        charts=[(f"__TEST_EXTRA_{i:02}","A",12,"NO PLAY" if i%2 else "CLEAR",i) for i in range(30)]
        charts.append((unsafe,"L",12,"HARD CLEAR",0))
        extra=score_csv(charts).split("\n",1)[1]
        page.evaluate("(text)=>start(text)",base+"\n"+extra)
        after=page.evaluate("""()=>({
          sum:sum.innerHTML,dist:dist.innerHTML,verdict:verdict.innerHTML,
          reco:reco.innerHTML,next:next.innerHTML,rating:calculateSkillRating().rating
        })""")
        self.assertEqual(after,before)
        self.assertEqual(page.locator("#unlistedGrid .cell").count(),31)
        self.assertFalse(page.locator("#unlistedMore button").is_visible())
        page.locator("#names").check()
        self.assertEqual(page.locator("#unlistedGrid .cell.wide").count(),31)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),390)
        page.locator("#unlistedCharts summary").click()
        self.assertEqual(page.locator("#unlistedRows tr").count(),25)
        page.locator("#unlistedMore button").click()
        self.assertEqual(page.locator("#unlistedRows tr").count(),31)
        self.assertEqual(page.locator("#unlistedGrid .cell").count(),31)
        self.assertIn(unsafe,page.locator("#unlistedRows").inner_text())
        self.assertEqual(page.locator("#unlistedRows img").count(),0)
        self.assertEqual(page.locator("#unlistedGrid img").count(),0)
        self.assertTrue(page.evaluate("typeof window.__csvExecuted==='undefined'"))
        page.locator("#q").fill("__TEST_EXTRA_")
        page.wait_for_function("unlistedStatus.textContent.includes('一致 30譜面')")
        self.assertEqual(page.locator("#unlistedRows tr").count(),25)
        self.assertEqual(page.locator("#unlistedGrid .cell").count(),30)
        page.locator("#onlyun").check()
        self.assertEqual(page.locator("#unlistedRows tr").count(),15)
        self.assertEqual(page.locator("#unlistedGrid .cell").count(),15)
        page.evaluate("LIMIT_UNLISTED=50; unlistedCharts.open=true")
        saved=self.storage(page)
        page.locator("#demoAgain").click()
        page.locator(".tab[data-lv='10']").click()
        page.locator("#demoExit").click()
        self.assertTrue(page.evaluate("LIMIT_UNLISTED===50 && unlistedCharts.open"))
        self.assertEqual(self.storage(page),saved)
        self.assertEqual(self.remote,[])

    def test_unlisted_lamp_grid_matches_table_on_mobile(self):
        page=self.page(mobile=True)
        fixture=page.evaluate("""()=>({
          known:TABLES.t12.slice(0,8).map(r=>({
            title:r[2].replace(/\\((H|L)\\)\\s*$/,''),chart:keyOf(r[2])[1]
          })),
          lamps:Array.from({length:8},(_,rank)=>Object.keys(ORD).find(lamp=>ORD[lamp]===rank))
        })""")
        charts=[]
        for rank,lamp in enumerate(fixture["lamps"]):
            known=fixture["known"][rank]
            charts.append((known["title"],known["chart"],12,lamp,rank))
            charts.append((f"__UNLISTED_{rank}",["H","A","L"][rank%3],12,lamp,rank))
        unsafe='<img src=x onerror="window.__tileExecuted=true">'+"X"*150
        charts.append((unsafe,"L",12,fixture["lamps"][5],3))
        page.evaluate("(text)=>start(text)",score_csv(charts))
        self.assertTrue(page.locator("#unlistedGrid").is_visible())
        self.assertFalse(page.evaluate("unlistedCharts.open"))
        self.assertEqual(page.locator("#unlistedGrid .cell").count(),9)
        style="el=>{const s=getComputedStyle(el);return [s.backgroundColor,s.backgroundImage];}"
        for rank in range(8):
            tile=page.locator(f"#unlistedGrid .cell.L{rank}").first
            known=page.locator(f"#tiers .cell.L{rank}").first
            self.assertEqual(tile.evaluate(style),known.evaluate(style))
        page.locator("#names").check()
        self.assertEqual(page.locator("#unlistedGrid .cell.wide").count(),9)
        for rank in range(8):
            self.assertIn(f"__UNLISTED_{rank} ({['H','A','L'][rank%3]})",page.locator("#unlistedGrid").inner_text())
        self.assertIn(unsafe,page.locator("#unlistedGrid").inner_text())
        self.assertEqual(page.locator("#unlistedGrid img").count(),0)
        self.assertTrue(page.evaluate("typeof window.__tileExecuted==='undefined'"))
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),390)
        page.locator("#unlistedCharts summary").click()
        self.assertEqual(page.locator("#unlistedRows .lampcell i").count(),9)
        page.locator("#onlyun").check()
        self.assertEqual(page.locator("#unlistedGrid .cell").count(),2)
        self.assertEqual(page.locator("#unlistedRows tr").count(),2)
        page.locator("#q").fill("__UNLISTED_0")
        page.wait_for_function("document.querySelectorAll('#unlistedGrid .cell').length===1")
        self.assertIn("__UNLISTED_0",page.locator("#unlistedRows").inner_text())
        self.assertEqual(self.remote,[])

    def rating_fixture(self,page,counts,ranks=None):
        return page.evaluate("""({counts,ranks})=>{
          const fixture={};
          for(const [lv,count] of Object.entries(counts)){
            fixture[lv]=Array.from({length:count},(_,i)=>({
              tier:'F',title:'Fixture '+lv+' '+i+(i%3===0?'(H)':i%3===1?'(L)':''),
              rank:ranks?.[lv]?.[i]??7,bp:null
            }));
          }
          skillBandsFor=()=>['F','E','D','C','B','B+','A','A+'];
          skillRowsFor=lv=>fixture[lv]||[];
          const result=calculateSkillRating();
          document.getElementById('overallSkill').innerHTML=ratingBreakdownHtml(result);
          return result;
        }""",{"counts":counts,"ranks":ranks})

    def test_rating_model_uses_all_played_charts(self):
        page=self.page()
        page.locator("#demoStart").click()
        # 全レベル・全プレー済み譜面が対象。成功譜面だけの平均ではない。
        result=self.rating_fixture(page,{12:45,11:20,10:8,9:10})
        self.assertEqual((result["rating"],result["count"],result["se"]),(1212,83,20))
        self.assertEqual(result["proper"],12)
        page.locator("#ratingBreakdown summary").click()
        self.assertEqual(page.locator("[data-rating-role='levels'] tbody tr").count(),4)
        self.assertIn("画面で選択中の出典",page.locator("#ratingBreakdown").inner_text())
        self.assertIn("潜在実力",page.locator("#ratingBreakdown").inner_text())
        # FAILEDも情報として使う: 同じ譜面数でも失敗が多いほどRatingは下がる。
        failed=self.rating_fixture(page,{12:45},{12:[1]*45})
        cleared=self.rating_fixture(page,{12:45},{12:[2]*45})
        self.assertLess(failed["rating"],cleared["rating"])
        self.assertEqual(failed["count"],45)

    def test_rating_model_sparse_and_unjudged(self):
        page=self.page()
        # 少数データでも推定するが、不確実さ（±）が大きくなる。
        result=self.rating_fixture(page,{12:1,11:3,10:3},{12:[2],11:[7,2,2],10:[7,2,2]})
        self.assertEqual((result["rating"],result["count"],result["se"]),(1053,7,30))
        result=self.rating_fixture(page,{9:1},{9:[2]})
        self.assertEqual(result["rating"],454)
        self.assertGreaterEqual(result["se"],50)
        # FAILEDのみでも未判定にはせず、低めの推定＋大きな±を出す。
        result=self.rating_fixture(page,{9:1},{9:[1]})
        self.assertEqual(result["rating"],300)
        self.assertGreaterEqual(result["se"],50)
        # プレー済みが無ければ未判定。
        result=self.rating_fixture(page,{})
        self.assertIsNone(result["rating"])
        self.assertIn("未判定",page.locator("#ratingBreakdown").text_content())

    def test_rating_basis_is_independent_of_selected_table(self):
        page=self.page(mobile=True)
        page.locator("#demoStart").click()
        before=page.evaluate("calculateSkillRating()")
        gauge_before=page.locator(".rating-gauge").inner_html()
        for source in ["kosho","nask"]:
            for mode in ["normal","hard"]:
                page.evaluate("({source,mode})=>{LV='10';SOURCE10=source;MODE=mode;render()}",{"source":source,"mode":mode})
                self.assertEqual(page.evaluate("calculateSkillRating()"),before)
                self.assertEqual(page.locator(".rating-gauge").inner_html(),gauge_before)
        page.locator("#ratingBreakdown summary").click()
        page.locator("#unlistedCharts summary").click()
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),390)

    def test_rating_gauge_shows_progress_for_every_supported_level(self):
        page=self.page(mobile=True)
        page.locator("#demoStart").click()
        for lv in [9,10,11,12]:
            expected=page.evaluate("lv=>ratingBase(lv,skillBandsFor(lv)[0])+50",lv)
            page.evaluate("""({lv,rating})=>{
              overallSkill.innerHTML=skillCardHtml(
                {rating,theta:rating,se:15,count:100,proper:lv});
            }""",{"lv":lv,"rating":expected})
            self.assertEqual(page.locator(".skill-zone").count(),3)
            self.assertGreater(page.locator(".skill-prob-row").count(),0)
            self.assertEqual(page.locator(".skill-card-rating").inner_text(),str(expected))
            self.assertIn("±15",page.locator(".skill-card-sub").inner_text())
            self.assertEqual(page.locator(".rating-level-map").count(),1)
            self.assertEqual(page.locator(".rating-level-map").get_attribute("data-rating-level"),str(lv))
            gauge=page.locator(".rating-level-map [role='meter']")
            self.assertEqual(gauge.get_attribute("aria-valuenow"),str(expected))
            self.assertIn("±15pt",gauge.get_attribute("aria-valuetext"))
            definitions=page.evaluate("(lv)=>ratingBandsFor(lv)",lv)
            active=definitions[2]["tier"]
            self.assertEqual(page.locator(".rating-level-map .band.active").inner_text(),active.replace("地力",""))
            self.assertEqual(page.locator(".skill-card-rank").inner_text(),f"☆{lv} {active}相当")
            self.assertEqual(page.locator(".rating-level-map .band").all_text_contents(),[b["tier"].replace("地力","") for b in definitions])
            minimum=int(gauge.get_attribute("aria-valuemin"))
            maximum=int(gauge.get_attribute("aria-valuemax"))
            position=page.locator(".rating-level-map .final").evaluate("(el)=>parseFloat(el.style.left)")
            self.assertAlmostEqual(position,(expected-minimum)/(maximum-minimum)*100,places=3)
            widths=gauge.locator(".rating-gauge-seg").evaluate_all("(els)=>els.map(el=>el.getBoundingClientRect().width)")
            endpoints=[b["min"] for b in definitions]+[maximum]
            for i,width in enumerate(widths):
                self.assertAlmostEqual(width/sum(widths),(endpoints[i+1]-endpoints[i])/(maximum-minimum),places=2)
            page.locator(".rating-band-breakdown summary").click()
            for definition in definitions:
                self.assertIn(f'{definition["tier"]}：{definition["min"]}～',page.locator(".rating-band-breakdown").inner_text())
            self.assertIn("現在地θ",page.locator(".rating-gauge-note").inner_text())
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),390)
        self.assertEqual(self.remote,[])

    def test_rating_gauge_boundaries_and_high_rating_keep_correct_positions(self):
        page=self.page(mobile=True)
        page.locator("#demoStart").click()
        # 適正☆とRatingの数値帯が異なる場合だけ2つのMapを表示する。
        for final,proper,levels in [(599,9,[9]),(600,9,[9,10]),(799,10,[10]),
                                     (800,10,[10,11]),(950,11,[11]),(999,11,[11]),
                                     (1000,11,[11,12])]:
            page.evaluate("""({rating,proper})=>{
              overallSkill.innerHTML=ratingGaugeHtml({rating,se:15,count:100,proper});
            }""",{"rating":final,"proper":proper})
            self.assertEqual(page.locator(".rating-level-map").evaluate_all("(els)=>els.map(el=>Number(el.dataset.ratingLevel))"),levels)
            for lv in levels:
                gauge=page.locator(f".rating-level-map[data-rating-level='{lv}'] [role='meter']")
                minimum=int(gauge.get_attribute("aria-valuemin"))
                maximum=int(gauge.get_attribute("aria-valuemax"))
                final_position=gauge.locator(".final").evaluate("(el)=>parseFloat(el.style.left)")
                self.assertAlmostEqual(final_position,(max(minimum,min(maximum,final))-minimum)/(maximum-minimum)*100,places=3)
                self.assertIn(f"{final}pt",gauge.get_attribute("aria-valuetext"))
                self.assertIn("±15pt",gauge.get_attribute("aria-valuetext"))
            self.assertEqual(page.locator(".rating-level-map .band.active").count(),1)
            if len(levels)==2:
                self.assertIn("範囲外",page.locator(".rating-gauge").inner_text())
        page.evaluate("""()=>{overallSkill.innerHTML=skillCardHtml(
          {rating:990,theta:990,se:15,count:100,proper:11},true
        );}""")
        self.assertEqual(page.locator(".rating-level-map").evaluate_all("(els)=>els.map(el=>Number(el.dataset.ratingLevel))"),[11,12])
        self.assertIn("適正圏",page.locator(".skill-zone.proper").inner_text())
        self.assertIn("☆11",page.locator(".skill-zone.proper").inner_text())
        for rating in [1250,1450,1600]:
            page.evaluate("""rating=>{
              overallSkill.innerHTML=ratingGaugeHtml({rating,se:15,count:100,proper:12});
            }""",rating)
            self.assertEqual(page.locator(".rating-level-map").count(),1)
            self.assertEqual(page.locator(".rating-level-map").get_attribute("data-rating-level"),"12")
            top=page.evaluate("skillBandsFor(12).slice(-1)[0]")
            self.assertEqual(page.locator(".rating-level-map .band.active").inner_text(),top.replace("地力",""))
            self.assertIn(top+"以上",page.locator(".rating-gauge").inner_text())
            gauge=page.locator(".rating-level-map [role='meter']")
            minimum=int(gauge.get_attribute("aria-valuemin"))
            maximum=int(gauge.get_attribute("aria-valuemax"))
            self.assertGreaterEqual(maximum,rating)
            self.assertAlmostEqual(gauge.locator(".final").evaluate("(el)=>parseFloat(el.style.left)"),(rating-minimum)/(maximum-minimum)*100,places=3)
            self.assertIn(f"{rating}pt",gauge.get_attribute("aria-valuetext"))
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),390)
        page.evaluate("overallSkill.innerHTML=ratingGaugeHtml({rating:null})")
        self.assertEqual(page.locator(".rating-gauge").count(),0)

    def test_band_average_bp_shows_only_at_40_percent_played(self):
        page=self.page()
        # 境界: 10譜面中3譜面プレー(30%)は非表示、4譜面(40%)で表示。
        # BP未記録のプレー済み譜面は平均の分母に入れない。
        result=page.evaluate("""()=>{
          const row=(rank,bp)=>({rank,bp});
          const below=bandAvgBp([row(4,10),row(5,20),row(1,30),
            ...Array.from({length:7},()=>row(0,null))]);
          const at=bandAvgBp([row(4,10),row(5,20),row(1,null),row(7,0),
            ...Array.from({length:6},()=>row(0,null))]);
          const noBp=bandAvgBp([row(4,null),row(5,null),row(4,null),row(5,null),
            ...Array.from({length:6},()=>row(0,null))]);
          return {below, at, noBp, empty:bandAvgBp([])};
        }""")
        self.assertIsNone(result["below"])
        self.assertEqual(result["at"]["played"],4)
        self.assertEqual(result["at"]["total"],10)
        self.assertEqual(result["at"]["bpCount"],3)
        self.assertAlmostEqual(result["at"]["avg"],10.0)
        self.assertIsNone(result["noBp"])
        self.assertIsNone(result["empty"])
        # 未プレーのみの実データでは帯見出しに調整平均BPが出ない。
        page.evaluate("(csv)=>start(csv)", score_csv([
            ("BP only","A",12,"NO PLAY",""),
        ]))
        page.locator(".tab[data-lv='12']").click()
        self.assertEqual(page.locator(".tierbp").count(),0)
        # サンプル(☆11適正)では40%以上プレーした帯に調整平均BPが出る。
        page.locator("#demoAgain").click()
        self.assertGreater(page.locator(".tierbp").count(),0)
        self.assertRegex(page.locator(".tierbp").first.inner_text(), r"^調整平均BP \d+\.\d$")

    def test_band_bp_trimmed_mean_reduces_outlier_impact(self):
        page=self.page()
        # 調整平均BP: 上下10%除外（floor(n*0.1)件ずつ）。9件以下は除外なし。
        result=page.evaluate("""()=>{
          const stat=vals=>bandBpStat(vals.map(bp=>({rank:4,bp})));
          const seq=n=>Array.from({length:n},(_,i)=>i+1);
          return {
            n1:stat([42]),
            n9:stat(seq(9)),          // 除外0件
            n10:stat(seq(10)),        // 上下1件除外 -> 2..9
            n19:stat(seq(19)),        // 上下1件除外 -> 2..18
            n20:stat(seq(20)),        // 上下2件除外 -> 3..18
            n100:stat(seq(100)),      // 上下10件除外 -> 11..90
            outlier:stat([...Array(18).fill(50),0,1000]),
            same:stat(Array(20).fill(77)),
            zeros:stat([0,0,...Array(16).fill(60),300,300]),
            detail:bandBpDetail(stat([...Array(18).fill(50),0,1000])),
            detailSmall:bandBpDetail(stat([10,20,30])),
          };
        }""")
        self.assertAlmostEqual(result["n1"]["avg"],42.0)
        self.assertEqual(result["n1"]["trimmed"],0)
        self.assertAlmostEqual(result["n9"]["avg"],5.0)
        self.assertEqual(result["n9"]["trimmed"],0)
        self.assertAlmostEqual(result["n10"]["avg"],5.5)
        self.assertEqual(result["n10"]["trimmed"],1)
        self.assertEqual(result["n10"]["usedCount"],8)
        self.assertAlmostEqual(result["n19"]["avg"],10.0)
        self.assertEqual(result["n19"]["trimmed"],1)
        self.assertAlmostEqual(result["n20"]["avg"],10.5)
        self.assertEqual(result["n20"]["trimmed"],2)
        self.assertAlmostEqual(result["n100"]["avg"],50.5)
        self.assertEqual(result["n100"]["trimmed"],10)
        # 外れ値(0と1000)が除外され、単純平均より安定する。
        self.assertAlmostEqual(result["outlier"]["avg"],50.0)
        self.assertAlmostEqual(result["outlier"]["plainAvg"],95.0)
        self.assertAlmostEqual(result["same"]["avg"],77.0)
        self.assertAlmostEqual(result["zeros"]["avg"],60.0)
        self.assertIn("単純平均 95.0",result["detail"])
        self.assertIn("上下各2件除外",result["detail"])
        self.assertIn("除外なし",result["detailSmall"])

    def test_band_average_bp_chart(self):
        page=self.page()
        # 軸は易→難、未定は除外。40%未満は参考値、BP記録なしは欠測で線をつながない。
        result=page.evaluate("""()=>{
          const band=(tier,played,total,bp)=>[
            ...Array.from({length:played},()=>({tier,rank:4,bp})),
            ...Array.from({length:total-played},()=>({tier,rank:0,bp:null}))];
          const all=[
            ...band("未定",10,10,999),
            ...band("地力F",10,10,10),
            ...band("個人差E",3,10,20),
            ...band("地力E",0,10,null),
            ...band("地力D",4,10,40),
            ...band("地力C",10,10,90),
          ];
          const series=bandBpSeries(all);
          renderBpChart(all);
          const box=document.getElementById("bpchart");
          return {
            tiers:series.map(s=>s.tier),
            reliable:series.map(s=>s.reliable),
            missing:series.map(s=>s.avg===null),
            solid:box.querySelectorAll(".bp-line:not(.ref)").length,
            dashed:box.querySelectorAll(".bp-line.ref").length,
            dots:box.querySelectorAll(".bp-dot").length,
            summary:box.querySelector(".bpchart-summary").textContent,
            note:box.querySelector(".bpchart-note").textContent,
          };
        }""")
        self.assertEqual(result["tiers"],["地力F","個人差E","地力E","地力D","地力C"])
        self.assertEqual(result["reliable"],[True,False,False,True,True])
        self.assertEqual(result["missing"],[False,False,True,False,False])
        # 実線は地力D→地力Cのみ、破線は地力F→個人差Eのみ。欠測の地力E前後はつながない。
        self.assertEqual(result["solid"],1)
        self.assertEqual(result["dashed"],1)
        self.assertEqual(result["dots"],4)
        self.assertIn("+80.0",result["summary"])
        self.assertIn("地力D→地力C",result["summary"])
        # スコア未読込では適正を判定できないため、全帯判定である旨が出る。
        self.assertIn("適正を判定できないため全帯で判定",result["summary"])
        self.assertIn("未定",result["note"])
        # BP記録が無ければ空状態の案内を出す。
        page.evaluate("""()=>{
          renderBpChart([{tier:"地力F",rank:0,bp:null}]);
        }""")
        self.assertIn("BP記録のあるプレー済み譜面がまだありません",
                      page.locator("#bpchart .bpchart-empty").inner_text())
        # サンプルではグラフと点が描かれ、横スクロールはグラフ枠の中に収まる。
        page.locator("#demoStart").click()
        self.assertGreater(page.locator("#bpchart .bp-dot").count(),0)
        self.assertLessEqual(
            page.evaluate("document.querySelector('.bpchart-wrap').clientWidth"),
            page.evaluate("document.getElementById('bpchart').clientWidth")+1)

    def test_band_average_bp_chart_all_levels(self):
        page=self.page()
        # 全難易度表示: ☆9→☆12を通しで並べ、レベル境界とレベル付きラベルを出す。
        page.locator("#demoStart").click()
        page.locator(".tab[data-bpscope='all']").click()
        result=page.evaluate("""()=>{
          const box=document.getElementById("bpchart");
          const series=bandBpSeriesAll();
          return {
            scope:BP_CHART_SCOPE,
            lvs:[...new Set(series.map(s=>s.lv))],
            labels:series.map(s=>s.label),
            hasUndecided:series.some(s=>s.tier==="未定"),
            boundaries:box.querySelectorAll(".bp-boundary").length,
            lvLabels:[...box.querySelectorAll(".bp-lv")].map(e=>e.textContent),
            tableLvRows:box.querySelectorAll(".bp-lvrow").length,
            summary:box.querySelector(".bpchart-summary").textContent,
            note:box.querySelector(".bpchart-note").textContent,
          };
        }""")
        self.assertEqual(result["scope"],"all")
        self.assertEqual(result["lvs"],["9","10","11","12"])
        self.assertTrue(result["labels"][0].startswith("☆9 "))
        self.assertTrue(result["labels"][-1].startswith("☆12 "))
        self.assertFalse(result["hasUndecided"])
        self.assertEqual(result["boundaries"],3)
        self.assertEqual(result["lvLabels"],["☆9","☆10","☆11","☆12"])
        self.assertEqual(result["tableLvRows"],4)
        self.assertIn("レベル境界",result["note"])
        # 表示中レベルへ戻すと境界線は消える。
        page.locator(".tab[data-bpscope='level']").click()
        self.assertEqual(page.locator("#bpchart .bp-boundary").count(),0)
        # レベルをまたぐ区間が最大のときはサマリーにその旨が出る。
        # ☆11上位～☆12下位の境界層（☆11は全帯A-EASY以上、☆12はFAILEDのみ）
        # では判定範囲がレベル境界をまたぎ、☆11→☆12の跳ねが選ばれる。
        summary=page.evaluate("""()=>{
          const keep={SCORE,LV,MODE,SOURCE10,BP_CHART_SCOPE};
          SCORE={};
          for(const lv of ["9","10","11","12"]){
            rowsFor(lv, lv==="9"?"normal":MODE).forEach(r=>{
              if(r.tier==="未定") return;
              SCORE[r.key]=lv==="12" ? {rank:1,bp:130}
                : {rank:4,bp:lv==="9"?10:lv==="10"?15:20};
            });
          }
          BP_CHART_SCOPE="all";
          renderBpChart(rowsFor(LV));
          const text=document.querySelector("#bpchart .bpchart-summary").textContent;
          ({SCORE,LV,MODE,SOURCE10,BP_CHART_SCOPE}=keep);
          renderBpChart(rowsFor(LV));
          return text;
        }""")
        self.assertIn("適正付近",summary)
        self.assertIn("レベルまたぎ",summary)

    def test_band_bp_summary_judges_around_proper_level(self):
        page=self.page()
        # 適正よりはるかに下（☆9）に「適当にやった」高いBPの山があっても、
        # サマリー判定は適正圏中心付近の帯だけで行い、山に引っ張られない。
        # ランプはデモ（☆11適正想定）のまま、BPだけを上書きする。
        page.locator("#demoStart").click()
        result=page.evaluate("""()=>{
          const keep={SCORE,LV,MODE,SOURCE10,BP_CHART_SCOPE};
          SCORE=JSON.parse(JSON.stringify(SCORE));
          const bp9={"B+":91,"A":75,"A+":34,"超個人差":161};
          for(const lv of ["9","10","11"]){
            const rows=rowsFor(lv, lv==="9"?"normal":MODE);
            const order=BP_CHART_ORDER[lv==="10"?"10nask":lv];
            rows.forEach(r=>{
              if(r.tier==="未定" || r.rank===0) return;
              const bp=lv==="9" ? (bp9[r.tier] ?? 90)
                : lv==="10" ? (r.tier==="難度0" ? 5 : 30)
                : 60+Math.max(0,order.indexOf(r.tier))*5;
              SCORE[r.key].bp=bp;
            });
          }
          BP_CHART_SCOPE="all";
          renderBpChart(rowsFor(LV));
          const box=document.getElementById("bpchart");
          const out={
            summary:box.querySelector(".bpchart-summary").textContent,
            note:box.querySelector(".bpchart-note").textContent,
            rangeRects:box.querySelectorAll(".bp-range").length,
            rangeLabel:box.querySelector(".bp-range-label")?.textContent,
            // 山自体はグラフに残る（データを隠さない）。
            hasPeak:[...box.querySelectorAll(".bp-val")]
              .some(e=>e.textContent==="161.0"),
          };
          ({SCORE,LV,MODE,SOURCE10,BP_CHART_SCOPE}=keep);
          renderBpChart(rowsFor(LV));
          return out;
        }""")
        self.assertIn("適正付近",result["summary"])
        self.assertIn("☆11 地力S付近",result["summary"])
        self.assertNotIn("☆9",result["summary"])
        self.assertNotIn("161",result["summary"])
        self.assertEqual(result["rangeRects"],1)
        self.assertEqual(result["rangeLabel"],"判定範囲")
        self.assertIn("判定範囲",result["note"])
        self.assertTrue(result["hasPeak"])

    def test_skill_model_probabilities_and_aeasy_only_player(self):
        page=self.page()
        # 予測確率の定義: θはA-EASYが50%出る難度。ゾーンは安定圏ノマゲ45%以上／適正圏A-EASY45%以上／挑戦圏A-EASY20%以上。
        result=page.evaluate("""()=>{
          const probs={
            aeAtTheta:skillProb(1100,1100,2),
            aeOneBandBelow:skillProb(1100,1075,2),
            normalStable:skillProb(1100,1050,4),
          };
          const diffs={
            aux:skillDifficulty(12,'個人差C'),
            excluded:skillDifficulty(12,'超個人差'),
            fMinus:skillDifficulty(10,'F-'),
          };
          // A-EASY中心: ランプはFAILED/A-EASYのみで、NORMAL記録は無い。
          // それでも安定がノマゲ予測から出て、順序が崩れないこと。
          const spec={'地力F':[40,35],'地力E':[38,50],'地力D':[34,70],
                      '地力C':[28,95],'地力B':[20,140],'地力B+':[12,190],'地力A':[5,260]};
          const rows12=[];
          for(const [tier,[clears,bp]] of Object.entries(spec)){
            for(let i=0;i<40;i++)
              rows12.push({tier,title:tier+i,rank:i<clears?2:1,bp:bp+(i%5)*4});
          }
          const rows11=[];
          for(const tier of ['地力F','地力E','地力D']){
            for(let i=0;i<40;i++)
              rows11.push({tier,title:'11'+tier+i,rank:2,bp:30+(i%5)*3});
          }
          const keep=skillRowsFor;
          skillRowsFor=lv=>lv===12?rows12:lv===11?rows11:[];
          const est=estimateSkillModel();
          skillRowsFor=keep;
          return {probs,diffs,rating:est.rating,
                  thetaLamp:est.thetaLamp,bpShift:est.bpShift,
                  proper:est.proper,challenge:est.challenge,stable:est.stable,
                  zones:{stable:skillZoneLabel(est.zones.stable,true),
                         proper:skillZoneLabel(est.zones.proper),
                         challenge:skillZoneLabel(est.zones.challenge)},
                  anchor:est.anchor,bandProbs:est.bandProbs};
        }""")
        self.assertAlmostEqual(result["probs"]["aeAtTheta"],0.5)
        self.assertAlmostEqual(result["probs"]["aeOneBandBelow"],0.697,places=3)
        self.assertAlmostEqual(result["probs"]["normalStable"],0.5)
        self.assertEqual(result["diffs"]["aux"],{"d":1075,"weight":0.5})
        self.assertIsNone(result["diffs"]["excluded"])
        self.assertEqual(result["diffs"]["fMinus"],{"d":575,"weight":0.5})
        # EASY以上は正の証拠のみで、未到達を反証にしない。
        # BP典型値も記録ランプで条件付けるため、A-EASY中心でも
        # θが系統的に押し下げられない。Ratingはθそのもの。
        self.assertEqual(result["rating"],1110)
        self.assertEqual((result["proper"]["tier"],result["challenge"]["tier"],
                          result["stable"]["tier"]),("地力B","地力A","地力D"))
        self.assertEqual(result["zones"],{
            "stable":"〜☆12 地力D","proper":"☆12 地力C〜地力B",
            "challenge":"☆12 地力B+〜地力A"})
        self.assertEqual(result["anchor"]["tier"],"地力B")
        self.assertTrue(any(
            b["tier"]=="地力B" and b["zone"]=="proper"
            for b in result["bandProbs"]))
        # 内訳診断: ランプのみθとBP影響が出る。
        self.assertIsNotNone(result["thetaLamp"])
        self.assertAlmostEqual(result["bpShift"],9,delta=3)
        self.assertGreaterEqual(result["stable"]["normalProb"],0.45)

    def test_skill_model_robust_to_casual_low_level_records(self):
        page=self.page()
        # 適正よりはるかに下（☆9・☆10）の適当プレー記録
        # （BP90〜160、10% FAILED）を大量に足しても、
        # Ratingとゾーン上端がほぼ動かないこと。
        # 旧モデルではRatingが1109→1048、適正が地力D→地力Fまで落ちた。
        result=page.evaluate("""()=>{
          const spec={'地力F':[40,35],'地力E':[38,50],'地力D':[34,70],
                      '地力C':[28,95],'地力B':[20,140],'地力B+':[12,190],'地力A':[5,260]};
          const rows12=[];
          for(const [tier,[clears,bp]] of Object.entries(spec)){
            for(let i=0;i<40;i++)
              rows12.push({tier,title:tier+i,rank:i<clears?2:1,bp:bp+(i%5)*4});
          }
          const rows11=[];
          for(const tier of ['地力F','地力E','地力D']){
            for(let i=0;i<40;i++)
              rows11.push({tier,title:'11'+tier+i,rank:2,bp:30+(i%5)*3});
          }
          const run=rows=>{
            const keep=skillRowsFor;
            skillRowsFor=lv=>rows[lv]||[];
            const est=estimateSkillModel();
            skillRowsFor=keep;
            return {rating:est.rating,proper:est.proper,challenge:est.challenge,
                    stable:est.stable};
          };
          const before=run({11:rows11,12:rows12});
          const rows={9:[],10:[],11:rows11,12:rows12};
          for(const lv of [9,10]) for(const tier of skillBandsFor(lv))
            for(let i=0;i<60;i++)
              rows[lv].push({tier,title:'c'+lv+tier+i,
                             rank:i%10===0?1:2,bp:90+(i%8)*10});
          const after=run(rows);
          return {before,after};
        }""")
        self.assertEqual(result["before"]["rating"],1110)
        self.assertLessEqual(
            abs(result["after"]["rating"]-result["before"]["rating"]),5)
        for key in ("proper","challenge","stable"):
            self.assertEqual(
                (result["after"][key]["lv"],result["after"][key]["tier"]),
                (result["before"][key]["lv"],result["before"][key]["tier"]))

    def test_skill_model_bp_conditioned_on_lamp(self):
        page=self.page()
        # A-EASY中心でBPが系統的に嵩む（典型の1.5倍）記録でも、
        # 適正圏から地力Bが外れないこと。
        result=page.evaluate("""()=>{
          const spec={'地力F':[40,35],'地力E':[38,50],'地力D':[34,70],
                      '地力C':[28,95],'地力B':[20,140],'地力B+':[12,190],'地力A':[5,260]};
          const run=bpMul=>{
            const rows12=[],rows11=[];
            for(const [tier,[clears,bp]] of Object.entries(spec)){
              for(let i=0;i<40;i++)
                rows12.push({tier,title:tier+i,rank:i<clears?2:1,
                             bp:Math.round((bp+(i%5)*4)*bpMul)});
            }
            for(const tier of ['地力F','地力E','地力D']){
              for(let i=0;i<40;i++)
                rows11.push({tier,title:'11'+tier+i,rank:2,
                             bp:Math.round((30+(i%5)*3)*bpMul)});
            }
            const keep=skillRowsFor;
            skillRowsFor=lv=>lv===12?rows12:lv===11?rows11:[];
            const est=estimateSkillModel();
            skillRowsFor=keep;
            return {rating:est.rating,proper:est.proper,challenge:est.challenge,
                    stable:est.stable,bpShift:est.bpShift};
          };
          return {base:run(1),inflated:run(1.5)};
        }""")
        inflated=result["inflated"]
        self.assertEqual(inflated["rating"],1097)
        self.assertEqual((inflated["proper"]["tier"],inflated["challenge"]["tier"],
                          inflated["stable"]["tier"]),("地力B","地力B+","地力D"))
        # BP嵩みでもRatingの落ち幅は1帯（25pt）未満に収まる。
        self.assertLessEqual(result["base"]["rating"]-inflated["rating"],15)

    def test_skill_metrics_stay_close_for_sparse_hard_records(self):
        page=self.page()
        # ユーザー型: 未プレーが多いが適正付近の実績がある。
        # 安定はノマゲ予測から出て、適正から離れすぎないこと。
        result=page.evaluate("""()=>{
          const keep={SCORE,LV,MODE,SOURCE10};
          SCORE={};
          const spec={
            9:{'*':[.7,[[7,.3,0],[6,.4,8],[5,.3,20]]]},
            10:{'*':[.75,[[6,.35,10],[5,.45,25],[4,.2,45]]]},
            11:{'*':[.7,[[6,.25,15],[5,.45,35],[4,.3,60]]]},
            12:{'地力F':[.8,[[5,.45,30],[4,.4,45],[3,.15,70]]],
                '地力E':[.45,[[5,.35,35],[4,.4,40],[3,.15,70],[1,.1,120]]],
                '地力D':[.5,[[5,.3,40],[4,.4,60],[3,.15,90],[1,.15,140]]],
                '地力C':[.7,[[5,.2,55],[4,.45,85],[3,.2,120],[1,.15,180]]],
                '地力B':[.65,[[5,.1,70],[4,.4,130],[3,.3,170],[1,.2,230]]],
                '地力B+':[.6,[[4,.25,160],[3,.3,200],[1,.45,300]]],
                '*':[.45,[[3,.2,230],[1,.8,380]]]},
          };
          for(const lv of [9,10,11,12]){
            const byTier={};
            rowsFor(lv,lv===9?'normal':'normal').forEach(r=>{
              (byTier[r.tier]=byTier[r.tier]||[]).push(r);});
            for(const [tier,rows] of Object.entries(byTier)){
              const s=spec[lv][tier]||spec[lv]['*'];
              if(!s) continue;
              const nPlayed=Math.round(rows.length*s[0]);
              let acc=0; const cum=s[1].map(([rank,frac,bp])=>[acc+=frac,rank,bp]);
              rows.forEach((r,i)=>{
                if(i>=nPlayed){SCORE[r.key]={rank:0,bp:null,lv};return;}
                const u=(i+.5)/Math.max(1,nPlayed);
                const hit=cum.find(c=>u<=c[0])||cum[cum.length-1];
                SCORE[r.key]={rank:hit[1],bp:hit[2],lv};
              });
            }
          }
          renderOverallSkill();
          const box=document.getElementById('overallSkill');
          const out={
            metrics:[...box.querySelectorAll('.skill-zone-value')]
              .map(e=>e.textContent),
            notes:[...box.querySelectorAll('.skill-zone-note')]
              .map(e=>e.textContent),
            probRows:box.querySelectorAll('.skill-prob-row').length,
            rating:calculateSkillRating().rating,
            anchor:properSkillInfo()?.anchorTier,
          };
          ({SCORE,LV,MODE,SOURCE10}=keep);
          return out;
        }""")
        # ゾーンは安定圏・適正圏・挑戦圏の順に範囲で表示される。
        self.assertEqual(result["metrics"],
            ["〜☆12 地力C","☆12 地力B〜地力B+","☆12 地力A〜地力A+"])
        self.assertTrue(any(n.startswith("ノマゲ予測") for n in result["notes"]))
        self.assertGreater(result["probRows"],0)
        self.assertEqual(result["anchor"],"地力B+")

    def test_ai_summary_export_copy_and_download(self):
        page=self.page()
        # 合成データでAI相談用サマリーが生成でき、容量が貼れる程度に
        # 収まり、コピーとダウンロードの両方が動くこと。
        result=page.evaluate("""()=>{
          const keep={SCORE,LV,MODE,SOURCE10};
          SCORE={};
          for(const lv of [9,10,11,12]){
            exportBasisRows(lv).forEach((r,i)=>{
              const played=i%10<7;
              SCORE[r.key]={rank:played?(i%5===0?1:i%5===1?2:i%5===2?3:4):0,
                            bp:played?40+(i%9)*17:null,lv};
            });
          }
          renderOverallSkill();
          const text=aiSummaryText(new Date(2026,11,13,0,50));
          const out={
            bytes:new TextEncoder().encode(text).length,
            lines:text.split('\n').length,
            head:text.split('\n').slice(0,3),
            hasSections:['## 現在地','## レベル×帯の集計','### ☆12',
              '## 譜面傾向・属性（☆11・☆12、適正付近）',
              '## 代表実績（高難度クリア上位）'].every(h=>text.includes(h)),
            copyEnabled:!document.getElementById('aiCopyBtn').disabled,
            downloadEnabled:!document.getElementById('aiDownloadBtn').disabled,
            note:document.querySelector('.ai-export-note')?.textContent||'',
          };
          window.__aiCopied=null;
          Object.defineProperty(navigator,'clipboard',{configurable:true,
            value:{writeText:async t=>{window.__aiCopied=t;}}});
          document.getElementById('aiCopyBtn').click();
          return out;
        }""")
        page.wait_for_function("window.__aiCopied && window.__aiCopied.length>0")
        copied=page.evaluate("window.__aiCopied")
        self.assertTrue(result["hasSections"])
        self.assertLess(result["bytes"],20000)
        self.assertGreater(result["bytes"],2000)
        self.assertIn("beatmania IIDX 成績サマリー",result["head"][0])
        self.assertIn("Skill Rating",copied)
        self.assertTrue(result["copyEnabled"] and result["downloadEnabled"])
        self.assertIn("外部送信はしません",result["note"])
        with page.expect_download() as download_info:
            page.click("#aiDownloadBtn")
        download=download_info.value
        self.assertRegex(download.suggested_filename,
                         r"^lamp-grid-summary-\d{8}\.md$")
        content=pathlib.Path(download.path()).read_text(encoding="utf-8")
        self.assertIn("## レベル×帯の集計",content)
        # プレー済みが無い場合はボタンが無効で、生成もnull。
        empty=page.evaluate("""()=>{
          SCORE={};
          const noData=aiSummaryText();
          SCORE={'x|A':{rank:0,bp:null,lv:12}};
          renderOverallSkill();
          return {noData,
                  copyDisabled:document.getElementById('aiCopyBtn')?.disabled,
                  downloadDisabled:document.getElementById('aiDownloadBtn')?.disabled};
        }""")
        self.assertIsNone(empty["noData"])
        self.assertTrue(empty["copyDisabled"] and empty["downloadDisabled"])



if __name__ == "__main__":
    unittest.main()
