"""Current-design publication, rollback and post-upload verification without a live server."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from urllib.error import HTTPError
from zipfile import ZipFile

import pytest

SITE = Path(__file__).resolve().parents[1] / "site"
sys.path.insert(0, str(SITE))
from steltic_site import design_snapshot as snapshot  # noqa: E402
from steltic_site import design_publish as release  # noqa: E402
from steltic_site.package import NEW_LIST  # noqa: E402
from steltic_site.util import BuildError  # noqa: E402


def encoded(data):
    return json.dumps(data).encode()


@pytest.fixture
def publication(tmp_path):
    stage = tmp_path / "stage"
    before = tmp_path / "snapshot"
    public = {"india.html": b"<!doctype html><span data-india-design-revision>Previous</span>"}
    issued = {}
    for family in ("hr", "cfs"):
        root = f"solutions_india/{family}/"
        row = {"id": "Example", "report": "Example/report.html", "viewer": "Example/viewer_3d.html"}
        index = root + "index.json"
        public[index] = encoded({"examples": [row]})
        fresh = dict(row, meta="Native checks complete", native_status="complete", coordination_status="review")
        issued[index] = encoded({"examples": [fresh]})
        public[root + row["report"]] = b"Previous calculations"
        public[root + row["viewer"]] = b"Previous model"
        issued[root + row["report"]] = b'<a href="viewer_3d.html">Model</a><img src="figs/frame.png">'
        issued[root + row["viewer"]] = (
            b'<a href="analysis.html">Analysis</a><script src="../../openbim/model.js"></script>'
        )
        issued[root + "Example/analysis.html"] = b"Native member analysis"
        issued[root + "Example/figs/frame.png"] = b"Figure"
    archive = {"id": "Example", "viewer": "Example/earlier.html", "summary": "Example/summary.html"}
    public[snapshot.INDEXES[2]] = encoded({"examples": [archive]})
    issued["solutions_india/openbim/model.js"] = b"const model = 'Example.glb';"
    issued["solutions_india/openbim/Example.glb"] = b"glTF geometry"
    files = []
    for path, data in issued.items():
        file = stage / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        row = {"path": path, "sha256": sha256(data).hexdigest()}
        if path.endswith("model.js"):
            row["dependencies"] = ["solutions_india/openbim/Example.glb"]
        files.append(row)
    draft = {"revision": "June <release>", "files": files}
    (stage / "publication.json").write_bytes(encoded(draft))
    snapshot.capture(draft, before, "https://test.invalid/", reader=public.get)
    return stage, before, tmp_path / "release", public, issued


def test_archive_permissions_routes_and_portable_verification(publication):
    stage, before, out, public, issued = publication
    manifest = release.publish(stage, before, out)
    assert manifest["counts"] == {"hr": 1, "cfs": 1, "nl": 1}
    published = dict(
        issued, **{"india.html": b"<!doctype html><span data-india-design-revision>June &lt;release&gt;</span>"}
    )
    with ZipFile(out / "Steltic-India-website.zip") as upload:
        files = {i.filename: upload.read(i) for i in upload.infolist() if not i.is_dir()}
        assert files == published
        assert all((i.external_attr >> 16) & 0o777 == (0o755 if i.is_dir() else 0o644) for i in upload.infolist())
    with ZipFile(out / "Steltic-India-website-rollback.zip") as backup:
        originals = {k: v for k, v in public.items() if k in published}
        assert {k: backup.read(k) for k in originals} == originals
        assert set(backup.read(NEW_LIST).decode().splitlines()) == set(published) - set(public)
    assert manifest["pub_root"] == "public_html"
    assert snapshot.baseline(manifest, "https://test.invalid/", reader=public.get) == []
    live = dict(public, **published)
    assert not snapshot.verify_published(manifest, "https://test.invalid/", reader=live.get, exists=lambda _: True)
    live.pop("solutions_india/openbim/Example.glb")
    live["solutions_india/hr/Example/report.html"] = b"stale CDN"
    failures = snapshot.verify_published(
        manifest, "https://test.invalid/", reader=live.get, exists=lambda p: not p.endswith("earlier.html")
    )
    assert set(failures) == {
        "MISSING solutions_india/openbim/Example.glb",
        "MISMATCH solutions_india/hr/Example/report.html",
        "MISSING LINK solutions_india/nl/Example/earlier.html",
    }
    added = "solutions_india/openbim/model.js"
    assert snapshot.baseline(
        manifest, "https://test.invalid/", reader=dict(public, **{added: b"external update"}).get
    ) == [added]
    assert manifest["public_text_findings"] == []


def test_missing_resource_stale_hash_and_corrupt_rollback(publication):
    stage, before, out, public, issued = publication
    file = stage / "publication.json"
    draft = json.loads(file.read_bytes())
    picture = "solutions_india/hr/Example/figs/frame.png"
    draft["files"] = [row for row in draft["files"] if row["path"] != picture]
    file.write_bytes(encoded(draft))
    with pytest.raises(BuildError, match="missing relative resource"):
        release.publish(stage, before, out)
    assert not out.exists()
    draft["files"].append({"path": picture, "sha256": "0" * 64})
    file.write_bytes(encoded(draft))
    with pytest.raises(BuildError, match="fingerprint mismatch"):
        release.publish(stage, before, out)
    draft["files"][-1]["sha256"] = sha256(issued[picture]).hexdigest()
    file.write_bytes(encoded(draft))
    existing = "solutions_india/hr/Example/report.html"
    (before / "before" / existing).write_bytes(b"truncated backup")
    with pytest.raises(BuildError, match="unverified rollback bytes"):
        release.publish(stage, before, out)
    fetched = []
    snapshot.capture(
        draft, before, "https://test.invalid/", resume=True, reader=lambda p: (fetched.append(p), public.get(p))[1]
    )
    assert fetched == [existing]
    assert release.publish(stage, before, out)["n_files"] == len(issued) + 1


@pytest.mark.parametrize(
    "path",
    [
        "solutions_india/nl/old/report.html",
        "solutions_india/hr/job/design/calc_package.json",
        "solutions_india/openbim/cfg_snapshot.json",
        "solutions_india/openbim/private-native.zip",
        "solutions_india/../escape",
        "C:/user/corpus.pdf",
        "solutions_india//hr/report.html",
    ],
)
def test_only_public_design_inputs(path):
    with pytest.raises(BuildError):
        release.public_file(path)


def test_redirects_and_runtime_dependencies(tmp_path):
    rel = "solutions_india/cfs/long/legacy/report.html"
    file = tmp_path / rel
    file.parent.mkdir(parents=True)
    file.write_text('<meta http-equiv="refresh" content="0; URL=../short/report.html">', encoding="utf-8")
    with pytest.raises(BuildError, match="missing relative resource"):
        release.check_links(tmp_path, {rel}, {})
    with pytest.raises(BuildError, match="missing declared resource"):
        release.check_links(tmp_path, set(), {"viewer": ["solutions_india/openbim/required.glb"]})


def test_only_http_404_counts_as_absent(monkeypatch):
    def error(code):
        def fail(*args, **kwargs):
            raise HTTPError("https://test.invalid/india.html", code, "error", {}, None)

        return fail

    monkeypatch.setattr(snapshot, "urlopen", error(404))
    assert snapshot.read_public("https://test.invalid/", "india.html") is None
    monkeypatch.setattr(snapshot, "urlopen", error(403))
    with pytest.raises(BuildError, match="HTTP 403"):
        snapshot.read_public("https://test.invalid/", "india.html")
    with pytest.raises(BuildError, match="between one and eight"):
        snapshot.baseline({"baseline": []}, "https://test.invalid/", workers=0)
