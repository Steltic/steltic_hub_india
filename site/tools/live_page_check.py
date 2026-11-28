#!/usr/bin/env python3
"""live_page_check.py -- open the live India page in a headless browser and check it (handoff section 5, step 8).

    python site/tools/live_page_check.py [--url https://stelticai.com/india.html] [--expect 24,15,24] [--shot out.png]

Prints the page errors and failed requests (none expected), the number of entries in each example list (hot-rolled,
cold-formed, nonlinear: --expect gives the counts the publish should show) and the nonlinear table rows marked
"under review" or with a lower bound. Needs Playwright (pip install playwright; playwright install chromium).
Exit code 1 when a page error, a failed request or a count mismatch is found.
"""
import argparse
import asyncio
import sys


async def check_design_routes(pg):
    """Exercise both catalogues, the actual iframe source and the historical link for every option."""
    return await pg.evaluate("""async () => {
      const families = ['hr', 'cfs', 'nl'];
      const [hr, cfs, nl] = await Promise.all(families.map(async family => {
        const response = await fetch('solutions_india/' + family + '/index.json');
        if (!response.ok) throw Error(family + ' index returned ' + response.status);
        const data = await response.json();
        return data.examples;
      }));
      const byId = new Map(nl.map(row => [row.id, row.viewer]));
      const pick = document.querySelector('#vwrPick');
      const open = document.querySelector('#vwrOpen');
      const archive = document.querySelector('#vwrArchive');
      const failures = [];
      if (!pick || !open || !archive) return ['missing current design selector or archive controls'];
      if (pick.options.length !== hr.length + cfs.length) failures.push('model selector count');
      const absolute = (family, path) => new URL('solutions_india/' + family + '/' + path, location.href).href;
      const initial = pick.value;
      const defaultModel = hr.find(row => row.id === 'IN_Ex12_SMF_3levels_Zplan_school_Chandigarh') || hr[0];
      if (defaultModel && open.href !== absolute('hr', defaultModel.viewer)) failures.push('default current design');
      let position = 0;
      for (const [family, rows] of [['hr', hr], ['cfs', cfs]]) {
        const select = document.querySelector('#exSelect_' + family);
        const report = document.querySelector('#exReport_' + family);
        const viewer = document.querySelector('#exViewer_' + family);
        const originalChoice = select.value;
        for (const [index, row] of rows.entries()) {
          pick.value = String(position++);
          pick.dispatchEvent(new Event('change'));
          const physical = absolute(family, row.viewer);
          const frame = document.querySelector('#vwrStage iframe');
          if (open.href !== physical || !frame || frame.src !== physical) failures.push(row.id + ': current viewer');
          const prior = family === 'hr' && byId.get(row.id);
          if (prior ? archive.hidden || archive.href !== absolute('nl', prior) : !archive.hidden) {
            failures.push(row.id + ': earlier study link');
          }
          select.value = String(index);
          select.dispatchEvent(new Event('change'));
          if (report.href !== absolute(family, row.report) || viewer.href !== physical) failures.push(row.id + ': product card');
        }
        select.value = originalChoice;
        select.dispatchEvent(new Event('change'));
      }
      pick.value = initial;
      pick.dispatchEvent(new Event('change'));
      return failures;
    }""")


async def run(url, expect, shot, designs=False, chromium=None):
    from playwright.async_api import async_playwright
    bad_count = False
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=chromium)
        pg = await b.new_page(viewport={"width": 1300, "height": 900})
        errs, bad = [], []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("response", lambda r: bad.append((r.status, r.url)) if r.status >= 400 else None)
        await pg.goto(url, wait_until="networkidle", timeout=90000)
        await pg.wait_for_timeout(2500)
        print("page errors:", errs[:5])
        print("failed requests:", bad[:8])
        counts = await pg.evaluate("""['hr','cfs','nl'].map(key=>document.getElementById('exSelect_'+key).options.length-1)""")
        print("example lists (entries):", counts)
        if expect and counts[:len(expect)] != expect:
            print("COUNT MISMATCH: expected", expect)
            bad_count = True
        rows = await pg.evaluate("[...document.querySelectorAll('#nlTable tbody tr')].map(r=>r.innerText.replace(/\\s+/g,' '))")
        print("nonlinear rows:", len(rows), "with >=:", sum("≥" in r for r in rows),
              "under review:", sum("under review" in r for r in rows))
        if designs:
            await pg.locator("#vwr").scroll_into_view_if_needed()
            await pg.locator("#vwrStage iframe").wait_for(state="attached", timeout=30000)
            failures = await check_design_routes(pg)
            print("current and earlier design routing failures:", failures)
            bad_count = bad_count or bool(failures)
        if shot:
            await pg.screenshot(path=shot, full_page=False)
        await b.close()
    return 1 if (errs or bad or bad_count) else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default="https://stelticai.com/india.html")
    ap.add_argument("--expect", default="", help="entries of the hot-rolled, cold-formed and nonlinear lists, e.g. 24,15,24")
    ap.add_argument("--shot", default="", help="save a screenshot here")
    ap.add_argument("--designs", action="store_true", help="exercise every current design, its report link and its earlier study link")
    ap.add_argument("--chromium", help="path to a locally installed Chromium browser")
    a = ap.parse_args()
    expect = [int(x) for x in a.expect.split(",") if x.strip()]
    return asyncio.run(run(a.url, expect, a.shot, a.designs, a.chromium))


if __name__ == "__main__":
    sys.exit(main())
