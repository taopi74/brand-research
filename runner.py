"""Start a full research run from the simple brief form and report its progress."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[a-z0-9-]{1,40}")
INDUSTRIES = {
    "Fashion & Apparel": ("apparel clothing fashion", "25 Apparel"),
    "Education & Consultancy": ("education consultancy", "41 Education"),
    "Logistics & Transportation": ("logistics transport", "39 Transport and logistics"),
    "Business Consultancy": ("business consultancy", "35 Business consultancy"),
    "Facilities Management": ("facilities management cleaning", "37 Cleaning"),
}
PERSONALITIES = ["Luxury & Premium", "Modern & Minimal", "Corporate & Professional", "Futuristic & Innovative"]
LENGTHS = ["3-6", "6-8"]
CULTURES = ["Bangladesh Heritage", "Ancient Civilization", "No Cultural Inspiration", "Abstract / Global"]
COUNTRIES = ["Bangladesh", "USA", "UK", "Australia", "Canada", "UAE", "EU", "India"]
EXTENSIONS = ["com", "com.au", "net", "org"]
DOWNLOADS = {"Brand_Research_Report.pdf", "Brand_Research_Database.xlsx", "Brand_Research_Report.txt",
             "workspace-backup.json", "names.json"}
LOCK = threading.Lock()
ACTIVE = {}


_QUOTA = {"at": 0.0, "left": None}


def serpapi_left():
    """Remaining SerpApi searches this month (the account endpoint does not use a search). Cached for a minute."""
    key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if not key:
        return None
    if time.time() - _QUOTA["at"] > 60:
        try:
            with urlopen(Request("https://serpapi.com/account.json?api_key=" + key), timeout=15) as response:
                _QUOTA["left"] = json.load(response).get("total_searches_left")
        except (OSError, ValueError):
            _QUOTA["left"] = None
        _QUOTA["at"] = time.time()
    return _QUOTA["left"]


def estimate_searches(count, industries, countries):
    return 2 * count + 5 * (industries + 4 + 2 * countries) + 1


def keep_awake(proc):
    """Free Render instances sleep without inbound traffic; ping our own URL while a run is active."""
    url = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not url:
        return
    while proc.poll() is None:
        try:
            urlopen(url + "/api/config", timeout=20).close()
        except OSError:
            pass
        time.sleep(240)


def config():
    return {"gemini": bool(os.environ.get("GEMINI_API_KEY")), "serpapi": bool(os.environ.get("SERPAPI_API_KEY")),
            "serpapi_left": serpapi_left(),
            "industries": list(INDUSTRIES), "personalities": PERSONALITIES, "lengths": LENGTHS,
            "cultures": CULTURES, "countries": COUNTRIES, "extensions": EXTENSIONS}


def pick(values, allowed, label):
    if not isinstance(values, list) or not values or not set(values) <= set(allowed):
        raise ValueError(f"Choose at least one {label}.")
    return [value for value in allowed if value in values]


def one(value, allowed, label):
    if value not in allowed:
        raise ValueError(f"Choose a {label}.")
    return value


def build_brief(form):
    if not isinstance(form, dict):
        raise ValueError("Send the form as JSON.")
    title = str(form.get("title", "")).strip() or "Global group brand naming"
    if len(title) > 150:
        raise ValueError("Keep the project title under 150 characters.")
    industries = pick(form.get("industries"), list(INDUSTRIES), "industry")
    count = form.get("count")
    if not isinstance(count, int) or not 30 <= count <= 50:
        raise ValueError("Choose between 30 and 50 names.")
    instructions = str(form.get("instructions", "")).strip()
    if len(instructions) > 800:
        raise ValueError("Keep additional instructions under 800 characters.")
    brief = {
        "title": title,
        "sectors": ", ".join(INDUSTRIES[item][0] for item in industries),
        "classes": " · ".join(INDUSTRIES[item][1] for item in industries)
                   + ". Confirm exact goods and services before filing.",
        "extensions": ", ".join(pick(form.get("extensions"), EXTENSIONS, "domain extension")),
        "style": {
            "personality": one(form.get("personality"), PERSONALITIES, "brand personality"),
            "length": one(form.get("length"), LENGTHS, "name length"),
            "culture": one(form.get("culture"), CULTURES, "cultural inspiration"),
            "countries": pick(form.get("countries"), COUNTRIES, "target country"),
            "instructions": instructions,
        },
    }
    return brief, count


def start(form):
    if not os.environ.get("GEMINI_API_KEY"):
        raise ValueError("Add GEMINI_API_KEY to .env and restart the server.")
    brief, count = build_brief(form)
    left = serpapi_left()
    needed = estimate_searches(count, len(form["industries"]), len(brief["style"]["countries"]))
    if left is not None and needed > left:
        raise ValueError(f"This brief needs about {needed} Google searches but only {left} are left on SerpApi "
                         "this month. Choose fewer names or countries, or upgrade the SerpApi plan.")
    with LOCK:
        if any(proc.poll() is None for proc in ACTIVE.values()):
            raise ValueError("A research run is already in progress. Wait for it to finish.")
        slug = re.sub(r"[^a-z0-9]+", "-", brief["title"].lower()).strip("-")[:40] or "brand"
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + slug
        folder = RUNS / run_id
        folder.mkdir(parents=True)
        (folder / "brief.json").write_text(json.dumps(brief, indent=2, ensure_ascii=False), encoding="utf-8")
        log = (folder / "run.log").open("w", encoding="utf-8")
        command = [sys.executable, "-u", str(ROOT / "main.py"), "--out", str(folder),
                   "--brief", str(folder / "brief.json"), "--count", str(count),
                   "--pool-size", str(min(200, count * 2))]
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
                                env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        ACTIVE[run_id] = proc

    def finish():
        code = proc.wait()
        log.close()
        (folder / "exit_code.txt").write_text(str(code), encoding="utf-8")

    threading.Thread(target=finish, daemon=True).start()
    threading.Thread(target=keep_awake, args=(proc,), daemon=True).start()
    return run_id


def folder_for(run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError("Unknown run.")
    folder = RUNS / run_id
    if not folder.is_dir():
        raise ValueError("Unknown run.")
    return folder


def summary(folder):
    """Ranked names from the finished project, grouped like the report."""
    from reports import shortlisted
    from research import Project, project_view

    project = Project(folder)
    try:
        _, rows = project_view(project)
        shortlist, deep, final, _ = shortlisted(project, rows, None)
    finally:
        project.db.close()

    def card(row):
        com = next((entry["result"] for entry in row["entries"] if entry["key"] == row["name"].lower() + ".com"), None)
        return {"name": row["name"], "pronunciation": row["pronunciation"], "story": row["story"],
                "score": row["score"], "com": (com or {}).get("status", "Pending")}

    finalists = {row["name"] for row in final}
    deep_names = {row["name"] for row in deep}
    return {"finalists": [card(row) for row in final],
            "deep": [card(row) for row in deep if row["name"] not in finalists],
            "shortlist": [card(row) for row in shortlist if row["name"] not in deep_names],
            "others": [row["name"] for row in rows if row not in shortlist]}


def status(run_id):
    folder = folder_for(run_id)
    proc = ACTIVE.get(run_id)
    exit_file = folder / "exit_code.txt"
    running = proc is not None and proc.poll() is None and not exit_file.exists()
    code = int(exit_file.read_text()) if exit_file.exists() else None
    log_path = folder / "run.log"
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines() if log_path.exists() else []
    result = {"id": run_id, "running": running, "exit_code": code, "log": lines[-30:],
              "files": sorted(name for name in DOWNLOADS if (folder / name).exists())}
    if code == 0:
        result["summary"] = summary(folder)
    return result


def download_path(run_id, name):
    if name not in DOWNLOADS:
        raise ValueError("Unknown file.")
    path = folder_for(run_id) / name
    if not path.is_file():
        raise ValueError("File not ready.")
    return path
