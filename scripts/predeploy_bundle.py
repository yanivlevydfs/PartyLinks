"""Dry-run a source that is not deployed yet, inside the production container (read-only, writes nothing).

``scripts/check_source.py`` run over ``railway ssh`` only knows the sources of the deployed image: a new one gives
``KeyError: '<name>'``. This builds one stdin script that carries the new scraper module(s), the source's settings
block and its enrichment keys from the local tree, registers them in the container's process, then runs
check_source.py there, and prints the run's counts (events, end given / missing, hour known, priced / free / none).

    python scripts/predeploy_bundle.py <source> <module> [<module>...] > bundle.py
    railway ssh --service web -- "PYTHONIOENCODING=utf-8 python - <source> --show 10" < bundle.py

<module> is the file name under src/partylinks/scrapers without ".py" (the new scraper and any new module it
imports). One run at a time; it is a dry run (check_source writes nothing).
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent


def build(name: str, modules: list[str]) -> str:
    cfg = yaml.safe_load((REPO / "config" / "settings.yaml").read_text(encoding="utf-8"))
    enr = cfg["enrichment"]
    patch = {
        "block": cfg["sources"][name],
        "default_genres": (enr.get("source_default_genres") or {}).get(name),
        "genres": enr.get("genres") or {},
        "declared_genres": enr.get("declared_genres") or {},
        "title_genres_only": enr.get("title_genres_only") or [],
    }
    mods = {m: base64.b64encode((REPO / "src/partylinks/scrapers" / f"{m}.py").read_bytes()).decode() for m in modules}
    check = base64.b64encode((REPO / "scripts" / "check_source.py").read_bytes()).decode()
    payload = base64.b64encode(json.dumps(patch, ensure_ascii=False, default=str).encode()).decode()
    return f"""import base64, collections, json, sys, types, atexit
PATCH = json.loads(base64.b64decode({payload!r}).decode())
MODS = {mods!r}
import partylinks.scrapers as S
for m, src in MODS.items():
    mod = types.ModuleType("partylinks.scrapers." + m)
    mod.__file__ = "/tmp/" + m + ".py"
    sys.modules[mod.__name__] = mod
    exec(compile(base64.b64decode(src).decode(), mod.__file__, "exec"), mod.__dict__)
    for v in list(mod.__dict__.values()):
        if isinstance(v, type) and getattr(v, "name", None) == {name!r} and hasattr(v, "settings_model"):
            S.SCRAPERS[{name!r}] = v
STATS = collections.Counter()
_cls = S.SCRAPERS[{name!r}]
_orig = _cls.scrape
async def _scrape(self):
    async for e in _orig(self):
        STATS["events"] += 1
        STATS["end_given" if e.end_at else "end_missing"] += 1
        STATS["time_known" if e.time_known else "date_only"] += 1
        STATS["priced" if any(t.price for t in e.tickets) else ("free" if any(t.is_free for t in e.tickets) else "no_price")] += 1
        yield e
_cls.scrape = _scrape
atexit.register(lambda: print("STATS", dict(STATS), flush=True))
from partylinks.config import get_settings
st = get_settings()
st.sources[{name!r}] = PATCH["block"]
if PATCH["default_genres"] is not None:
    st.enrichment.source_default_genres[{name!r}] = PATCH["default_genres"]
for k, v in PATCH["genres"].items():
    if k in st.enrichment.genres:
        st.enrichment.genres[k] = v
for k, v in PATCH["declared_genres"].items():
    if k in st.enrichment.declared_genres:
        st.enrichment.declared_genres[k] = v
if {name!r} in PATCH["title_genres_only"] and {name!r} not in st.enrichment.title_genres_only:
    st.enrichment.title_genres_only.append({name!r})
code = base64.b64decode({check!r}).decode()
sys.argv = ["check_source.py", *sys.argv[1:]]
__file__ = "/tmp/check_source.py"
exec(compile(code, __file__, "exec"), {{"__name__": "__main__", "__file__": __file__}})
"""


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    print(build(sys.argv[1], sys.argv[2:]))
