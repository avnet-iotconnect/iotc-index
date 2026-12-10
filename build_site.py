#!/usr/bin/env python3
"""
build_site.py — reads the data/*.csv catalog and produces:
  - index.json   (what the page renders)
  - AUDIT.md     (gap report: missing boards, orphan boards, image gaps,
                  uncatalogued org repos, incomplete listings)

Source: data/listings.csv, data/boards.csv, data/resources.csv, data/config.csv
(each is one editable, git-diffable sheet — see data/README.md).

Run locally:           python build_site.py
In CI with live facts:  GITHUB_TOKEN=xxx python build_site.py
"""
import os, re, csv, json, sys, urllib.request, datetime

DATA  = os.environ.get("CATALOG_DIR", "data")
OUT   = os.environ.get("OUT_DIR", ".")
TOKEN = os.environ.get("GITHUB_TOKEN", "")

# Tidy a few legacy/free-text topic tags into the controlled vocabulary.
TOPIC_NORM = {
    "edge-ai": "edge-ai", "ev charging": "ev-charging", "fall_det": "fall-detection",
    "gesture_det": "gesture", "siren_det": "siren-detection", "human_activity": "human-activity",
    "uavoperations": "uav", "enviro-sense": "sensors", "lorawan": "lora",
}
# Topics dropped everywhere: every sample provides these, so they're noise as filters.
DROP_TOPICS = {"telemetry", "commands", "ota", "twin"}

def slug(s): return re.sub(r'[^a-z0-9]+', '-', str(s).lower()).strip('-') or "x"
def split(s): return [x.strip() for x in str(s or "").replace(";", ",").split(",") if x.strip()]

def read_csv(name):
    """Read data/<name>.csv -> (list of row-dicts, header list). Missing file -> ([], [])."""
    path = os.path.join(DATA, f"{name}.csv")
    if not os.path.exists(path):
        return [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        hdr = rd.fieldnames or []
        rows = [r for r in rd if any((v or "").strip() for v in r.values())]
    return rows, hdr

cfg = {r["Key"]: r["Value"] for r in read_csv("config")[0] if r.get("Key")}
ORG            = os.environ.get("ORG", cfg.get("ORG", "avnet-iotconnect"))
IMAGE_BASE     = cfg.get("IMAGE_BASE", "")
IMAGE_LOCAL    = cfg.get("IMAGE_LOCAL_BASE", "assets/boards/")
BRAND_BASE     = cfg.get("BRAND_BASE", "assets/brand/")
DEFAULT_STATUS = cfg.get("DEFAULT_STATUS", "beta")
PAGES_URL      = cfg.get("PAGES_URL", "")

def resolve_image(v):
    if not v: return None
    s = str(v).strip()
    if re.match(r'^(https?:|data:|//)', s): return s
    return (IMAGE_BASE or "") + s

# Silicon vendors with brand logos shown in the partner showcase.
PARTNER_LOGO = {
    "STMicroelectronics": "st-logo.png", "Infineon": "infineon-logo.png",
    "Microchip": "microchip-logo.png", "NXP": "nxp-logo.png", "Renesas": "renesas-logo.png",
    "AMD": "amd-logo.svg", "NVIDIA": "nvidia-logo.svg", "Intel": "intel-logo.svg",
    "Qualcomm": "qualcomm-logo.svg",
}
# ---------- Resources ----------
res_rows, _ = read_csv("resources")
res_by_board = {}     # pn(lower) -> [ {kind,title,url} ]
res_by_mfr   = {}     # manufacturer -> [ {kind,title,url} ]
for r in res_rows:
    ref = str(r.get("Ref") or "").strip()
    url = str(r.get("URL") or "").strip()
    if not ref or not url: continue
    item = {"kind": str(r.get("Kind") or "doc").strip().lower(),
            "title": str(r.get("Title") or "").strip(), "url": url}
    if str(r.get("RefType") or "board").strip().lower() == "manufacturer":
        res_by_mfr.setdefault(ref, []).append(item)
    else:
        res_by_board.setdefault(ref.lower(), []).append(item)

# ---------- Boards ----------
brows, _ = read_csv("boards")
board_defs = {}; boards_by_pn = {}; boards_by_name = {}
for row in brows:
    if str(row.get("Include") or "yes").lower() == "no": continue
    pn = str(row.get("Part Number") or "").strip()
    nm = str(row.get("Board Name") or "").strip()
    if not (pn or nm): continue
    sg = slug(pn or nm)
    quals = []
    if str(row.get("AWS Qualified") or "").lower() == "yes": quals.append("AWS Qualified")
    if str(row.get("Greengrass") or "").lower() == "yes": quals.append("Greengrass")
    img_local = str(row.get("Image Local") or "").strip()
    res = sorted(res_by_board.get(pn.lower(), []),
                 key=lambda x: ["buy","quickstart","developer","demo","webinar","video","blog","doc","info"].index(x["kind"])
                 if x["kind"] in ["buy","quickstart","developer","demo","webinar","video","blog","doc","info"] else 99)
    buy = next((x["url"] for x in res if x["kind"] == "buy"), None)
    integrator = str(row.get("Manufacturer") or "Other").strip()
    silicon = str(row.get("Silicon") or "").strip() or integrator   # vendor = silicon (chip maker)
    maker = integrator.split(" / ")[0].strip() or integrator        # board maker / integrator (e.g. "Tria")
    d = {"slug": sg, "vendor": silicon, "integrator": integrator, "maker": maker,
         "name": nm or pn, "partNumber": pn,
         "image": resolve_image(row.get("Image File")),
         "imageLocal": (IMAGE_LOCAL + img_local) if img_local else None,
         "link": str(row.get("Product Link") or "").strip() or None,
         "buy": buy, "qualifications": quals, "tags": split(row.get("Tags")),
         "resources": res}
    board_defs[sg] = d
    if pn: boards_by_pn[pn.lower()] = sg
    if nm: boards_by_name[nm.lower()] = sg

# ---------- Models (AI/ML model registry) ----------
mrows, _ = read_csv("models")
model_defs = {}   # slug -> {slug,name,task,framework,vendor,source,link}
for row in mrows:
    if str(row.get("Include") or "yes").lower() == "no": continue
    mid = str(row.get("Model") or "").strip()
    if not mid: continue
    model_defs[mid] = {
        "slug": mid, "name": str(row.get("Display Name") or mid).strip(),
        "task": str(row.get("Task") or "").strip(),
        "framework": str(row.get("Framework") or "").strip(),
        "vendor": str(row.get("Vendor") or "").strip(),
        "source": str(row.get("Source") or "").strip(),
        "link": str(row.get("Link") or "").strip() or None,
    }
unknown_models = {}   # bad model ref -> {listing names} (surfaced in AUDIT)

# ---------- Listings ----------
lrows, _ = read_csv("listings")
missing_boards = {}
def resolve_ref(ref, listing_name):
    k = ref.lower()
    if k in boards_by_pn:  return boards_by_pn[k]
    if k in boards_by_name: return boards_by_name[k]
    missing_boards.setdefault(ref, set()).add(listing_name)
    sg = "x-" + slug(ref)
    board_defs.setdefault(sg, {"slug": sg, "vendor": "Other", "integrator": "Other", "maker": "Other", "name": ref, "partNumber": "",
                               "image": None, "imageLocal": None, "link": None, "buy": None,
                               "qualifications": [], "tags": [], "resources": []})
    return sg

def resolve_listing_image(v):
    if not v: return None
    s = str(v).strip()
    if not s: return None
    if re.match(r'^(https?:|data:|//|assets/|\./)', s): return s
    return resolve_image(s)   # bare filename -> Azure board host (fallback)

def gallery(v):
    """Pipe-separated media URLs (Dashboards / Photos columns) -> resolved list."""
    return [u for u in (resolve_listing_image(x) for x in str(v or "").split("|")) if u]

listings = []
catalogued_repos = set()   # every repo with a row (incl. Include=no) — acknowledged, so not "uncatalogued"
for row in lrows:
    if not row.get("Name"): continue
    if row.get("Repo"): catalogued_repos.add(str(row.get("Repo")).strip())
    if str(row.get("Include") or "yes").lower() == "no": continue
    name = str(row.get("Name")).strip()
    refs = [resolve_ref(r, name) for r in split(row.get("Boards"))]
    mids = []
    for mid in split(row.get("Models")):
        if mid in model_defs:
            mids.append(mid)
        else:
            unknown_models.setdefault(mid, set()).add(name)
    listings.append({
        "models": mids,
        "name": name, "repo": (str(row.get("Repo")).strip() or None) if row.get("Repo") else None,
        "category": str(row.get("Type") or "uncategorized").strip().lower(),
        "status": str(row.get("Status") or DEFAULT_STATUS).strip().lower(),
        "languages": split(row.get("Languages")),
        "features": sorted({TOPIC_NORM.get(t.lower(), t.lower()) for t in split(row.get("Topics"))} - DROP_TOPICS),
        "boards": refs, "description": str(row.get("Description") or "").strip(),
        "url": (str(row.get("Link")).strip() or None) if row.get("Link") else None,
        "image": resolve_listing_image(row.get("Image")),
        "dashboards": gallery(row.get("Dashboards")),   # /IOTCONNECT cloud screenshots
        "photos": gallery(row.get("Photos")),           # real hardware-in-action photos
        "overlay": resolve_listing_image(row.get("Overlay")),   # small top-right corner badge image
    })

# ---------- live GitHub facts ----------
def gh_get(path):
    req = urllib.request.Request("https://api.github.com" + path,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "iotc-index",
                 **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {})})
    with urllib.request.urlopen(req, timeout=30) as r: return json.load(r)

facts = {}; org_repos = []
try:
    page = 1
    while True:
        batch = gh_get(f"/orgs/{ORG}/repos?per_page=100&page={page}&type=public&sort=updated")
        org_repos += batch
        if len(batch) < 100: break
        page += 1
    for r in org_repos:
        facts[r["name"]] = {"description": r.get("description") or "",
                            "languages": [r["language"]] if r.get("language") else [],
                            "stars": r.get("stargazers_count", 0), "updated": r.get("updated_at"),
                            "archived": r.get("archived")}
except Exception as e:
    print(f"[info] GitHub facts unavailable ({e}); using workbook data only.", file=sys.stderr)

# latest GitHub release tag per listing repo — shown on cards in place of a status label
# (no release -> no label). Needs a token; without one, no tags are emitted.
n_rel = 0
if TOKEN:
    for repo in sorted({L["repo"] for L in listings if L["repo"]}):
        try:
            tag = (gh_get(f"/repos/{ORG}/{repo}/releases/latest") or {}).get("tag_name")
            if tag:
                facts.setdefault(repo, {})["release"] = tag; n_rel += 1
        except Exception:
            pass   # 404 = repo has no published release
    print(f"[info] release tags: {n_rel} repos have a GitHub release.", file=sys.stderr)

# ---------- GitHub link-rot check ----------
# Repos rename branches and move files; the catalog can't know. Every github.com /
# raw.githubusercontent.com URL in the catalog is resolved against the API so dead links
# surface in AUDIT.md on the next (weekly) build instead of as 404s in the board drawer.
# Needs a token; only hard 404s are reported (transient/network errors are ignored).
broken_links = []
if TOKEN:
    import concurrent.futures, urllib.error, urllib.parse

    def _gh_api_for(u):
        u = re.sub(r'[#?].*$', '', u.strip())
        m = re.match(r'https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$', u)
        if m:
            o, r, b, p = m.groups()
            return f"/repos/{o}/{r}/contents/{urllib.parse.quote(urllib.parse.unquote(p))}?ref={b}"
        m = re.match(r'https://github\.com/([^/]+)/([^/]+?)(?:\.git)?'
                     r'(?:/(?:blob|tree|raw)/([^/]+)(?:/(.*))?)?/?$', u)
        if not m:
            return None   # releases/wiki/issues pages etc. — not checkable this way
        o, r, b, p = m.groups()
        if not b: return f"/repos/{o}/{r}"
        if p: return f"/repos/{o}/{r}/contents/{urllib.parse.quote(urllib.parse.unquote(p.rstrip('/')))}?ref={b}"
        return f"/repos/{o}/{r}/branches/{b}"

    _targets = {}   # url -> "who references it"
    def _tgt(v, label):
        for u in (v if isinstance(v, list) else [v]):
            if u and isinstance(u, str) and ("github.com" in u or "githubusercontent.com" in u):
                _targets.setdefault(u, label)
    for L in listings:
        _tgt(L.get("url"), f'{L["name"]} · link')
        _tgt(L.get("image"), f'{L["name"]} · image')
        _tgt(L.get("overlay"), f'{L["name"]} · overlay')
        _tgt(L.get("dashboards"), f'{L["name"]} · dashboards')
        _tgt(L.get("photos"), f'{L["name"]} · photos')
    for rr in res_rows:
        _tgt(str(rr.get("URL") or ""), f'{rr.get("Ref")} · {str(rr.get("Kind") or "").strip()} resource')
    for d in board_defs.values():
        if d["slug"].startswith("x-"): continue
        _tgt(d.get("image"), f'{d["name"]} · board image')
        _tgt(d.get("link"), f'{d["name"]} · product link')

    def _check(u):
        api = _gh_api_for(u)
        if not api: return None
        try:
            gh_get(api); return None
        except urllib.error.HTTPError as e:
            return (_targets[u], u) if e.code == 404 else None
        except Exception:
            return None
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        broken_links = sorted(x for x in ex.map(_check, sorted(_targets)) if x)
    print(f"[info] link check: {len(_targets)} GitHub links, {len(broken_links)} broken.", file=sys.stderr)

# ---------- assemble index ----------
def board_ref(sg):
    b = board_defs[sg]
    o = {"slug": sg, "vendor": b["vendor"], "name": b["name"], "maker": b.get("maker", b["vendor"])}
    integ = b.get("integrator", b["vendor"])
    if integ and integ != b["vendor"]: o["integrator"] = integ
    if b.get("partNumber"): o["partNumber"] = b["partNumber"]
    if b.get("image"): o["image"] = b["image"]
    if b.get("imageLocal"): o["imageLocal"] = b["imageLocal"]
    return o

def model_ref(mid):
    m = model_defs[mid]
    return {"slug": m["slug"], "name": m["name"], "task": m["task"],
            "framework": m["framework"], "vendor": m["vendor"], "link": m["link"]}

out = []; used_repos = set()
for L in listings:
    live = facts.get(L["repo"]) if L["repo"] else None
    if L["repo"]: used_repos.add(L["repo"])
    boards = [board_ref(s) for s in L["boards"]]
    base = {"repo": L["repo"],
            "url": L["url"] or (f'https://github.com/{ORG}/{L["repo"]}' if L["repo"] else None),
            "displayName": L["name"], "description": L["description"] or (live or {}).get("description", ""),
            "category": L["category"], "status": L["status"],
            "release": (live or {}).get("release"),
            "languages": L["languages"] or (live or {}).get("languages", []),
            "features": L["features"], "stars": (live or {}).get("stars", 0),
            "updated": (live or {}).get("updated", "2026-06-01T00:00:00Z"),
            "image": L["image"], "dashboards": L["dashboards"], "photos": L["photos"],
            "models": [model_ref(m) for m in L["models"]],
            "described": bool(L["description"] or L["repo"]), "hidden": False}
    if L["category"] == "sample" and len(boards) > 1:
        for b in boards:
            out.append({**base, "id": f'{slug(L["name"])}::{b["slug"]}', "boards": [b],
                        "board": b, "manufacturers": [b["vendor"]], "makers": [b.get("maker", b["vendor"])]})
    else:
        out.append({**base, "id": slug(L["name"]), "boards": boards,
                    "board": boards[0] if boards else None,
                    "manufacturers": sorted({b["vendor"] for b in boards}) if boards else [],
                    "makers": sorted({b.get("maker", b["vendor"]) for b in boards}) if boards else []})

# Guarantee globally-unique ids. Same-named single-board listings (authored as
# separate per-board rows) would otherwise both take the bare slug(name) id and
# collide in the front end's last-wins repoById map -> clicking any of them opens
# the wrong drawer. First occurrence keeps the clean slug (so existing
# #demo/<id> deep-links are preserved); colliders gain a ::boardslug suffix
# (matching the multi-board convention), with a -N counter as a final backstop.
seen = {}
for r in out:
    i = r["id"]
    if i not in seen:
        seen[i] = 1; continue
    b = r.get("board")
    cand = f'{i}::{b["slug"]}' if b and b.get("slug") else i
    if cand in seen:
        n = 2
        while f'{cand}-{n}' in seen: n += 1
        cand = f'{cand}-{n}'
    r["id"] = cand; seen[cand] = 1
assert len({r["id"] for r in out}) == len(out), "duplicate listing ids after de-collision"

vis = [r for r in out if not r["hidden"]]
mfrs = sorted({m for r in vis for m in r["manufacturers"] if m and m != "Other"})
used_slugs = {b["slug"] for r in vis for b in r["boards"]}

# how many listings target each board
board_listings = {}
for r in vis:
    for b in r["boards"]:
        board_listings[b["slug"]] = board_listings.get(b["slug"], 0) + 1

# full board registry: every catalogued board (used + orphan), with resources/buy/detail.
# Skip "dead-end" virtual boards (no image, no buy, no resources, no product link) so the
# gallery never shows a fully blank card; listing references to them still resolve.
def dead_end(b):
    return not (b.get("image") or b.get("imageLocal") or b.get("buy") or b.get("link") or b.get("resources"))
busd = []
for sg in sorted([s for s in board_defs if not s.startswith("x-")],
                 key=lambda s: board_defs[s]["name"].lower()):
    b = board_defs[sg]
    if dead_end(b):
        continue
    rec = {k: b[k] for k in ["slug","vendor","name","partNumber","image","imageLocal",
                             "link","buy","qualifications","tags","resources"]}
    rec["integrator"] = b.get("integrator", b["vendor"])
    rec["maker"] = b.get("maker", b["vendor"])
    rec["listings"] = board_listings.get(sg, 0)
    busd.append(rec)

# topic facet (frequency) — features are already cleaned of DROP_TOPICS upstream
CAP = set()
tagcount = {}
for r in vis:
    for t in r["features"]:
        if t.lower() in CAP: continue
        tagcount[t] = tagcount.get(t, 0) + 1
topics = [{"tag": t, "count": c} for t, c in
          sorted(tagcount.items(), key=lambda kv: (-kv[1], kv[0]))]

# AI-model facet (frequency of models across visible listings) — powers the Model
# filter and model search; also gives each in-use model its board/example reach.
modelcount = {}
for r in vis:
    for m in r["models"]:
        modelcount[m["slug"]] = modelcount.get(m["slug"], 0) + 1
models_facet = [{"model": s, "name": model_defs[s]["name"], "task": model_defs[s]["task"],
                 "framework": model_defs[s]["framework"], "vendor": model_defs[s]["vendor"],
                 "link": model_defs[s]["link"], "count": c}
                for s, c in sorted(modelcount.items(), key=lambda kv: (-kv[1], kv[0])) if s in model_defs]

# board-maker facet = integrators only (makers that build on someone else's silicon),
# so you can slice by Tria / Advantech / Seeed… as well as by silicon vendor.
makers = sorted({b["maker"] for b in busd if b["maker"] != b["vendor"] and b["maker"] != "Other"})

# partner showcase metadata
boardcount = {}; listingcount = {}
for b in busd: boardcount[b["vendor"]] = boardcount.get(b["vendor"], 0) + 1
for r in vis:
    for m in r["manufacturers"]: listingcount[m] = listingcount.get(m, 0) + 1
partners = []
for m in sorted(set(list(boardcount) + list(listingcount))):
    if m == "Other": continue
    info = next((x["url"] for x in res_by_mfr.get(m, []) if x["kind"] == "info"), None)
    partners.append({"name": m, "slug": slug(m),
                     "logo": (BRAND_BASE + PARTNER_LOGO[m]) if m in PARTNER_LOGO else None,
                     "info": info, "boards": boardcount.get(m, 0), "listings": listingcount.get(m, 0)})

# ---------- Avnet entity line cards (per-distributor scoped views) ----------
# key, display name, tagline, logo, column in data/manufacturers-by-entity.csv
ENTITY_CFG = [
    ("newark", "Newark", "element14 · Americas", "assets/entities/newark.png", "Newark"),
    ("farnell", "Farnell", "element14 · UK & Europe", "assets/entities/farnell.png", "Farnell"),
    ("element14", "element14", "Asia Pacific", "assets/entities/element14.svg", "Element 14"),
    ("silica", "Avnet Silica", "EMEA", "assets/entities/silica.png", "Silica"),
    ("avnet-americas", "Avnet Americas", "Americas", "assets/entities/avnet.png", "Avnet Americas"),
    ("avnet-apac", "Avnet APAC", "Asia Pacific", "assets/entities/avnet.png", "Avnet Asia"),
    ("ebv", "EBV Elektronik", "EMEA", "assets/entities/ebv.png", "EBV"),
    ("abacus", "Avnet Abacus", "EMEA", "assets/entities/abacus.png", "Abacus"),
]
# catalog vendor / maker name -> manufacturer name in the line-card matrix
ENTITY_ALIAS = {
    "STMicroelectronics": "STMicroelectronics", "Infineon": "Infineon", "Microchip": "Microchip",
    "NXP": "NXP", "Renesas": "Renesas", "AMD": "AMD", "Intel": "Intel", "Nordic": "Nordic Semiconductor",
    "Broadcom": "Broadcom", "Semtech": "Semtech", "Qualcomm": "Qualcomm RF360",
    "Tria": "Avnet", "Advantech": "Advantech", "Seeed Studio": "Seeed Studio", "ADLINK": "ADLINK Technology",
    "Asus": "ASUS", "Dell": "Dell Technologies", "Arduino": "Arduino", "Raspberry Pi": "Raspberry Pi",
}
def load_entities():
    path = os.path.join(DATA, "manufacturers-by-entity.csv")
    if not os.path.exists(path): return []
    rowsby = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rowsby[str(row.get("Manufacturer") or "").strip().lower()] = row
    out = []
    for key, name, tagline, logo, col in ENTITY_CFG:
        vendors = sorted(cat for cat, csvname in ENTITY_ALIAS.items()
                         if (rowsby.get(csvname.lower(), {}).get(col) or "").strip().upper() == "X")
        out.append({"key": key, "name": name, "tagline": tagline, "logo": logo, "vendors": vendors})
    return out
entities = load_entities()

n_guides = sum(len([x for x in b["resources"] if x["kind"] in ("quickstart","developer")]) for b in busd)
n_demos  = sum(len([x for x in b["resources"] if x["kind"] == "demo"]) for b in busd)

index = {
    "org": ORG, "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "pagesUrl": PAGES_URL, "imageBase": IMAGE_BASE, "imageLocalBase": IMAGE_LOCAL, "brandBase": BRAND_BASE,
    "partners": partners, "entities": entities,
    "facets": {"manufacturers": mfrs, "makers": makers, "topics": topics, "models": models_facet, "boards": busd},
    "counts": {"total": len(vis), "manufacturers": len(mfrs), "boards": len(busd),
               "sdks": sum(1 for r in vis if r["category"] in ("sdk","library")),
               "tools": sum(1 for r in vis if r["category"] == "tool"),
               "examples": sum(1 for r in vis if r["category"] == "sample"),
               "models": len(models_facet),
               "guides": n_guides, "demos": n_demos,
               "partners": sum(1 for p in partners if p["logo"])},
    "repos": out,
}
def write_stable(path, new_text, ts_re):
    """Write new_text, but if the only difference from the existing file is the
    timestamp (matched by ts_re), leave the file untouched. Keeps generated
    artifacts byte-identical when nothing real changed, so CI commits nothing."""
    if os.path.exists(path):
        old = open(path, encoding="utf-8").read()
        if re.sub(ts_re, "TS", old) == re.sub(ts_re, "TS", new_text):
            return False
    open(path, "w", encoding="utf-8").write(new_text)
    return True

os.makedirs(OUT, exist_ok=True)
index_text = json.dumps(index, indent=2, ensure_ascii=False)
changed_index = write_stable(os.path.join(OUT, "index.json"), index_text, r'"generated": "[^"]*"')

# ---------- AUDIT ----------
orphan = [d for s, d in board_defs.items() if not s.startswith("x-") and s not in used_slugs]
no_image = [d for s, d in board_defs.items()
            if not s.startswith("x-") and not d.get("image") and not d.get("imageLocal")]
uncatalogued = [r for r in org_repos if not r.get("archived") and r["name"] not in catalogued_repos] if org_repos else []
incomplete = [L["name"] for L in listings
              if (L["category"] == "sample" and not L["features"]) or (not L["description"] and not L["repo"])]

A = ["# /IOTCONNECT Index — Audit Report", "",
     f"_Generated {index['generated']}_  ·  {len(vis)} listings · {len(busd)} boards "
     f"({len(used_slugs)} in use) · {len(mfrs)} manufacturers · {len(res_rows)} resources", "",
     "## ⚠ Boards referenced but missing from the Boards sheet"]
if missing_boards:
    for ref, who in sorted(missing_boards.items()):
        A.append(f"- **{ref}** — referenced by: {', '.join(sorted(who))}")
else:
    A.append("- none — every referenced board is defined.")
A += ["", "## Boards with no image (Azure or local)"]
A += [f"- {d['vendor']} · {d['name']} ({d.get('partNumber') or 'no PN'})" for d in no_image] or ["- none."]
A += ["", "## Boards not used by any listing (orphans)"]
A += [f"- {d['vendor']} · {d['name']} ({d.get('partNumber') or 'no PN'})" for d in orphan] or ["- none."]
A += ["", "## Org repos with no listing (candidates to add)"]
if org_repos:
    A += [f"- {r['name']} — {r.get('description') or 'no description'}" for r in uncatalogued] or ["- none — every public repo has a listing."]
else:
    A.append("- (run with GITHUB_TOKEN to detect uncatalogued repos)")
A += ["", "## ⚠ Broken GitHub links (404)"]
if TOKEN:
    A += [f"- {label}: {u}" for label, u in broken_links] or ["- none — every GitHub link resolves."]
else:
    A.append("- (run with GITHUB_TOKEN to check links)")
A += ["", "## Listings missing description or topics"]
A += [f"- {n}" for n in incomplete] or ["- none."]
orphan_models = [model_defs[m]["name"] for m in model_defs if m not in modelcount]
A += ["", "## ⚠ Listings referencing an undefined model"]
if unknown_models:
    for ref, who in sorted(unknown_models.items()):
        A.append(f"- **{ref}** — referenced by: {', '.join(sorted(who))}")
else:
    A.append("- none — every referenced model is defined.")
A += ["", "## Models with no example (candidates to map or drop)"]
A += [f"- {n}" for n in sorted(orphan_models)] or ["- none — every model powers at least one example."]
changed_audit = write_stable(os.path.join(OUT, "AUDIT.md"), "\n".join(A) + "\n", r'_Generated \S+Z_')

print(f"index.json: {len(vis)} listings, {len(mfrs)} manufacturers, {len(busd)} boards, "
      f"{len(res_rows)} resources, {n_guides} guides, {n_demos} demos")
print(f"AUDIT: {len(missing_boards)} missing-board refs, {len(no_image)} no-image, {len(orphan)} orphan, "
      f"{len(uncatalogued)} uncatalogued repos, {len(incomplete)} incomplete listings, "
      f"{len(models_facet)} models in use, {len(unknown_models)} bad model refs, "
      f"{len(broken_links)} broken links")
print("changed: " + (", ".join(f for f, c in [("index.json", changed_index), ("AUDIT.md", changed_audit)] if c)
                     or "nothing (timestamp-only; no rewrite)"))
