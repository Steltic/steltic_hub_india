# site/ — the build of the Steltic India pages of stelticai.com

One command builds, from the gold outputs of the repos, everything a publish of `india.html` and `solutions_india/`
needs: the upload zip, the rollback zip (the live copy of every file the upload replaces) and the upload
instructions. It replaces the October 2026 scripts that lived outside every repo (`build_hr_wave2.py`,
`patch_india2.py`, `build_nl2.sh`, `package2.sh`, `package2b.sh`), with their paths as inputs.

```
python site/build_site.py build --config site/publishes/2026-10_third_wave.json [--self-contained] [--out <folder>]
python site/build_site.py verify --manifest <out>/MANIFEST.json           # after the upload
python site/build_site.py scan <out>/public_html                         # the public-text scan alone
python site/build_site.py compare --base <gold snapshot> --new <gold jobs> --hr-engine <steltic_india/steel_engine>
```

## Inputs (the publish config, `site/publishes/*.json`)

| key | what |
|---|---|
| `live.mirror`, `live.url` | the live site: a local copy of `public_html` and/or the site itself. It gives the base page, the three `index.json` (titles, order, links) and the rollback copies. With `--offline` the site is never read. |
| `page.base`, `page.patches` | the page to patch (default: the live `india.html`) and the exact-match patch files applied to it in order (`site/patches/`); an entry `{path, when_hr_ids / when_cfs_ids / when_nl_ids}` is applied only when the build publishes those ids |
| `hr.jobs`, `hr.titles`, `hr.meta_notes`, `hr.system_names`, `hr.extra` | the hot-rolled gold job folders, the titles files (`{path, optional: true}` for one that may not exist yet), a note added to a meta line, the lateral-system words the site uses (`{"SMRF": "SMF"}`), new examples not on the site yet (`{id, title, after, optional}`; optional: left out, with a NOTE, until its gold job folder has a package) |
| `cfs.publish` | the cold-formed publish folder steltic_CFS_india builds (`index.json` and one folder per example) |
| `nl.runs`, `nl.sources`, `nl.repo`, `nl.python`, `nl.engine_dir`, `nl.titles`, `nl.optional_ids` | the nonlinear run folders in priority order (a source may take only listed `ids`, the ids in its `marker_dir`, or only run folders holding its `require` files, e.g. `complete_gate.json`; it may name its own `engine_dir`), the steltic_nonlinear_india checkout and interpreter, the HR engine it uses; `nl.rebuild_ddm` (default on) rebuilds each `ddm_report.html` into a temporary folder; `nl.regenerate` runs `snl report` in the run folders first (it writes there: off by default); `nl.optional_ids`: new runs published once a source has them |
| `self_contained` | add the report figures and every viewer the pages link, so the zip alone reproduces the India pages |
| `vars` | `${NAME}` in any string; the environment and `--var NAME=VALUE` override them |

## Outputs (in `out`)

- `<name>.zip`: paths `india.html` and `solutions_india/…`, folders 755, files 644, sorted entries (with
  `SOURCE_DATE_EPOCH` set, the same inputs give the same bytes);
- `<rollback_name>.zip`: the live copy of every replaced file and `NEW_FILES_TO_DELETE_ON_ROLLBACK.txt`;
- `UPLOAD_INSTRUCTIONS.txt`: cPanel upload, the post-upload check, the rollback, the build's checks;
- `MANIFEST.json`: every file with its size and SHA-256 (what `verify` compares with the site), the inputs, the
  repos' commits and the checks; `public_html/` and `rollback/`, the trees the zips were made from.

## Checks the build prints (and lists in the instructions)

- `PROBLEM`: an example not complete, an index link that does not resolve; `MISSING` (self-contained): a page links
  a file found in neither the build nor its source. Either makes the exit code 3.
- `CHECK page says …`: a count the page states (in its description, its text and its headings: "39 worked Indian
  designs", "20 Indian example briefs … plus four sub-units", "24 worked buildings", "15 worked buildings", "24
  nonlinear runs") no longer matches what the build publishes: write the page patch.
- `NOTE`: a prepared input that is not there yet (an optional example, titles file or run; a patch whose example is
  not published). It does not change the exit code.
- `CHECK public text`: a file path, "EOR", "owner ruling", a ticket id, a raw dict, a cfg key, a JSON or script name,
  the old IS 875 (Part 1):1987, "(was None)" in a page, report or index (report only; the viewers and the HR reports'
  activity log are not read).

## The page patch

`site/patches/*.patch` hold blocks applied in order; each FIND must occur exactly once in the page as it stands (the
earlier publishes' `rep()` discipline), or the build stops:

```
@@@ FIND
<exact text of the live page>
@@@ REPLACE
<new text>
@@@ END
```

`india_2026-10_second_wave.patch` is the second-wave patch: applied to the first-wave page it gives the page live since
2026-10-24 byte for byte. `india_2026-10_third_wave.patch` is the next one (empty until the third-wave text lands);
`india_2026-10_third_wave_ex21.patch` and `india_2026-10_third_wave_ex21_nl.patch` move the page's counts for the
angle-truss MSME shed (25 worked buildings, 21 briefs, 40 worked designs; 25 nonlinear runs), applied by the
third-wave config only once the build publishes it.

## Tools

- `tools/live_page_check.py`: the live page in a headless browser (page errors, failed requests, the list counts).
- `tools/heavy.sh`: the slot runner for analyses on a small box (`HEAVY_LOCKS`, `HEAVY_SLOTS`).

Tests: `tests/test_site_build.py` (fixtures only, no network).

## Republishing the India designs and viewers

The current-design release preserves the website’s published report and viewer addresses. The landing page loads the current HR and CFS models and provides a separate link for each available earlier nonlinear study. The cards distinguish native design checks from the coordination assessment, including an unsuccessful assessment. The historical nonlinear files remain accessible at their existing addresses.

Generate public card data and a route map from the local native jobs, validation records and current indexes. The native jobs archive is a local input. It contains working records that should stay private.

```sh
python site/build_site.py design-indexes --native native-jobs.zip --validation validation --live-root live-public-root --out cards
```

Copy the generated `solutions_india/hr/index.json` and `solutions_india/cfs/index.json` into a public staging directory. Use `cards/path-map.json` to place each report, its figures and engineering downloads, the current physical model viewer and its analysis view. For a CFS example with a companion frame, stage its new report and viewer and the redirects for the existing companion addresses. Place shared viewer software and model assets in `solutions_india/openbim/`.

In the staging directory, create `publication.json` with a human-readable revision and a list of the public files. Each row requires the exact case-sensitive, site-relative path and lowercase SHA-256 of its contents. A row may declare dynamically loaded resources using the same site-relative paths. For example, a viewer can declare its GLB and JavaScript dependencies. The builder derives `india.html` from the captured public page. Only the files explicitly included in the publication and the derived landing page enter the upload.

```json
{
  "revision": "28 November 2026",
  "files": [
    {
      "path": "solutions_india/hr/Example/viewer_3d.html",
      "sha256": "40e83c222c0865b8b1e23ac940f8a46f05f4df73a08fc83783e76e538c6761b3",
      "dependencies": ["solutions_india/openbim/Example.glb"]
    }
  ]
}
```

Capture the exact live bytes before building the ZIPs. The capture also reads the India page and the three current indexes. An HTTP 404 marks a new path. An access error, a truncated download or an unexpected redirect stops the build. The reader uses four parallel requests by default and accepts `--workers 1` through `--workers 8`. Use `--resume` after an interruption, or to add newly staged paths to a snapshot. The latter reuses locally verified bytes.

```sh
python site/build_site.py capture-design-baseline --paths stage/publication.json --out before --url https://stelticai.com/
python site/build_site.py publish-designs --stage stage --snapshot before --out release
python site/build_site.py verify-design-baseline --manifest release/MANIFEST.json
```

The build checks the public file list, source hashes, report links, viewer dependencies, live publication routes, rollback coverage and the permissions and hashes inside both finished ZIPs. `MANIFEST.json` records the previous and proposed state, the list of new files, the archive fingerprints, and any findings from the existing public-text scan. If the live baseline has changed, recapture it and build fresh ZIPs before uploading.

Follow the release’s `UPLOAD_INSTRUCTIONS.txt` in cPanel. Extract the upload ZIP in `public_html` with overwrite enabled. The ZIP encodes `0755` for directories and `0644` for files. After uploading, verify the exact response bytes and linked routes, including the previous study links, using the portable manifest.

```sh
python site/build_site.py verify --manifest release/MANIFEST.json
python site/tools/live_page_check.py --url https://stelticai.com/india.html --expect 25,15,24 --designs
```

Keep the rollback ZIP private. To restore the previous publication, extract its saved files over `public_html`. Remove the individual new files named in `NEW_FILES_TO_DELETE_ON_ROLLBACK.txt`, followed by the list itself and any uploaded archive.
