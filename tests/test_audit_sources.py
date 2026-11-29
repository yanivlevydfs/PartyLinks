"""scripts/audit_sources.py: the production check of a multi-site source's empty sites."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "audit_sources", Path(__file__).parent.parent / "scripts/audit_sources.py"
)
assert _SPEC and _SPEC.loader
audit = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(audit)


def test_empty_sites_warn_fail_and_sold_by_is_left_out() -> None:
    block = {"sites": [
        {"url": "https://www.yavne.muni.il", "city": "יבנה", "sold_by": ["yavne-matnasim.smarticket.co.il"]},
        {"url": "https://www.nzc.org.il", "city": "נס ציונה"},
        {"url": "https://www.beer-tuvia.org.il", "city": "באר טוביה"},
        {"url": "https://www.eilat.muni.il", "city": "אילת"},
        {"url": "https://www.akko.muni.il/he", "city": "עכו"},
    ]}  # fmt: skip
    hosts = [["beer-tuvia.org.il", 1, 0, 1], ["eilat.muni.il", 4, 0, 1], ["akko.muni.il", 2, 0, 1]]
    r = audit.Result("munievents")
    audit.empty_site_checks(r, block, {"hosts": hosts})
    assert r.cells["sites"] == "WARN" and "1/4 sites" in r.notes[-1] and "nzc.org.il" in r.notes[-1]
    r = audit.Result("munievents")
    audit.empty_site_checks(r, block, {"hosts": hosts[:1]})  # 3 of 4 quiet: a scraper that lost its sites
    assert r.cells["sites"] == "FAIL"
    r = audit.Result("munievents")
    audit.empty_site_checks(r, block, {"hosts": [*hosts, ["nzc.org.il", 3, 0, 1]]})
    assert r.cells["sites"] == "PASS"
    r = audit.Result("goout")
    audit.empty_site_checks(r, {"site_url": "https://www.go-out.co"}, {})
    assert r.cells["sites"] == "-"  # a one-site source
