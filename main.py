"""Generate, screen and report global parent-brand candidates."""
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from providers import NAME, ProviderError, generate_names, load_environment, select_names
from research import CATALOG, Project, plan, project_view, run_languages, run_tasks, scan_trademarks, split_list

ROOT = Path(__file__).resolve().parent


STYLE_FIELDS = {"length", "personality", "culture", "instructions", "countries"}
REGION_NAMES = [region[0] for region in CATALOG["regions"]]


def read_style(custom):
    """Optional naming style from the simple form. Unknown or missing values fall back to defaults."""
    style = custom.pop("style", None) or {}
    if not isinstance(style, dict) or set(style) - STYLE_FIELDS:
        raise ValueError("Brief style may contain only: " + ", ".join(sorted(STYLE_FIELDS)))
    for key, value in style.items():
        if key == "countries":
            if not isinstance(value, list) or not value or not set(value) <= set(REGION_NAMES):
                raise ValueError("Brief countries must be a non-empty list from: " + ", ".join(REGION_NAMES))
        elif not isinstance(value, str) or len(value) > 1000:
            raise ValueError(f"Brief style field {key} must be text of at most 1000 characters.")
    return style


def read_scope(args):
    scope = {**CATALOG["initialScope"], "extensions": "com, com.au, net, org"}
    style = {}
    if args.brief:
        custom = json.loads(args.brief.read_text(encoding="utf-8"))
        if isinstance(custom, dict):
            style = read_style(custom)
        if not isinstance(custom, dict) or set(custom) - set(scope):
            raise ValueError("Brief JSON may contain only: " + ", ".join(scope))
        scope.update(custom)
    if any(not isinstance(value, str) or not value.strip() or len(value) > 3000 for value in scope.values()):
        raise ValueError("Brief fields must be non-empty text of at most 3000 characters.")
    for field, maximum in (("extensions", 12), ("languages", 20)):
        values = split_list(scope[field])
        if field == "extensions":
            values = [value.lower().lstrip(".") for value in values]
            if any(not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)?[a-z]{2,63}", value)
                   or any(len(label) < 2 for label in value.split(".")) for value in values):
                raise ValueError("Enter domain extensions such as com, com.au, net, org.")
        values = list(dict.fromkeys(values))
        if not 1 <= len(values) <= maximum:
            raise ValueError(f"Supply between 1 and {maximum} {field}.")
        scope[field] = ", ".join(values)
    return scope, style


def load_names(path, expected):
    values = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(values, list) or len(values) != expected:
        raise ValueError(f"The names JSON must contain exactly {expected} entries. Use --count to match its size.")
    result = {}
    for item in values:
        # The names.json export can be used as the input of another project.
        name, pronunciation, story = (item.get(key) for key in ("name", "pronunciation", "story")) if isinstance(item, dict) else ("", "", "")
        if not isinstance(name, str) or not name.isascii() or not NAME.fullmatch(name.upper()) or name.upper() in result:
            raise ValueError("Each imported name must be distinct and contain 3 to 8 ASCII letters.")
        if not isinstance(pronunciation, str) or not isinstance(story, str):
            raise ValueError("Each imported name needs a pronunciation and brand story field.")
        result[name.upper()] = (name.upper(), pronunciation[:120], story[:1500])
    return list(result.values())


def configure_project(args, project):
    mode = "Offline demo" if args.demo else "Local seed names" if args.seed else "Imported names" if args.names_file else "Gemini names"
    if project.read("names"):
        if args.brief or args.names_file or args.count is not None or args.pool_size is not None:
            raise ValueError("This output folder already has a project. Choose a new folder to change the brief or names.")
        if args.demo and project.read("mode") != mode:
            raise ValueError("Use a new output folder for the offline demo.")
        print("Resuming saved project.")
        return
    if args.pool_size is not None and mode != "Gemini names":
        raise ValueError("--pool-size applies only to Gemini generation.")
    count = args.count if args.count is not None else 40 if args.demo or args.seed else 50
    scope, style = read_scope(args)
    print(f"Phase 1. Preparing {count} names ({mode}).", flush=True)
    if args.names_file:
        names = load_names(args.names_file, count)
    elif args.demo or args.seed:
        seeds = CATALOG["seeds"]
        if count > len(seeds):
            raise ValueError("The local seed list has 40 names. Use --count 40 or Gemini.")
        names = seeds[:count]
    else:
        pool_size = args.pool_size or 150
        if pool_size < count:
            raise ValueError("--pool-size must be at least --count.")
        print(f"Generating {pool_size} raw concepts for creative selection.", flush=True)
        pool = generate_names(scope, pool_size, style)
        free = com_free([name for name, _, _ in pool])
        preferred = [row for row in pool if row[0] in free]
        others = [row for row in pool if row[0] not in free]
        print(f"{len(preferred)} of {len(pool)} ideas have no .com registration record.", flush=True)
        # Prefer ideas whose .com looks unregistered; fill up with the rest when there are too few.
        if len(preferred) >= count:
            names = select_names(preferred, scope, count, style)
        else:
            names = preferred + select_names(others, scope, count - len(preferred), style)
    project.initialize(scope, names, mode, pool if mode == "Gemini names" else None)
    if style:
        with project.db:
            project.db.execute("INSERT OR REPLACE INTO project VALUES (?, ?)", ("style", json.dumps(style)))


def com_free(names):
    """Names whose .com has no RDAP registration record (free, fast pre-check before selection)."""
    from concurrent.futures import ThreadPoolExecutor
    from server import domain_result
    print(f"Checking .com availability for {len(names)} ideas.", flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = pool.map(lambda name: domain_result(name.lower() + ".com")["status"], names)
    return {name for name, status in zip(names, statuses) if status == "No registration record"}


def in_countries(task, countries):
    """True unless the task belongs to a market the brief left out."""
    if not countries:
        return True
    if task["key"] == "company-abn":
        return "Australia" in countries
    region = next((name for name in REGION_NAMES if task["key"].endswith("-" + name)), None)
    return region is None or region in countries


def web_phase(project, args):
    print("Phase 2. Google search for exact names and spelling variants.", flush=True)
    if not os.environ.get("SERPAPI_API_KEY"):
        print("SERPAPI_API_KEY is missing. Google checks remain in the review queue.")
        return
    scope, names = project.read("scope"), project.read("names")
    tasks = [task for name, _, _ in names for task in plan(name, scope)
             if task["key"] in {"web-exact", "web-variants"}]
    run_tasks(project, tasks, args.workers, args.refresh)


def deep_phase(project, args):
    print("Phase 3. Domain, social, registry and linguistic screening.", flush=True)
    scope, names = project.read("scope"), project.read("names")
    countries = (project.read("style") or {}).get("countries")
    selected = None
    if args.deep_names:
        selected = list(dict.fromkeys(value.upper() for value in split_list(args.deep_names)))
        known = {name for name, _, _ in names}
        if len(selected) != 5 or not set(selected) <= known:
            raise ValueError("--deep-names requires exactly five distinct names from this project.")
    # .au registries allow very few lookups per day, so .au domains are checked for the top five only.
    domains = [task for name, _, _ in names for task in plan(name, scope)
               if task["method"] == "rdap" and not task["query"].endswith(".au")]
    run_tasks(project, domains, min(3, args.workers), args.refresh)
    if args.trademark_csv:
        scan_trademarks(project, names, scope, args.trademark_csv)
    registry_methods = {method for method, key in (("companies-house", "COMPANIES_HOUSE_API_KEY"),
                                                     ("abn", "ABN_LOOKUP_GUID")) if os.environ.get(key)}
    registry_tasks = [task for name, _, _ in names for task in plan(name, scope)
                      if task["method"] in registry_methods and in_countries(task, countries)]
    run_tasks(project, registry_tasks, args.workers, args.refresh)
    if args.initial_only:
        return
    _, ranked = project_view(project)
    selected = selected or project.read("deep") or [row["name"] for row in ranked[:5]]
    with project.db:
        project.db.execute("INSERT OR REPLACE INTO project VALUES (?, ?)", ("deep", json.dumps(selected)))
    candidates = [row for row in names if row[0] in selected]
    saved = project.results()
    alternatives = [task for name, _, _ in candidates
                    if saved.get((name, "Domain", name.lower() + ".com"), {}).get("status") != "No registration record"
                    for task in plan(name, scope) if task["method"] == "rdap-alternative"]
    run_tasks(project, alternatives, min(3, args.workers), args.refresh)
    au_domains = [task for name, _, _ in candidates for task in plan(name, scope)
                  if task["method"] == "rdap" and task["query"].endswith(".au")]
    run_tasks(project, au_domains, 1, args.refresh)
    if os.environ.get("SERPAPI_API_KEY"):
        tasks = [task for name, _, _ in candidates for task in plan(name, scope)
                 if in_countries(task, countries) and (task["method"] == "social" or (
                    task["method"] == "google" and task["key"] not in {"web-exact", "web-variants"}))]
        run_tasks(project, tasks, args.workers, args.refresh)
    else:
        print("Indexed registry and social leads remain in the review queue. Set SERPAPI_API_KEY to enable them.")
    if os.environ.get("GEMINI_API_KEY"):
        run_languages(project, candidates, scope, args.refresh)
    else:
        print("Linguistic checks remain in the review queue. Set GEMINI_API_KEY to generate preliminary notes.")


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", nargs="?", choices=("all", "1", "2", "3", "4"), default="all",
                        help="1 names, 2 Google search, 3 detailed screening, 4 reports")
    parser.add_argument("--out", type=Path, help="Project folder with a resumable SQLite database")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--demo", action="store_true", help="Offline example with pending checks")
    source.add_argument("--seed", action="store_true", help="Use local draft names and run configured live checks")
    source.add_argument("--names-file", type=Path, help="Import your own names from a names.json file")
    parser.add_argument("--count", type=int, choices=range(30, 51), metavar="30–50")
    parser.add_argument("--pool-size", type=int, choices=range(30, 201), metavar="30–200",
                        help="Size of the Gemini creative pool before selecting names (default 150)")
    parser.add_argument("--initial-only", action="store_true",
                        help="Run Phase 3 domain, UK/AU and supplied trademark data checks before choosing the deep five")
    parser.add_argument("--brief", type=Path, help="Override project scope with a JSON file")
    parser.add_argument("--trademark-csv", type=Path, help="Compare names with an authorized registry dataset")
    parser.add_argument("--deep-names", help="Five comma-separated candidate names for detailed screening")
    parser.add_argument("--reviewed", type=Path, help="Include evidence and selections from a browser backup in Phase 4")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=3, metavar="1–8")
    parser.add_argument("--refresh", action="store_true", help="Repeat successful checks in selected phases")
    return parser


def main():
    load_environment()
    args = make_parser().parse_args()
    directory = (args.out or ROOT / "runs" / ("demo" if args.demo else "brand-research")).resolve()
    project = None
    try:
        project = Project(directory)
        if args.phase in {"all", "1"}:
            configure_project(args, project)
        elif not project.read("names"):
            raise ValueError("Run Phase 1 or --demo first in this output folder.")
        offline = project.read("mode") == "Offline demo"
        if not offline:
            if args.phase in {"all", "2"}:
                web_phase(project, args)
            if args.phase in {"all", "3"}:
                deep_phase(project, args)
        elif args.phase in {"2", "3"}:
            print("Offline demo. All searches remain pending.")
        if args.phase in {"all", "4"}:
            from reports import write_reports
            print("Phase 4. Writing Excel, PDF, text and JSON outputs.", flush=True)
            write_reports(project, args.reviewed)
        elif args.phase == "1":
            from reports import write_names
            write_names(project)
        print(f"Project files are in {directory}")
        return 0
    except (OSError, ValueError, ProviderError, sqlite3.Error) as exc:
        print(f"Project stopped. {exc}", file=sys.stderr)
        return 1
    except ModuleNotFoundError as exc:
        print(f"Missing package {exc.name}. Install dependencies with setup.sh or pip install -r requirements.txt.")
        return 1
    finally:
        if project:
            project.db.close()


if __name__ == "__main__":
    raise SystemExit(main())
