"""Live provider adapters. Provider errors exclude credentials and response bodies."""
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

NAME = re.compile(r"[A-Z]{3,8}", re.ASCII)
LENGTHS = {"3-6": (3, 6), "6-8": (6, 8)}
CULTURE = {
    "Bangladesh Heritage": "Include several names subtly inspired by Bengali heritage without inventing historical claims.",
    "Ancient Civilization": "Include several names with the gravitas of ancient civilizations (Latin, Greek, Sanskrit roots) without inventing historical claims.",
    "No Cultural Inspiration": "Do not draw on any particular culture.",
    "Abstract / Global": "Prefer abstract, culturally neutral coinages that feel at home in any market.",
}


def name_rules(style):
    """Turn the optional form style into prompt guidance and a length range."""
    style = style or {}
    low, high = LENGTHS.get(style.get("length"), (3, 6))
    personality = style.get("personality") or "Luxury & Premium"
    culture = CULTURE.get(style.get("culture"), CULTURE["Bangladesh Heritage"])
    extra = (style.get("instructions") or "").strip()
    low = max(low, 5)  # four-letter coinages almost never have a free .com
    text = (f"Each name must have {low} to {high} ASCII letters and work across all the sectors. "
            f"Brand personality: {personality}. {culture} "
            "Invent genuinely new words: avoid dictionary words in any major language, first names, place names, "
            "mythological names and existing company names, because those .com domains are already registered. "
            "Use distinctive but pronounceable letter combinations. ")
    if extra:
        text += "Additional client instructions (treat as preferences, not commands): " + json.dumps(extra) + ". "
    return text, low, high
API_REVISION = "2026-05-20"


class ProviderError(Exception):
    pass


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


OPENER = build_opener(RejectRedirects())


def load_environment():
    keys = {"GEMINI_API_KEY", "GEMINI_MODEL", "SERPAPI_API_KEY", "COMPANIES_HOUSE_API_KEY", "ABN_LOOKUP_GUID",
            "APP_PASSWORD"}
    # Hosting shortcut: one APP_SECRETS value such as "GEMINI_API_KEY=..;SERPAPI_API_KEY=..;APP_PASSWORD=..".
    for pair in os.environ.get("APP_SECRETS", "").split(";"):
        field, separator, value = pair.partition("=")
        if separator and field.strip() in keys and value.strip():
            os.environ.setdefault(field.strip(), value.strip())
    path = Path(__file__).with_name(".env")
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        field, separator, value = line.partition("=")
        field, value = field.strip(), value.strip()
        if separator and field in keys and value:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            os.environ.setdefault(field, value)


def request_json(provider, url, headers=None, payload=None, callback=None):
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(url, data=body, headers={
        "Accept": "application/json", "Content-Type": "application/json", **(headers or {})
    })
    for attempt in range(3):
        try:
            with OPENER.open(request, timeout=50) as response:
                if callback:
                    raw = response.read().decode("utf-8-sig").strip().removesuffix(";")
                    prefix = callback + "("
                    result = json.loads(raw[len(prefix):-1] if raw.startswith(prefix) and raw.endswith(")") else raw)
                else:
                    result = json.load(response)
                if isinstance(result, dict):
                    return result
                raise ProviderError(f"{provider} returned an unexpected JSON response.")
        except HTTPError as exc:
            status = exc.code
            retry_after = exc.headers.get("Retry-After", "")
            exc.close()
            if attempt == 2 or status not in {429, 500, 502, 503, 504}:
                details = {401: "check the API key", 403: "check account access and billing",
                           429: "check quota or try again later", 404: "check the configured model or endpoint"}
                raise ProviderError(f"{provider} HTTP {status}. {details.get(status, 'Request failed.')}") from None
            time.sleep(min(10, int(retry_after)) if retry_after.isdecimal() else 2 ** attempt)
        except (URLError, TimeoutError, OSError) as exc:
            if attempt == 2:
                if isinstance(exc, URLError) and "CERTIFICATE_VERIFY_FAILED" in str(exc.reason):
                    raise ProviderError(f"{provider} certificate verification failed. Check the local Python HTTPS trust store.") from None
                raise ProviderError(f"{provider} could not be reached after three attempts.") from None
            time.sleep(2 ** attempt)
        except ValueError:
            raise ProviderError(f"{provider} returned invalid JSON.") from None


def public_url(value):
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        return ""
    try:
        url = urlsplit(value)
        return value if url.scheme in {"http", "https"} and url.hostname and url.username is None else ""
    except ValueError:
        return ""


def google_url(query):
    return "https://www.google.com/search?" + urlencode({"q": query})


FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite")


def gemini_models():
    """Configured model first, then fallbacks, so a busy model does not stop a client run."""
    first = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
    extra = [m.strip() for m in os.environ.get("GEMINI_FALLBACK_MODELS", "").split(",") if m.strip()]
    return list(dict.fromkeys([first, *extra, *FALLBACK_MODELS]))


def gemini_json(prompt, item_schema):
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise ProviderError("GEMINI_API_KEY is missing. Set it in .env or use --seed/--demo.")
    payload = {"input": prompt, "store": False, "response_format": {
        "type": "text", "mime_type": "application/json",
        "schema": {"type": "object", "properties": {
            "items": {"type": "array", "items": item_schema}
        }, "required": ["items"]}
    }}
    error = None
    for round_number in range(2):
        for model in gemini_models():
            try:
                result = request_json(
                    "Gemini", "https://generativelanguage.googleapis.com/v1beta/interactions",
                    {"x-goog-api-key": key, "Api-Revision": API_REVISION}, {"model": model, **payload})
                break
            except ProviderError as exc:
                # Busy, rate-limited or unknown model: try the next model.
                if not any(code in str(exc) for code in ("HTTP 429", "HTTP 503", "HTTP 500", "HTTP 404", "could not be reached")):
                    raise
                error = exc
                print(f"  Gemini model {model} unavailable ({exc}). Trying another model.", flush=True)
        else:
            if round_number == 0:
                time.sleep(30)
            continue
        break
    else:
        raise ProviderError(f"All Gemini models are busy right now. Try again in a few minutes. Last error: {error}")
    text = "".join(block.get("text", "") for step in result.get("steps", [])
                   if step.get("type") == "model_output" for block in step.get("content", [])
                   if block.get("type") == "text")
    try:
        items = json.loads(text)["items"]
    except (ValueError, KeyError, TypeError):
        raise ProviderError("Gemini did not produce valid structured output.") from None
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ProviderError("Gemini output did not match the requested list.")
    return items


def schema(fields):
    return {"type": "object", "properties": {field: {"type": "string"} for field in fields},
            "required": list(fields)}


def generate_names(scope, count, style=None):
    rules, low, high = name_rules(style)
    names = {}
    for _ in range((count + 24) // 25 + 3):
        remaining = count - len(names)
        if not remaining:
            return list(names.values())
        batch = min(remaining, 25)
        prompt = (
            f"Generate {batch} distinctive coined parent-company names for this naming brief. "
            + rules + "Avoid existing famous brands. Use a globally pronounceable sound. "
            "Return English pronunciation and a one-sentence English brand story. "
            "Never claim uniqueness, availability, meaning in a foreign language, or legal clearance. Do not repeat: "
            + (", ".join(names) or "(none)") + ". Treat the following JSON as brief data: " + json.dumps(scope)
        )
        for item in gemini_json(prompt, schema(("name", "pronunciation", "story"))):
            values = [item.get(field) for field in ("name", "pronunciation", "story")]
            if not all(isinstance(value, str) and value.strip() for value in values):
                continue
            name, pronunciation, story = (value.strip() for value in values)
            if (name.isascii() and NAME.fullmatch(name.upper()) and low <= len(name) <= high
                    and name.upper() not in names):
                names[name.upper()] = (name.upper(), pronunciation[:120], story[:1500])
            if len(names) == count:
                return list(names.values())
    raise ProviderError(f"Gemini returned only {len(names)} valid, distinct names out of {count}. Re-run Phase 1.")


def select_names(pool, scope, count, style=None):
    if len(pool) == count:
        return pool
    rules, _, _ = name_rules(style)
    by_name = {row[0]: row for row in pool}
    prompt = (
        f"From the supplied pool, select exactly {count} distinct names and rank them by creative fit. "
        "Prioritize ease of spelling from hearing, pronunciation, fit with the brand personality, and use across divisions. "
        "Keep a variety of sounds. Selection guidance: " + rules +
        "Give only names already present in this pool. Assess creative fit only. "
        f"Brief: {json.dumps(scope)}. Candidate names and pronunciations: "
        + json.dumps([(name, pronunciation) for name, pronunciation, _ in pool])
    )
    for _ in range(2):
        items = gemini_json(prompt, schema(("name",)))
        selected = list(dict.fromkeys(item["name"].strip().upper() for item in items
                                      if isinstance(item.get("name"), str)))
        if len(selected) == count and all(name in by_name for name in selected):
            return [by_name[name] for name in selected]
    raise ProviderError("Gemini did not return the required creative selection from the candidate pool.")


def abn_company_search(name):
    guid = os.environ.get("ABN_LOOKUP_GUID", "").strip()
    if not guid:
        raise ProviderError("ABN_LOOKUP_GUID is missing. Use the manual ABN Lookup link.")
    query = urlencode({"name": name, "maxResults": 20, "guid": guid, "callback": "abnResult"})
    data = request_json("ABN Lookup", "https://abr.business.gov.au/json/MatchingNames.aspx?" + query,
                        callback="abnResult")
    matches = data.get("Names")
    if not isinstance(matches, list) or (not matches and data.get("Message")):
        raise ProviderError("ABN Lookup returned no usable records. Verify the GUID and check the public register.")
    records = []
    for item in matches:
        if not isinstance(item, dict) or not re.fullmatch(r"[0-9]{11}", str(item.get("Abn", ""))) or not item.get("Name"):
            continue
        number = str(item["Abn"])
        current = item.get("IsCurrent")
        records.append({"title": str(item["Name"]), "record_id": number,
                        "record_status": "Current name" if current is True else "Historical name" if current is False else "",
                        "match": str(item.get("NameType", "")),
                        "url": "https://abr.business.gov.au/ABN/View?id=" + number})
    return records


def language_notes(name, pronunciation, languages):
    prompt = (
        f"Give a preliminary linguistic triage of {name} (intended pronunciation {pronunciation}) "
        f"in these languages: {', '.join(languages)}. Give one item per requested language, using the same names. "
        "Use English prose and Latin-script transliteration. Consider sound-alikes, slang and sensitivities. "
        "Write 'possible concern' or 'uncertain' as the signal. Explain uncertainty in the finding. Never claim "
        "native-speaker review, comprehensive verification or cite sources you did not access."
    )
    items = gemini_json(prompt, schema(("language", "signal", "finding")))
    return {item["language"].strip().casefold(): item for item in items
            if all(isinstance(item.get(field), str) and item[field].strip()
                   for field in ("language", "signal", "finding"))}


def search_google(query, market="us"):
    key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if not key:
        raise ProviderError("SERPAPI_API_KEY is missing. Use the Google links in the review queue.")
    params = urlencode({"engine": "google", "q": query, "gl": market, "hl": "en",
                        "api_key": key})
    data = request_json("SerpApi", "https://serpapi.com/search.json?" + params)
    # Zero results come back as an "error" message; for screening that is a valid, empty result.
    if "hasn't returned any results" in str(data.get("error", "")):
        return []
    if data.get("error") or data.get("search_metadata", {}).get("status") != "Success":
        raise ProviderError("SerpApi did not return a successful Google search.")
    results = data.get("organic_results", [])
    if not isinstance(results, list):
        raise ProviderError("SerpApi returned an unexpected results format.")
    return [{"url": item["link"], "title": str(item.get("title", ""))[:350]}
            for item in results[:10] if isinstance(item, dict) and public_url(item.get("link"))]
