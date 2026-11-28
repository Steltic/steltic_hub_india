"""Build public card metadata from the native calculations and signed openBIM acceptance records."""

import hashlib
import html
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

from .design_snapshot import INDEXES, site_path
from .hr import PEB_FILES
from .util import BuildError, dump_index, load_json


def verified(z, name, expected):
    data = z.read(name)
    if hashlib.sha256(data).hexdigest() != expected:
        raise BuildError(f"Native fingerprint mismatch: {name}")
    return data


def brief_title(family, case, record):
    name = case["name"].strip()
    if family == "cfs":
        return f"CFS Ex {record['number']} · {name}"
    label = f"Ex {record['number']}"
    if record["unit"] != "Main":
        label += f" · {record['unit']} unit"
    return f"{label} · {name}"


def seismic_parts(summary, calculation):
    system = calculation.get("system") or summary.get("system")
    reduction = calculation.get("R", summary.get("R"))
    parts = []
    if system:
        parts.append(f"{system}, R {reduction:g}" if reduction is not None else system)
    weight = calculation.get("W_design_kN", summary.get("W_kN"))
    x = summary.get("VB_x_kN", summary.get("VB_kN"))
    y = summary.get("VB_y_kN", summary.get("VB_kN"))
    if weight is not None:
        parts.append(f"Seismic weight {weight:,.0f} kN")
    if x is not None and y is not None:
        parts.append(f"Design base shear {x:,.1f} / {y:,.1f} kN (X / Y)")
    return parts


def create(native, validation, live_root, out):
    validation, live_root, out = map(Path, (validation, live_root, out))
    comparison = load_json(validation / "comparison.json")
    accepted = {r["id"]: r for r in load_json(validation / "acceptance.json")["cases"]}
    by_report = {urlsplit(r["report_url"]).path.lstrip("/"): r for r in comparison}
    if len(by_report) != len(comparison):
        raise BuildError("Comparison contains duplicate public report routes")
    routes = []
    with ZipFile(native) as jobs:
        names = set(jobs.namelist())
        by_sha = {}
        for name in sorted(n for n in names if n.endswith("/report.html")):
            digest = hashlib.sha256(jobs.read(name)).hexdigest()
            by_sha.setdefault(digest, []).append(name)
        for family, index_path in zip(("hr", "cfs"), INDEXES):
            live = load_json(live_root / index_path)["examples"]
            entries = []
            for old in live:
                base = f"solutions_india/{family}/"
                public_report = site_path(base + old["report"])
                public_viewer = site_path(base + old["viewer"])
                if public_report not in by_report:
                    raise BuildError(f"No native comparison for {public_report}")
                record = by_report.pop(public_report)
                fresh = record["fresh"]
                case = accepted[record["id"]]
                if case["artifact"] != "pass" or case["sha256"]["handoff.json"] != record["handoff_sha256"]:
                    raise BuildError(f"{public_report}: incomplete or misbound delivery acceptance")
                choices = by_sha.get(fresh["report_sha256"], [])
                if len(choices) != 1:
                    raise BuildError(f"{public_report}: need one exact native report")
                src = choices[0]
                folder = PurePosixPath(src).parent
                dest = PurePosixPath(public_report).parent
                route = dict(
                    id=record["id"],
                    unit=record["unit"],
                    native_folder=str(folder),
                    public_folder=str(dest),
                    report=public_report,
                    viewer=public_viewer,
                )
                filename = "calc_package.json" if family == "hr" else "calc_package_cfs.json"
                pkg = json.loads(verified(jobs, str(folder / "design" / filename), fresh["calc_sha256"]))
                native_status = pkg["design_status"]["status"]
                if native_status != fresh["native_status"]:
                    raise BuildError(f"{src}: inconsistent native status")
                card = {k: old[k] for k in ("id", "report", "viewer")}
                card.update(
                    title=brief_title(family, case, record),
                    native_status=native_status,
                    status=native_status.upper() if family == "cfs" else native_status,
                    coordination_status=case["coordination"],
                    native_report_sha256=fresh["report_sha256"],
                    native_calculation_sha256=fresh["calc_sha256"],
                    handoff_sha256=record["handoff_sha256"],
                )
                frame = pkg.get("lateral_frame", {}) if family == "cfs" else pkg
                summary = (
                    (pkg.get("load_plan") or {}).get("seismic_summary", {})
                    if family == "hr"
                    else frame.get("seismic_summary", {})
                )
                parts = seismic_parts(summary, frame.get("seismic_calc") or {})
                if family == "hr":
                    peb_kg = (((pkg.get("peb") or {}).get("tonnage") or {}).get("kg_per_m2") or {}).get("total")
                    takeoff = fresh.get("takeoff_kg_m2")
                    if peb_kg is not None:
                        parts.append(f"PEB steel take-off {peb_kg:.2f} kg/m²")
                    elif takeoff is not None:
                        parts.append(f"Modelled member take-off {takeoff:.2f} kg/m²")
                    for rel, field in PEB_FILES:
                        if str(folder / rel) in names:
                            card[field] = str(PurePosixPath(old["id"]) / rel)
                else:
                    original = jobs.read(src).decode("utf-8-sig")
                    heading = re.search(r"<h1(?:\s[^>]*)?>(.*?)</h1>", original, re.S | re.I)
                    if not heading:
                        raise BuildError(f"{src}: no report heading")
                    card["report_title"] = html.unescape(re.sub(r"<[^>]+>", "", heading[1])).strip()
                    card["headline"] = pkg.get("headline", {})
                    card["frame_headline"] = card["headline"].get("frame") or {}
                    lateral = sorted(
                        n
                        for n in names
                        if n.startswith(str(folder / "lateral") + "/") and n.endswith("/report.html")
                    )
                    if lateral:
                        if len(lateral) != 1:
                            raise BuildError(f"{src}: multiple companion report directories")
                        short = PurePosixPath(lateral[0]).parent.relative_to(folder)
                        route.update(
                            native_lateral_folder=str(folder / short),
                            fresh_lateral_folder=str(dest / short),
                            existing_lateral_folder=str(dest / "lateral" / (old["id"] + "_lateral")),
                        )
                printed = fresh["printed_strength"]
                parts.append(
                    f"Governing native {family.upper()} member strength ratio {printed['dc']:.3f} on {fresh['governing_member']}"
                )
                parts.append(f"Native calculations {native_status}")
                card["meta"] = " · ".join(parts)
                scope = "Whole-building coordination" if record["unit"] != "Main" else "Building coordination"
                card["flag"] = f"{scope} remains under review."
                if case["located_joints_without_parts"]:
                    count = case["located_joints_without_parts"]
                    card["flag"] += f" Fabrication geometry remains open at {count:,} located connections."
                if case["coordination"] == "pass":
                    card["flag"] = f"{scope} checks passed."
                if case["coordination"] == "fail":
                    failed = [r for r in case["outstanding_checks"] if r["status"] == "fail"]
                    if not failed:
                        raise BuildError(f"{src}: failed coordination has no source findings")
                    card["status"] = "failed assessment"
                    card["flag"] = "Assessment fails. " + " ".join(r["description"] for r in failed)
                    solar = validation / family / record["id"] / "solar-capacity.json"
                    if solar.is_file():
                        cap = load_json(solar)
                        dc = max(r["utilization"] for r in failed)
                        card["flag"] = (
                            f"The proposed {cap['covered_load_kNm2']:.2f} kN/m² solar array exceeds the as-built capacity "
                            f"of {cap['proposed_failure_count']} roof purlins (D/C {dc:.3f}). The frozen-frame sweep passed at "
                            f"{cap['last_passing_kNm2']:.2f} kN/m² uniform additional loading and failed at {cap['first_failing_kNm2']:.2f} kN/m²."
                        )
                entries.append(card)
                routes.append(route)
            dest_file = out / index_path
            dest_file.parent.mkdir(exist_ok=True, parents=True)
            dump_index({"examples": entries}, dest_file)
    if by_report:
        raise BuildError(f"Unmatched current reports: {', '.join(by_report)}")
    dump_index(routes, out / "path-map.json")
    return routes
