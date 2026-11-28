"""Read a public site's exact pre-publication bytes and record genuine missing paths."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .util import BuildError


INDEXES = ("solutions_india/hr/index.json", "solutions_india/cfs/index.json", "solutions_india/nl/index.json")
LANDING = "india.html"
CONTROL = (LANDING, *INDEXES)


def local_path(value):
    """Use Win32 extended paths for deeply nested public example slugs."""
    path = os.path.abspath(value)
    if os.name == "nt" and not path.startswith("\\\\?\\"):
        path = "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
    return Path(path)


def site_path(value):
    if (
        not isinstance(value, str)
        or not value
        or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", s) or s.endswith(".") for s in value.split("/"))
    ):
        raise BuildError(f"Invalid public path {value!r}")
    if value != LANDING and not value.startswith("solutions_india/"):
        raise BuildError(f"Outside the India public site: {value}")
    return value


def listed_paths(value):
    rows = value.get("files") if isinstance(value, dict) else value
    if not isinstance(rows, list):
        raise BuildError("Expected a list of public files")
    paths = [site_path(r.get("path") if isinstance(r, dict) else r) for r in rows]
    if len(set(p.casefold() for p in paths)) != len(paths):
        raise BuildError("Repeated or case-ambiguous public path")
    return sorted(set((*paths, *CONTROL)))


def atomic_write(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(file)
    finally:
        temp.unlink(missing_ok=True)


def read_public(base, path, *, head=False):
    address = urlsplit(base)
    if (
        address.scheme not in ("http", "https")
        or not address.hostname
        or address.username
        or address.password
        or address.query
        or address.fragment
    ):
        raise BuildError("Supply an HTTP(S) public website base URL")
    req = Request(
        base.rstrip("/") + "/" + quote(site_path(path)),
        method="HEAD" if head else "GET",
        headers={
            "User-Agent": "Steltic-India-publication/1.0",
            "Cache-Control": "no-cache",
            "Accept-Encoding": "identity",
        },
    )
    for attempt in range(3):
        try:
            with urlopen(req, timeout=50) as res:
                actual = urlsplit(res.url)
                if (
                    res.status != 200
                    or actual.scheme != address.scheme
                    or actual.netloc != address.netloc
                    or actual.path != urlsplit(req.full_url).path
                ):
                    raise BuildError(f"{path}: unexpected response {res.status} or redirect to {res.url}")
                if head:
                    return b""
                data = res.read()
                size = res.headers.get("Content-Length")
                if size and len(data) != int(size):
                    raise OSError("Incomplete response body")
                if not path.endswith(".html") and res.headers.get_content_type() == "text/html":
                    raise BuildError(f"{path}: returned an HTML page instead of the requested asset")
                return data
        except HTTPError as exc:
            if exc.code == 404:
                return None
            if head and exc.code in (405, 501):
                return read_public(base, path)
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise BuildError(f"{path}: HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            if attempt == 2:
                raise BuildError(f"{path}: public read failed: {exc}") from exc
        time.sleep(1 + attempt)
    raise BuildError(f"{path}: no confirmed public response")


def fingerprint(path, data):
    if data is None:
        return {"path": path, "status": 404}
    return {"path": path, "status": 200, "bytes": len(data), "sha256": sha256(data).hexdigest()}


def capture(paths, folder, base, workers=4, resume=False, reader=None):
    workers = int(workers)
    if not 1 <= workers <= 8:
        raise BuildError("Use between one and eight simultaneous public reads")
    folder = local_path(folder)
    file = folder / "snapshot.json"
    previous = json.loads(file.read_bytes()) if file.is_file() else {}
    if previous and previous.get("url") != base:
        raise BuildError("Snapshot belongs to a different public URL")
    records = {r["path"]: r for r in previous.get("files", [])}
    get = reader or partial(read_public, base)

    def one(path):
        origin = folder / "before" / path
        old = records.get(path)
        if resume and old:
            if old["status"] == 404 and not origin.exists():
                return old
            if old["status"] == 200 and origin.is_file() and fingerprint(path, origin.read_bytes()) == old:
                return old
        raw = get(path)
        if path in CONTROL and raw is None:
            raise BuildError(f"Missing live control file {path}")
        if raw is not None:
            atomic_write(origin, raw)
        else:
            origin.unlink(missing_ok=True)
        return fingerprint(path, raw)

    targets = listed_paths(paths)
    # A second Win32 creation of the same ancestor can briefly report ACCESS_DENIED.
    # Set up the shallow, shared public tree before workers start writing independent files.
    for parent in sorted({(folder / "before" / p).parent for p in targets}):
        parent.mkdir(parents=True, exist_ok=True)

    def checkpoint():
        snapshot = {
            "version": 1,
            "url": base,
            "recorded_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "files": [records[k] for k in sorted(records)],
        }
        atomic_write(file, (json.dumps(snapshot, indent=2) + "\n").encode())
        return snapshot

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, p) for p in targets]
        try:
            for count, completed in enumerate(as_completed(futures), 1):
                entry = completed.result()
                records[entry["path"]] = entry
                if count % 25 == 0:
                    checkpoint()
                    print(f"Captured {count} of {len(targets)} public paths", flush=True)
        finally:
            for f in futures:
                f.cancel()
            snapshot = checkpoint()
    return snapshot


def baseline(manifest, url, workers=4, reader=None):
    rows = manifest["baseline"]
    if not 1 <= workers <= 8:
        raise BuildError("Use between one and eight simultaneous public reads")
    get = reader or partial(read_public, url)

    def one(row):
        observed = fingerprint(row["path"], get(row["path"]))
        return row["path"] if observed != row else None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [v for v in pool.map(one, rows) if v is not None]


def verify_published(manifest, url, workers=4, links=True, reader=None, exists=None):
    """Read uploaded bytes and check preserved link targets using only the release manifest."""
    if not 1 <= workers <= 8:
        raise BuildError("Use between one and eight simultaneous public reads")
    get = reader or partial(read_public, url)
    has = exists or (lambda path: read_public(url, path, head=True) is not None)
    failures = []

    def verify_file(row):
        path = site_path(row["path"])
        data = get(path)
        if data is None:
            return f"MISSING {path}"
        if len(data) != row["bytes"] or sha256(data).hexdigest() != row["sha256"]:
            return f"MISMATCH {path}"

    published = {row["path"] for row in manifest["files"]}
    targets = {site_path(p) for p in manifest.get("link_targets", [])} if links else set()

    def verify_link(path):
        if not has(path):
            return f"MISSING LINK {path}"

    with ThreadPoolExecutor(max_workers=workers) as pool:
        failures.extend(v for v in pool.map(verify_file, manifest["files"]) if v)
        failures.extend(v for v in pool.map(verify_link, sorted(targets - published)) if v)
    return failures
