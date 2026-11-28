"""Publish the explicitly listed current-design pages alongside the historical nonlinear results."""

import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import tempfile
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from . import package, page, scan
from .design_snapshot import CONTROL, INDEXES, LANDING, listed_paths, site_path, local_path
from .util import BuildError, sha256


PUBLIC_RUNTIME = {
    ".bin",
    ".bin.gz",
    ".glb",
    ".gltf",
    ".json",
    ".json.gz",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".svg",
    ".js",
    ".mjs",
    ".css",
    ".wasm",
    ".woff",
    ".woff2",
    ".html",
    ".ifc",
    ".ifc.gz",
    ".pdf",
    ".txt",
}
HTML_NAMES = {"report.html", "viewer_3d.html", "analysis.html"}
DOWNLOADS = ("std", "reactions", "bom", "anchors")


def public_file(path):
    site_path(path)
    p = PurePosixPath(path)
    if path.startswith("solutions_india/openbim/"):
        if any(
                s.casefold().startswith(
                (
                    "rag",
                    "cfg_snapshot",
                    "calc_package",
                    "eor_inputs",
                    "corpus_fixed",
                    "independent-input",
                    "openbim_handoff",
                )
            )
            for s in p.parts[2:]
        ) or not any(p.name.lower().endswith(ext) for ext in PUBLIC_RUNTIME):
            raise BuildError(f"Unexpected public viewer asset {path}")
        return
    if path in INDEXES[:2]:
        return
    if len(p.parts) < 4 or p.parts[1] not in ("hr", "cfs"):
        raise BuildError(f"Outside the current design libraries: {path}")
    if p.name in HTML_NAMES or p.name == "model.std":
        return
    if p.parts[-2] == "design" and p.name in {"reactions.csv", "bom.csv", "anchor_bolt_plan.svg"}:
        return
    if p.parts[-2] == "figs" and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".svg", ".webp"}:
        return
    raise BuildError(f"Unexpected public report asset {path}")


class Dependencies(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = set()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta" and (values.get("http-equiv") or "").lower() == "refresh":
            match = re.fullmatch(r"\s*\d+(?:\.\d+)?\s*;\s*url\s*=\s*(.*?)\s*", values.get("content") or "", re.I)
            if match:
                self.links.add(match[1].strip("'\""))
        for key, value in attrs:
            if (
                key
                in (
                    "src",
                    "href",
                    "data-src",
                    "data-model",
                    "data-scene",
                    "data-url",
                    "data-model-url",
                    "data-scene-url",
                )
                and value
            ):
                self.links.add(value.strip())


def check_links(tree, paths, declared):
    targets = set()
    for rel in sorted(paths):
        if not rel.endswith(".html") or rel == LANDING:
            continue
        parser = Dependencies()
        with (tree / rel).open(encoding="utf-8-sig") as f:
            for block in iter(lambda: f.read(1 << 18), ""):
                parser.feed(block)
        parser.close()
        for link in parser.links:
            u = urlsplit(link)
            if u.scheme in ("http", "https", "mailto", "tel", "data", "blob") or u.netloc or not u.path:
                continue
            if u.scheme:
                raise BuildError(f"{rel}: non-public local reference {link}")
            urlpath = unquote(u.path)
            target = posixpath.normpath(
                urlpath.lstrip("/") if urlpath.startswith("/") else posixpath.join(posixpath.dirname(rel), urlpath)
            )
            if target in (".", LANDING):
                continue
            if target.startswith("solutions_india/nl/"):
                targets.add(site_path(target))
                continue
            if target.startswith("solutions_india/") or not urlpath.startswith("/"):
                if target not in paths:
                    raise BuildError(f"{rel}: missing relative resource {link} ({target})")
                targets.add(target)
    for rel, dependencies in declared.items():
        for target in dependencies:
            if site_path(target) not in paths:
                raise BuildError(f"{rel}: missing declared resource {target}")
            targets.add(target)
    return targets


def landing(source, revision):
    marker = "<span data-india-design-revision>"
    if marker in source:
        if source.count(marker) != 1:
            raise BuildError("The live design release marker is ambiguous")
        return re.sub(
            re.escape(marker) + r"[^<]*</span>", lambda _: marker + html.escape(revision) + "</span>", source
        )
    patch = Path(__file__).resolve().parents[1] / "patches" / "india_openbim_design_refresh.patch"
    text = page.apply(source, page.parse_patch(patch.read_text(encoding="utf-8"), patch.name), patch.name)
    return text.replace("@REVISION@", html.escape(revision))


def archived_copy(record, before):
    path = before / record["path"]
    if record["status"] == 404:
        if path.exists():
            raise BuildError(f"{record['path']}: snapshot marked absent but contains bytes")
        return None
    if (
        record["status"] != 200
        or not path.is_file()
        or path.stat().st_size != record.get("bytes")
        or sha256(path) != record.get("sha256")
    ):
        raise BuildError(f"{record['path']}: invalid or unverified rollback bytes")
    return path


def archive_check(archive, expected):
    with ZipFile(archive) as z:
        keys = [i.filename for i in z.infolist() if not i.is_dir()]
        if len(keys) != len(set(keys)) or set(keys) != set(expected):
            raise BuildError(f"{archive.name}: archive inventory mismatch")
        for item in z.infolist():
            wanted = 0o755 if item.is_dir() else 0o644
            if (item.external_attr >> 16) & 0o777 != wanted:
                raise BuildError(f"{archive.name}: wrong permissions for {item.filename}")
            if not item.is_dir():
                h = hashlib.sha256()
                with z.open(item) as f:
                    for block in iter(lambda: f.read(1 << 20), b""):
                        h.update(block)
                if h.hexdigest() != expected[item.filename]:
                    raise BuildError(f"{archive.name}: content mismatch for {item.filename}")


def checked_catalogs(pub, before, paths):
    def routes(rows):
        return [(row["id"], row["report"], row["viewer"]) for row in rows]

    counts = {}
    targets = set(INDEXES)
    for rel in INDEXES[:2]:
        family = rel.split("/")[1]
        prefix = f"solutions_india/{family}/"
        entries = json.loads((pub / rel).read_bytes())["examples"]
        previous = json.loads((before / rel).read_bytes())["examples"]
        if routes(entries) != routes(previous):
            raise BuildError(f"{rel}: indexed examples, order or published routes have changed")
        for row in entries:
            if (
                not row.get("meta")
                or not row.get("native_status")
                or row.get("coordination_status") not in ("pass", "review", "fail")
            ):
                raise BuildError(f"{row['id']}: missing current engineering and coordination information")
            for field in ("report", "viewer", *DOWNLOADS):
                if field in row:
                    target = site_path(prefix + row[field])
                    if target not in paths:
                        raise BuildError(f"{row['id']}: {field} does not resolve in the release")
                    targets.add(target)
        counts[family] = len(entries)
    archive = json.loads((before / INDEXES[2]).read_bytes())["examples"]
    counts["nl"] = len(archive)
    for row in archive:
        for field in ("summary", "viewer", "pushover", "nlrha", "ddm"):
            if row.get(field):
                targets.add(site_path("solutions_india/nl/" + row[field]))
    return counts, targets


def publish(stage, snapshot, out, name="Steltic-India-website"):
    stage, snapshot, out = map(local_path, (stage, snapshot, out))
    if any(v == out or v in out.parents or out in v.parents for v in (stage, snapshot)):
        raise BuildError("Keep inputs, rollback snapshot and output in separate directories")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise BuildError("Publication output must be a new or empty directory")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", name):
        raise BuildError("Invalid archive base name")
    manifest_path = stage / "publication.json"
    manifest_bytes = manifest_path.read_bytes()
    input_manifest = json.loads(manifest_bytes)
    revision = input_manifest.get("revision")
    if (
        not isinstance(revision, str)
        or not revision.strip()
        or len(revision) > 120
        or any(ord(c) < 32 for c in revision)
    ):
        raise BuildError("Specify a human-readable release revision")
    all_paths = set(listed_paths(input_manifest))
    staged = {}
    for row in input_manifest["files"]:
        if not isinstance(row, dict) or not re.fullmatch(r"[0-9a-f]{64}", row.get("sha256", "")):
            raise BuildError("An explicit SHA-256 is required for every staged file")
        rel = row["path"]
        public_file(rel)
        src = (stage / rel).resolve()
        if not src.is_relative_to(stage.resolve()) or not src.is_file() or sha256(src) != row["sha256"]:
            raise BuildError(f"{rel}: missing staged bytes or input fingerprint mismatch")
        if "dependencies" in row and not isinstance(row["dependencies"], list):
            raise BuildError(f"{rel}: dependencies must be a list")
        staged[rel] = row
    if not set(INDEXES[:2]) <= staged.keys():
        raise BuildError("Both current project indexes are required")
    source = json.loads((snapshot / "snapshot.json").read_bytes())
    records = {r["path"]: r for r in source["files"]}
    if len(records) != len(source["files"]) or not all_paths <= records.keys():
        raise BuildError(
            f"Capture the complete rollback baseline first. Missing {sorted(all_paths - records.keys())[:8]}"
        )
    before = snapshot / "before"
    originals = {p: archived_copy(records[p], before) for p in all_paths}
    if any(originals[p] is None for p in CONTROL):
        raise BuildError("The baseline must include all three live indexes and india.html")
    out.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".india-publish-") as temp:
        result = Path(temp) / "result"
        pub = result / "public_html"
        rb = result / "rollback"
        pub.mkdir(parents=True)
        rb.mkdir()
        for rel in sorted(staged):
            target = pub / rel
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(stage / rel, target)
            if sha256(target) != staged[rel]["sha256"]:
                raise BuildError(f"{rel}: source changed while staging")
        text = landing((before / LANDING).read_text(encoding="utf-8"), revision)
        (pub / LANDING).write_text(text, encoding="utf-8", newline="\n")
        paths = set(staged) | {LANDING}
        counts, targets = checked_catalogs(pub, before, paths)
        targets.update(check_links(pub, paths, {k: r.get("dependencies", []) for k, r in staged.items()}))
        findings = scan.scan(str(pub), log=lambda *_: None)
        package.set_permissions(pub)
        changed = sorted(k for k in paths if originals[k] is not None)
        new = sorted(paths - set(changed))
        for rel in changed:
            f = rb / rel
            f.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(originals[rel], f)
        (rb / package.NEW_LIST).write_text(
            ("\n".join(new) + "\n") if new else package.NO_NEW, encoding="utf-8", newline="\n"
        )
        upload = result / (name + ".zip")
        backup = result / (name + "-rollback.zip")
        package.make_zip(str(pub), str(upload))
        package.set_permissions(rb)
        package.make_zip(str(rb), str(backup), tops=(*package.TOPS, package.NEW_LIST))
        baseline = [records[p] for p in sorted(all_paths)]
        info = {
            "revision": revision,
            "counts": counts,
            "config": {"live": {"url": source["url"]}},
            "pub_root": "public_html",
            "staging_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "baseline": baseline,
            "new_files": new,
            "archive_downloads": {},
            "public_text_findings": findings,
            "link_targets": sorted(targets),
            "historical_nonlinear": "Existing published nonlinear files are a separate design revision.",
        }
        man = package.manifest(str(pub), name=name, info=info, new=new)
        archive_check(upload, {f["path"]: f["sha256"] for f in man["files"]})
        archive_check(
            backup, {**{k: records[k]["sha256"] for k in changed}, package.NEW_LIST: sha256(rb / package.NEW_LIST)}
        )
        man["archive_downloads"] = {
            f.name: {"sha256": sha256(f), "bytes": f.stat().st_size} for f in (upload, backup)
        }
        package.write_json(man, result / "MANIFEST.json")
        instructions = (
            f"Steltic India website publication\n\nRevision {revision}\n\n"
            f"Upload {upload.name} to the website's public_html directory in cPanel File Manager. Extract it there with overwrite enabled. "
            "Keep the existing website directories in place. Files use 0644 and directories use 0755.\n\n"
            f"Before upload, compare the baseline to the live site with\n  python site/build_site.py verify-design-baseline --manifest MANIFEST.json\n"
            "After upload, verify response bytes and links with\n  python site/build_site.py verify --manifest MANIFEST.json\n"
            "Open the India page, select a current HR design and a CFS design, open their calculation reports and try the labelled historical nonlinear link. "
            "Remove the uploaded ZIP from public_html once these checks pass.\n\n"
            f"Keep {backup.name} privately. To roll back, extract it over public_html and remove only the individual new paths listed in {package.NEW_LIST}. "
            f"Remove that list and the backup ZIP from public_html afterwards.\n\n"
            f"{len(paths)} public files, {len(changed)} existing files backed up and {len(new)} new files. MANIFEST.json identifies every file and archive by SHA-256.\n"
        )
        (result / "UPLOAD_INSTRUCTIONS.txt").write_text(instructions, encoding="utf-8", newline="\n")
        if manifest_path.read_bytes() != manifest_bytes:
            raise BuildError("The source publication changed while the ZIPs were being built")
        if out.exists():
            out.rmdir()
        result.replace(out)
    return man
