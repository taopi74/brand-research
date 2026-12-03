"""Project persistence, search plans and preliminary evidence classification."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime
from difflib import SequenceMatcher
import json
import re
from pathlib import Path
import sqlite3
from urllib.parse import urlencode, urlsplit

from providers import ProviderError, abn_company_search, google_url, language_notes, public_url, search_google
from server import company_result, domain_result

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8"))
REGIONS = CATALOG["regions"]
SOCIAL = {
    "Instagram": ("instagram.com", "/{handle}"),
    "Facebook": ("facebook.com", "/{handle}"),
    "LinkedIn": ("linkedin.com", "/company/{handle}"),
    "TikTok": ("tiktok.com", "/@{handle}"),
}
MARKETS = {"Australia": "au", "Bangladesh": "bd", "USA": "us", "UK": "gb",
           "Canada": "ca", "UAE": "ae", "EU": "de", "India": "in"}
TRADEMARK_SITES = {
    "Australia": "ipaustralia.gov.au", "Bangladesh": "dpdt.gov.bd", "USA": "uspto.gov",
    "UK": "ipo.gov.uk", "Canada": "ised-isde.canada.ca", "UAE": "moet.gov.ae",
    "EU": "euipo.europa.eu", "India": "ipindia.gov.in",
}
VARIANTS = dict(zip("AEIOUVFKCSZYXGJBDT",
                    ("EI", "AI", "Y", "U", "O", "FW", "V", "CQ", "KS", "ZC", "S", "I", "KS", "J", "G", "P", "T", "D")))


class Project:
    def __init__(self, directory):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "research.sqlite3", timeout=15)
        self.db.execute("PRAGMA busy_timeout=15000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS project (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS results (
                name TEXT NOT NULL, category TEXT NOT NULL, check_key TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (name, category, check_key)
            );
        """)

    def read(self, key):
        row = self.db.execute("SELECT value FROM project WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def initialize(self, scope, names, mode, pool=None):
        values = {"scope": scope, "names": names, "mode": mode}
        if pool is not None:
            values["pool"] = pool
        with self.db:
            self.db.executemany("INSERT INTO project VALUES (?, ?)",
                                [(key, json.dumps(value, ensure_ascii=False)) for key, value in values.items()])

    def results(self):
        return {(name, category, key): json.loads(payload)
                for name, category, key, payload in self.db.execute("SELECT * FROM results")}

    def save(self, check, result):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO results VALUES (?, ?, ?, ?)",
                            (check["name"], check["category"], check["key"],
                             json.dumps(result, ensure_ascii=False)))


def split_list(value):
    return [part.strip() for part in value.split(",") if part.strip()]


def variants(name):
    values = dict.fromkeys(name[:i] + char + name[i + 1:]
                           for i, original in enumerate(name) for char in VARIANTS.get(original, ""))
    values.update(dict.fromkeys(name[:i] + name[i:i + 2][::-1] + name[i + 2:]
                               for i in range(len(name) - 1)))
    values.pop(name, None)
    return list(values)


SOUNDEX_GROUPS = {letter: str(index) for index, group in
                  enumerate(("BFPV", "CGJKQSXZ", "DT", "L", "MN", "R"), 1) for letter in group}


def soundex(name):
    letters = re.sub("[^A-Z]", "", name.upper())
    if not letters:
        return ""
    first, *rest = letters
    previous = SOUNDEX_GROUPS.get(first)
    digits = []
    for letter in rest:
        if letter in "HW":
            continue
        code = SOUNDEX_GROUPS.get(letter)
        if code and code != previous:
            digits.append(code)
        previous = code
    return (first + "".join(digits) + "000")[:4]


def check(name, category, key, label, query, source, method, market="us"):
    return dict(name=name, category=category, key=key, label=label, query=query,
                source=source, method=method, market=market)


def search_check(name, category, key, label, query, market="us"):
    return check(name, category, key, label, query, google_url(query), "google", market)


def plan(name, scope):
    word = f'"{name}"'
    spelling = " OR ".join(f'"{term}"' for term in variants(name)[:8])
    checks = [search_check(name, "Web", "web-exact", "Google · exact name", word)]
    sectors = CATALOG["industries"] if scope["sectors"] == CATALOG["initialScope"]["sectors"] else [
        value.strip() for value in re.split(r"[,\n]+", scope["sectors"]) if value.strip()]
    for index, industry in enumerate(sectors):
        query = f"{word} (" + " OR ".join(industry.split()) + ")"
        checks.append(search_check(name, "Web", f"web-{index}", industry, query))
    checks.append(search_check(name, "Web", "web-variants", "Google · spelling and sound variants",
                               f"({spelling}) (brand OR company OR trademark)" if spelling else word))
    for ext in split_list(scope["extensions"]):
        domain = f"{name.lower()}.{ext}"
        checks.append(check(name, "Domain", domain, domain, domain, "https://lookup.icann.org/en", "rdap"))

    extensions = split_list(scope["extensions"])
    if "com" in extensions:
        alternatives = [name.lower() + "group.com"]
        if "co" not in extensions:
            alternatives.append(name.lower() + ".co")
        for domain in alternatives:
            checks.append(check(name, "Domain", domain, domain + " (alternative)", domain,
                                "https://registry.co/list-of-registrars/" if domain.endswith(".co") else "https://lookup.icann.org/en",
                                "rdap-alternative"))

    for platform, (host, pattern) in SOCIAL.items():
        path = pattern.format(handle=name.lower())
        checks.append(check(name, "Social", platform, f"{platform} · {name.lower()}",
                            f"site:{host}{path} {word}", f"https://www.{host}{path}", "social"))

    queries = f"{word}, {', '.join(variants(name)[:8])}"
    for key, label, url in [("tm-wipo", "WIPO Global Brand Database", "https://branddb.wipo.int/"),
                            ("tm-madrid", "WIPO Madrid Monitor", "https://www3.wipo.int/madrid/monitor/en/")]:
        checks.append(check(name, "Trademark", key, label, queries, url, "registry"))
    for region, ip, ip_url, company, company_url in REGIONS:
        market = MARKETS[region]
        checks.append(check(name, "Trademark", f"tm-{region}", f"{region} · {ip}",
                            queries, ip_url, "registry", market))
        # Indexed pages are leads. The official registry check remains separate.
        query = f"({word} OR " + " OR ".join(f'"{value}"' for value in variants(name)[:3] or [name]) + ") "
        checks.append(search_check(name, "Trademark", f"tm-leads-{region}", f"{region} · indexed trademark leads",
                                   query + f"site:{TRADEMARK_SITES[region]} (trademark OR mark)", market))
        checks.append(check(name, "Company", f"company-{region}", f"{region} · {company}",
                            f'{word}, "{name} Group", "{name} Holdings"', company_url,
                            "companies-house" if region == "UK" else "registry", market))
        if region == "Australia":
            checks.append(check(name, "Company", "company-abn", "Australia · ABN Lookup",
                                name, "https://abr.business.gov.au/Search/Results?" + urlencode({"SearchText": name}),
                                "abn", market))
        checks.append(search_check(name, "Company", f"company-leads-{region}", f"{region} · indexed company leads",
                                   f'{word} (company OR group OR holdings) "{region}"', market))
    for language in split_list(scope["languages"]):
        checks.append(check(name, "Language", "lang-" + language, language,
                            f"{name} meaning, pronunciation and slang in {language}",
                            google_url(f"{name} meaning in {language}"), "language"))
    return checks


def noted(status, notes, records=None, source="", metrics=None):
    return {"status": status, "notes": notes, "records": records or [], "source": source,
            "metrics": metrics or {}, "date": datetime.now().astimezone().isoformat(timespec="seconds")}


def search_result(task):
    results = search_google(task["query"], task["market"])
    exact = re.compile(r"(?<![A-Za-z0-9])" + task["name"] + r"(?![A-Za-z0-9])", re.I)
    if task["method"] == "social":
        expected = urlsplit(task["source"])
        matches = []
        for result in results:
            url = urlsplit(result["url"])
            if (url.hostname.removeprefix("www.") == expected.hostname.removeprefix("www.") and
                    url.path.lower().rstrip("/") == expected.path.lower().rstrip("/")):
                matches.append(result)
        return noted("Indexed profile lead" if matches else "Unverified",
                     "Public profile URL appeared in search. Open it to confirm current use."
                     if matches else "No exact profile in these indexed results. Confirm on the platform.",
                     matches, task["source"], {"returned": len(results)})
    exact_titles = sum(bool(exact.search(result["title"])) for result in results)
    return noted("Search leads" if results else "Unverified",
                 f"{len(results)} organic links returned, including {exact_titles} titles with the exact name. "
                 "Review relevance. Result counts and indexed coverage do not establish availability.",
                 results, task["source"], {"returned": len(results), "exact_titles": exact_titles})


def run_task(task):
    try:
        if task["method"] in {"google", "social"}:
            return search_result(task)
        if task["method"] in {"rdap", "rdap-alternative"}:
            result = domain_result(task["query"])
            records = [{"url": result["source"], "title": task["query"], "record_id": result["record"]}] if result.get("record") else []
            return noted(result["status"], result["notes"], records, result["source"])
        if task["method"] == "abn":
            records = abn_company_search(task["name"])
            return noted("Registry leads" if records else "Unverified",
                         f"ABN Lookup returned {len(records)} usable names. Check exact, similar and historical entries. "
                         "Check registration eligibility separately in ASIC.", records, task["source"], {"returned": len(records)})
        if task["method"] == "companies-house":
            result = company_result(task["name"])
            if "matches" not in result:
                return noted("Unverified", result["notes"], source=task["source"])
            records = [{"url": item["url"], "title": item["name"], "record_id": item["number"],
                        "record_status": item["status"]} for item in result["matches"]]
            return noted("Registry leads" if records else "Unverified",
                         f"Companies House returned {result['total']} results for the base name. "
                         "Review exact and variant names and the registration details.", records, result["source"])
    except ProviderError as exc:
        return noted("Provider error", str(exc), source=task["source"])
    raise ValueError(f"Unhandled method {task['method']}")


def run_tasks(project, tasks, workers, refresh=False):
    existing = project.results()
    pending = []
    for task in tasks:
        prior = existing.get((task["name"], task["category"], task["key"]), {})
        if refresh or prior.get("status") in {None, "Provider error"} or (
                prior["status"] == "Unverified" and not prior["metrics"]):
            pending.append(task)
    if not pending:
        return
    if pending[0]["method"] in {"google", "social"}:
        probe = pending.pop(0)
        outcome = run_task(probe)
        project.save(probe, outcome)
        if outcome["status"] == "Provider error":
            print(outcome["notes"] + " Other Google checks were left pending.", flush=True)
            return
        print("  Google provider responded. First check saved.", flush=True)
    error_count = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_task, task): task for task in pending}
        for index, future in enumerate(as_completed(futures), start=1):
            task = futures[future]
            result = future.result()
            project.save(task, result)
            if result["status"] == "Provider error":
                error_count += 1
                if error_count == 1:
                    print(result["notes"], flush=True)
            if index % 20 == 0 or index == len(pending):
                print(f"  {index}/{len(pending)} checks saved; {error_count} provider errors", flush=True)


def run_languages(project, candidates, scope, refresh):
    existing = project.results()
    for name, pronunciation, _ in candidates:
        tasks = [task for task in plan(name, scope) if task["method"] == "language"]
        pending = [task for task in tasks if refresh or existing.get((name, "Language", task["key"]), {})
                   .get("status") in {None, "Provider error"}]
        if not pending:
            continue
        try:
            findings = language_notes(name, pronunciation, [task["label"] for task in pending])
        except ProviderError as exc:
            print(exc, flush=True)
            for task in pending:
                project.save(task, noted("Provider error", str(exc), source=task["source"]))
            return
        for task in pending:
            item = findings.get(task["label"].casefold())
            if item:
                signal = "AI concern lead" if item["signal"].strip().lower() == "possible concern" else "AI notes"
                notes = item["finding"][:1200] + " Confirm with a fluent reviewer."
            else:
                signal, notes = "Provider error", "Gemini omitted this language. Retry or review manually."
            project.save(task, noted(signal, notes, source=task["source"]))


def normalize(mark):
    return re.sub(r"[^A-Z0-9]", "", mark.upper())


def read_trademark_export(path):
    jurisdictions = {region[0].casefold(): region[0] for region in REGIONS}
    jurisdictions.update({"wipo": "wipo", "madrid": "madrid"})
    grouped = defaultdict(list)
    required = {"jurisdiction", "mark", "record_id", "status", "owner", "classes", "goods_services", "source_url"}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError("Trademark CSV needs columns: " + ", ".join(sorted(required)))
        for row in reader:
            clean = {key: (row.get(key) or "").strip() for key in required}
            jurisdiction = jurisdictions.get(clean["jurisdiction"].casefold())
            if not jurisdiction or not all(clean[field] for field in ("mark", "record_id", "status")) or not public_url(clean["source_url"]):
                raise ValueError(f"Trademark CSV row {reader.line_num} has an invalid jurisdiction, mark, ID, status or source.")
            mark = normalize(clean["mark"])
            words = frozenset(re.findall(r"[A-Z0-9]+", clean["mark"].upper()))
            grouped[jurisdiction].append((mark, words, soundex(mark), clean))
    if not grouped:
        raise ValueError("Trademark CSV has no records.")
    return grouped


def scan_trademarks(project, candidates, scope, path):
    grouped = read_trademark_export(path)
    for name, _, _ in candidates:
        alternatives = set(variants(name))
        phonetic = soundex(name)
        checks = {task["key"]: task for task in plan(name, scope) if task["method"] == "registry"}
        for region, records in grouped.items():
            task = checks[f"tm-{region}"]
            hits = []
            for mark, words, mark_sound, row in records:
                if not mark:
                    continue
                match = "Exact" if mark == name else "Exact word in longer mark" if name in words else ""
                if not match and abs(len(mark) - len(name)) <= 2:
                    if mark in alternatives:
                        match = "Spelling / sound variant"
                    elif len(name) >= 4 and SequenceMatcher(None, name, mark).ratio() >= .8:
                        match = "Similar spelling"
                    elif len(name) >= 4 and len(mark) >= 4 and phonetic[2:] != "00" and mark_sound == phonetic:
                        match = "Soundex lead"
                if match:
                    hits.append({"title": row["mark"], "url": row["source_url"], "record_id": row["record_id"],
                                 "record_status": row["status"], "owner": row["owner"],
                                 "goods": f"{row['classes']} {row['goods_services']}".strip(), "match": match})
            priority = ("Exact", "Exact word in longer mark", "Spelling / sound variant", "Similar spelling", "Soundex lead")
            hits.sort(key=lambda item: (priority.index(item["match"]), item["title"], item["record_id"]))
            project.save(task, noted("Export match leads" if hits else "Unverified",
                                     f"Compared {len(records)} records from the supplied export {path.name}. "
                                     f"Found {len(hits)} candidate matches. The first 25 are listed. Confirm related goods, status and coverage in the official register.",
                                     hits[:25], task["source"], {"matches": len(hits)}))


def project_view(project):
    scope, candidates = project.read("scope"), project.read("names")
    results = project.results()
    rows = []
    for index, (name, pronunciation, story) in enumerate(candidates):
        entries = []
        title_hits = set()
        exact = re.compile(r"(?<![A-Za-z0-9])" + name + r"(?![A-Za-z0-9])", re.I)
        web_passes = domain_hits = mark_hits = language_hits = domains_checked = exports_checked = 0
        for task in plan(name, scope):
            result = results.get((name, task["category"], task["key"]))
            entries.append({**task, "result": result})
            if not result:
                continue
            metrics = result["metrics"]
            if task["key"] in {"web-exact", "web-variants"} and "returned" in metrics:
                web_passes += 1
                title_hits.update(record["url"] for record in result["records"] if exact.search(record["title"]))
            domain_hits += task["key"] == name.lower() + ".com" and result["status"] == "Taken"
            domains_checked += task["method"] == "rdap" and result["status"] in {"Taken", "No registration record"}
            exports_checked += task["method"] == "registry" and "matches" in metrics
            mark_hits += metrics.get("matches", 0)
            language_hits += result["status"] == "AI concern lead"
        web_hits = len(title_hits)
        score = min(100, min(30, web_hits * 4) + 15 * domain_hits + min(45, mark_hits * 15) + min(10, 5 * language_hits))
        has_signal = web_passes or any(entry["result"] and (entry["result"]["status"] in
                     {"Taken", "No registration record", "Export match leads", "AI concern lead"}) for entry in entries)
        rows.append({"name": name, "pronunciation": pronunciation, "story": story, "entries": entries,
                     "score": score if has_signal else None, "order": index, "web_hits": web_hits,
                     "mark_hits": mark_hits, "language_hits": language_hits,
                     "coverage": (web_passes, domains_checked, exports_checked),
                     "initial_coverage": f"Web {web_passes}/2, RDAP {domains_checked}/{len(split_list(scope['extensions']))}, exports {exports_checked}/10"})
    rows.sort(key=lambda row: (tuple(-value for value in row["coverage"]), row["score"] is None,
                               row["score"] or 0, row["order"]))
    return scope, rows
