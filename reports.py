"""Export preliminary research and reviewer evidence in portable formats."""
import base64
from datetime import datetime
from html import escape
import io
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4

from providers import public_url
from research import REGIONS, project_view, variants

AUTO = "AI-ranked recommendation"

NOTICE = "Preliminary screening. Verify company names, related trademark claims, domains and handles in their authoritative sources."
SCORING = ("Flags score: 4 per distinct link with the exact name in its title across the two initial Google queries (maximum 30), 15 for a registered .com, "
           "15 per supplied trademark-export match (maximum 45), and 5 per AI language concern (maximum 10). "
           "Lower scores show fewer observed flags. Check coverage before comparing candidates.")
REVIEW_OUTCOMES = {
    "Web": {"No relevant match found", "Potential conflict", "Unverified"},
    "Trademark": {"No relevant match found", "Potential conflict", "Unverified"},
    "Company": {"No relevant match found", "Potential conflict", "Unavailable", "Unverified"},
    "Domain": {"Available", "Taken", "No registration record", "Unverified"},
    "Social": {"Available", "Taken", "Unverified"},
    "Language": {"Reviewed", "Potential concern", "Unverified"},
}
IMAGE = re.compile(r"data:image/(?:png|jpeg|webp);base64,([A-Za-z0-9+/=]+)")


def write_output(path, writer):
    with NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        writer(temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path, value):
    write_output(path, lambda target: target.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"))


def write_names(project):
    for key, filename in (("names", "names.json"), ("pool", "raw_names.json")):
        names = project.read(key)
        if names is not None:
            write_json(project.directory / filename, [dict(name=name, pronunciation=sound, story=story)
                                                      for name, sound, story in names])


def load_review(path, rows, scope):
    review = json.loads(path.read_text(encoding="utf-8"))
    names = {row["name"] for row in rows}
    if not isinstance(review, dict) or review.get("version") != 1 or not isinstance(review.get("candidates"), list):
        raise ValueError("Use a version 1 backup from the browser workspace.")
    if review.get("scope") != scope:
        raise ValueError("The backup research scope differs from this run. Use the matching workspace backup.")
    reviewed = {}
    for candidate in review["candidates"]:
        if not isinstance(candidate, dict) or candidate.get("name") not in names or candidate["name"] in reviewed:
            raise ValueError("The backup contains a name missing from this run or a duplicate name.")
        stage, evidence = candidate.get("stage"), candidate.get("evidence")
        if type(stage) is not int or stage not in range(4) or not isinstance(evidence, list):
            raise ValueError("The backup contains an invalid candidate stage or evidence list.")
        if not all(isinstance(candidate.get(key), str) for key in ("pronunciation", "story", "notes")):
            raise ValueError("The backup is missing candidate profile fields.")
        for entry in evidence:
            required = ("id", "category", "status", "key", "label", "query", "source", "date",
                        "notes", "record", "owner", "recordStatus", "goods", "screenshot")
            if (not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) for key in required)
                    or entry["status"] not in REVIEW_OUTCOMES.get(entry["category"], set())):
                raise ValueError("The backup contains an invalid evidence row.")
            if not entry["notes"].startswith("[Batch import]") and (
                    not public_url(entry["source"]) or not entry["query"].strip() or not entry["notes"].strip()
                    or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", entry["date"])):
                raise ValueError("Reviewer evidence requires a source URL, query, finding and search date.")
            if not entry["notes"].startswith("[Batch import]"):
                try:
                    datetime.fromisoformat(entry["date"])
                except ValueError:
                    raise ValueError("Reviewer evidence contains an impossible search date.") from None
        reviewed[candidate["name"]] = candidate
    if set(reviewed) != names or any(sum(item["stage"] >= level for item in reviewed.values()) > limit
                                    for level, limit in ((1, 10), (2, 5), (3, 3))):
        raise ValueError("The backup candidate list or shortlist stages do not match this run.")
    return reviewed


def attach_reviews(row, reviewed):
    candidate = reviewed.get(row["name"], {})
    row.update({key: candidate[key] for key in ("pronunciation", "story", "notes", "stage") if key in candidate})
    checks = {(entry["category"], entry["key"]): entry for entry in row["entries"]}
    for evidence in candidate.get("evidence", []):
        if evidence["notes"].startswith("[Batch import]"):
            continue
        key = (evidence["category"], evidence["key"])
        if key not in checks:
            checks[key] = {"name": row["name"], "category": evidence["category"],
                           "key": evidence["key"], "label": evidence["label"],
                           "method": "review", "query": evidence["query"], "source": evidence["source"], "result": None}
            row["entries"].append(checks[key])
        checks[key].setdefault("review", []).append(evidence)


def displayed_status(entry):
    manual = sorted(entry.get("review", []), key=lambda item: item["date"], reverse=True)
    if manual:
        if entry["category"] not in {"Domain", "Social"}:
            conflict = next((item for item in manual if item["status"] in
                             {"Potential conflict", "Potential concern", "Unavailable"}), None)
            if conflict:
                return conflict["status"]
        return manual[0]["status"]
    return entry["result"]["status"] if entry["result"] else "Pending"


def delivery_status(shortlist, deep, final, choice):
    pending = 0
    for row in deep:
        for entry in row["entries"]:
            if entry["method"] in {"abn", "rdap-alternative", "review"} or "-leads-" in entry["key"]:
                continue
            status = displayed_status(entry)
            if entry["category"] == "Domain" and status == "Taken":
                continue
            pending += status in {"Pending", "Unverified", "No registration record"} or (
                not entry.get("review") or status not in REVIEW_OUTCOMES[entry["category"]])
    if choice == AUTO:
        return ("Names were generated and ranked automatically from the checks in this report. "
                "Confirm the chosen name with a registrar and a trademark professional before filing.")
    if (len(shortlist), len(deep), len(final)) != (10, 5, 3):
        return "Draft. Confirm 10 shortlisted names, five detailed candidates and three finalists."
    if pending:
        return f"Draft. {pending} required checks for the five detailed candidates still need verification."
    if any(not row["pronunciation"].strip() or not row["story"].strip() for row in final):
        return "Draft. Add a pronunciation and brand story for each finalist."
    return "Preliminary screening reviewed."


def finalist_summary(row):
    domains = [f"{entry['label']} ({displayed_status(entry)})" for entry in row["entries"]
               if entry["category"] == "Domain" and not (entry["method"] == "rdap-alternative"
                                                         and displayed_status(entry) == "Pending")]
    trademark = [entry for entry in row["entries"] if entry["category"] == "Trademark" and entry["method"] == "registry"]
    reviewed = [entry for entry in trademark if displayed_status(entry) in {"Potential conflict", "No relevant match found"}]
    conflicts = [entry["label"] for entry in reviewed if displayed_status(entry) == "Potential conflict"]
    leads = [entry["label"] for entry in trademark if displayed_status(entry) == "Export match leads"]
    findings = ([f"Trademark sources reviewed: {len(reviewed)} of {len(trademark)}."] if reviewed else
                ["Search before filing: " + ", ".join(entry["label"] for entry in trademark) + "."])
    if conflicts:
        findings.append("Potential conflicts: " + ", ".join(conflicts) + ".")
    if leads:
        findings.append("Registry-export leads awaiting review: " + ", ".join(leads) + ".")
    return "Domains: " + ", ".join(domains) + ".", " ".join(findings)


def shortlisted(project, rows, reviewed):
    if reviewed:
        groups = [[row for row in rows if row.get("stage", 0) >= level] for level in (1, 2, 3)]
        return (*groups, "Reviewer selections")
    selected_names = project.read("deep")
    deep = [row for row in rows if row["name"] in selected_names] if selected_names else rows[:5]
    shortlist = deep + [row for row in rows if row not in deep][:10 - len(deep)]
    return shortlist, deep, deep[:3], AUTO


def browser_backup(scope, rows, deep):
    candidates = []
    for row in sorted(rows, key=lambda item: item["order"]):
        evidence = []
        for entry in row["entries"]:
            result = entry["result"]
            if not result:
                continue
            status = result["status"] if result["status"] in REVIEW_OUTCOMES[entry["category"]] else "Unverified"
            for index, record in enumerate(result["records"][:3] or [{}]):
                evidence.append({
                    "id": str(uuid4()), "category": entry["category"], "key": entry["key"],
                    "label": entry["label"], "date": result["date"][:10], "query": entry["query"],
                    "source": record.get("url") or result["source"] or entry["source"],
                    "record": record.get("record_id", ""), "owner": record.get("owner", ""),
                    "recordStatus": record.get("record_status", ""), "goods": record.get("goods", ""),
                    "notes": "[Batch import] " + (result["notes"] if index == 0 else "Additional result.")
                        + (" " + record["title"] if record.get("title") else ""),
                    "status": status, "screenshot": ""
                })
        notes = "Included in the five-name review queue." if row["name"] in deep else ""
        candidates.append({"name": row["name"], "pronunciation": row["pronunciation"], "story": row["story"],
                           "notes": notes, "stage": 0, "evidence": evidence})
    return {"version": 1, "scope": scope, "candidates": candidates}


def make_workbook(path, scope, rows, mode, choice, shortlist, deep, final):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.indexed_list import IndexedList
    from openpyxl.writer.theme import theme_xml
    from openpyxl.workbook.properties import CalcProperties
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    book = Workbook()
    book.remove(book.active)
    book.calculation = CalcProperties(calcMode="autoNoTable", iterate=True, iterateCount=100, iterateDelta=.001)
    theme = "233B50"
    font_name = "Helvetica Neue"
    book.loaded_theme = re.sub(r'(<a:latin typeface=")(?:Cambria|Calibri)(")', rf"\g<1>{font_name}\g<2>",
                               theme_xml).encode()
    normal = book._named_styles["Normal"]
    normal.font = Font(name=font_name, size=11)
    normal.alignment = Alignment(vertical="center")
    book._cell_styles = IndexedList([normal.as_tuple()])

    def text_cell(cell, value):
        if isinstance(value, str):
            cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32000]
            cell.data_type = "s"
        else:
            cell.value = value

    def make_sheet(name, title, headers, widths, values, link_columns=(), date_column=0, lead=""):
        sheet = book.create_sheet(name)
        sheet.sheet_view.showGridLines = False
        sheet.column_dimensions["A"].width = 2.83
        sheet["A5"] = "x"
        sheet["A5"].font = Font(name=font_name, size=10, color="A3B0B9")
        sheet["A5"].alignment = Alignment(vertical="center")
        sheet["B2"] = title
        sheet["B2"].font = Font(name=font_name, size=14, bold=True, color=theme)
        sheet["B3"] = name
        sheet["B3"].font = Font(name=font_name, size=10, color="526471")
        sheet["B3"].alignment = Alignment(vertical="center")
        if lead:
            text_cell(sheet["D3"], lead)
            sheet["D3"].font = Font(name=font_name, size=10, italic=True, color="526471")
            sheet["D3"].alignment = Alignment(vertical="center")
        for index, (header, width) in enumerate(zip(headers, widths), start=2):
            sheet.column_dimensions[get_column_letter(index)].width = width
            sheet.cell(2, index).border = Border(bottom=Side(style="thin", color="ACBCC7"))
            sheet.cell(2, index).alignment = Alignment(vertical="center")
            cell = sheet.cell(5, index, header)
            cell.font = Font(name=font_name, size=10, bold=True, color=theme)
            cell.fill = PatternFill("solid", fgColor="F2F2F2")
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.row_dimensions[5].height = 28
        for index, record in enumerate(values, start=6):
            lines = 1
            for column, (value, width) in enumerate(zip(record, widths), start=2):
                cell = sheet.cell(index, column)
                text_cell(cell, value)
                cell.font = Font(name=font_name, size=10)
                cell.alignment = Alignment(horizontal="right" if isinstance(value, int) else "left",
                                           vertical="center", wrap_text=True, indent=1 if isinstance(value, int) else 0)
                if column in link_columns and (target := public_url(value)):
                    cell.hyperlink = target
                    text_cell(cell, urlsplit_label(target))
                    cell.font = Font(name=font_name, size=10, color="336B87", underline="single")
                if column == date_column and isinstance(value, datetime):
                    cell.number_format = "yyyy-mm-dd"
                if isinstance(cell.value, str):
                    lines = max(lines, sum(max(1, math.ceil(len(line) / max(6, width - 3)))
                                           for line in cell.value.split("\n")))
            sheet.row_dimensions[index].height = min(140, 14 * lines)
        sheet.freeze_panes = "D6" if len(headers) > 4 else "B6"
        sheet.auto_filter.ref = f"B5:{get_column_letter(len(headers) + 1)}{max(5, sheet.max_row)}"
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.print_title_rows = "1:5"
        sheet.page_margins.left = sheet.page_margins.right = sheet.page_margins.top = sheet.page_margins.bottom = .25

    proposed = choice == AUTO
    memberships = {row["name"]: "Top 3 recommendation" if proposed else "Finalist" for row in final}
    memberships.update({row["name"]: "Deep review" for row in deep if row["name"] not in memberships})
    memberships.update({row["name"]: "Shortlist" if proposed else "Shortlist"
                        for row in shortlist if row["name"] not in memberships})
    summaries = []
    checks = []
    sources = []
    for rank, row in enumerate(rows, 1):
        entries = row["entries"]
        direct_markets = [entry for entry in entries if entry["category"] == "Trademark" and entry["method"] == "registry"]
        domain = next((displayed_status(entry) for entry in entries if entry["key"] == row["name"].lower() + ".com"), "Outside scope")
        summaries.append((rank, row["name"], row["pronunciation"], memberships.get(row["name"], "Initial idea"),
                          row["score"], domain, sum(displayed_status(entry) in {"No relevant match found", "Potential conflict"} for entry in direct_markets),
                          len(direct_markets), row["web_hits"], row["mark_hits"], row["language_hits"], row["initial_coverage"], row["story"]))
        for entry in entries:
            result = entry["result"]
            status = displayed_status(entry)
            manual = next((item for item in sorted(entry.get("review", []), key=lambda item: item["date"], reverse=True)
                           if item["status"] == status), None)
            if manual:
                date, query, notes, location = manual["date"], manual["query"], manual["notes"], manual["source"]
            elif result:
                date, query, notes, location = result["date"], entry["query"], result["notes"], result["source"] or entry["source"]
            else:
                date, query, notes, location = "", entry["query"], "", entry["source"]
            try:
                date = datetime.fromisoformat(date).replace(tzinfo=None) if date else None
            except ValueError:
                date = None
            checks.append((row["name"], entry["category"], entry["label"], status, date, query, notes, location))
            for record in result["records"] if result else []:
                sources.append((row["name"], entry["category"], entry["label"], record.get("title", ""),
                                record.get("record_id", ""), record.get("owner", ""),
                                record.get("record_status", ""), record.get("goods", ""), record.get("match", ""),
                                "", record.get("url", "")))
            for item in entry.get("review", []):
                sources.append((row["name"], entry["category"], entry["label"], item["status"], item["record"], item["owner"],
                                item["recordStatus"], item["goods"], "Reviewer evidence", item["notes"], item["source"]))
    make_sheet("Candidates", "Brand candidates", ("Rank", "Name", "Pronunciation", "Review group", "Flags score",
               ".com check", "Trademark sources reviewed", "Trademark sources planned", "Exact-title hits",
               "Export matches", "AI concern leads", "Initial checks", "Brand story"),
               (13, 13, 20, 19, 11, 24, 17, 17, 14, 15, 14, 34, 62), summaries,
               lead=delivery_status(shortlist, deep, final, choice))
    make_sheet("Review queue", "Research checks", ("Name", "Category", "Check", "Outcome", "Checked on",
               "Query", "Finding or coverage gap", "Source"),
               (12, 17, 39, 26, 14, 48, 58, 24), checks, (9,), date_column=6)
    make_sheet("Evidence", "Source records and reviewer findings", ("Name", "Category", "Check", "Finding or record",
               "Record ID", "Owner", "Record status", "Goods and services", "Match", "Reviewer notes", "Source"),
               (12, 17, 39, 42, 17, 26, 18, 40, 24, 42, 24), sources, (12,))
    make_sheet("Scope", "Research scope and scoring", ("Field", "Description"), (24, 105),
               [("Run", mode), ("Project", scope["title"]), ("Sectors", scope["sectors"]), ("Nice classes", scope["classes"]),
                ("Extensions", scope["extensions"]), ("Languages", scope["languages"]), ("Review groups", choice),
                ("Scoring", SCORING), ("Delivery status", delivery_status(shortlist, deep, final, choice)), ("Review status", NOTICE)])
    book.save(path)


def urlsplit_label(url):
    from urllib.parse import urlsplit
    return urlsplit(url).hostname or "Source"


def make_pdf(path, scope, rows, mode, choice, shortlist, deep, final, markets=None):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Image, KeepTogether, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    ink, teal, muted = map(colors.HexColor, ("#172B2A", "#075D51", "#4F625E"))
    title = ParagraphStyle("Title", fontName="Times-Roman", fontSize=28, leading=33, textColor=ink, spaceAfter=12)
    heading = ParagraphStyle("Heading", fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=ink, spaceBefore=12, spaceAfter=6, keepWithNext=True)
    sub = ParagraphStyle("Subheading", parent=heading, fontSize=11, leading=14, spaceBefore=9, spaceAfter=4)
    body = ParagraphStyle("Body", fontName="Helvetica", fontSize=9.4, leading=13.3, textColor=ink, spaceAfter=5, alignment=TA_LEFT)
    small = ParagraphStyle("Small", parent=body, fontSize=8.2, leading=11.2, textColor=muted, spaceAfter=3)
    white = ParagraphStyle("Table header", parent=small, textColor=colors.white, fontName="Helvetica-Bold")
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=48, rightMargin=48, topMargin=56,
                            bottomMargin=54, title="Brand research report", author="Brand Screening Workspace")
    story = []

    def para(text, style=body):
        return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)

    def ref(text, url):
        url = public_url(url)
        if not url:
            return para(text, small)
        return Paragraph(f'<link href="{escape(url, quote=True)}" color="#075D51">{escape(str(text))}</link>', small)

    def page(canvas, _):
        width, height = A4
        canvas.setStrokeColor(colors.HexColor("#B7CCC4"))
        canvas.line(48, height - 36, width - 48, height - 36)
        canvas.setFillColor(muted)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(48, height - 28, "BRAND RESEARCH")
        canvas.line(48, 41, width - 48, 41)
        canvas.drawString(48, 28, mode + " / " + choice)
        canvas.drawRightString(width - 48, 28, str(canvas.getPageNumber()))

    story.extend([para(scope["title"], title), para(mode + ". " + choice + ".", small),
                  para(delivery_status(shortlist, deep, final, choice)),
                  para("Research scope", heading), para(scope["sectors"]), para(scope["classes"]),
                  para("Markets: " + ", ".join(markets or [region[0] for region in REGIONS]) + "."),
                  para("Languages: " + scope["languages"]), para("Domains: " + scope["extensions"]),
                  para(NOTICE, small), para(SCORING, small)])
    story.append(para("Finalist profiles" if choice == "Reviewer selections" else "Top 3 recommended names", heading))
    if not final:
        story.append(para("Reviewer selections are pending."))
    for row in final:
        domains, trademarks = finalist_summary(row)
        story.append(KeepTogether([para(row["name"] + " (" + (row["pronunciation"] or "Pronunciation pending") + ")", sub),
                                   para(row["story"] or "Brand story pending."),
                                   para(domains, small), para(trademarks, small)]))
    if shortlist:
        story.extend([para("Shortlist", heading), para(", ".join(row["name"] for row in shortlist))])
    story.extend([PageBreak(), para("Initial name list", title)])
    table = [[para(label, white) for label in ("Rank", "Candidate", "Pronunciation", "Flag score", "Brand story")]]
    table += [[para(i, small), para(row["name"], small), para(row["pronunciation"], small),
               para(row["score"] if row["score"] is not None else "Pending", small), para(row["story"], small)]
              for i, row in enumerate(rows, 1)]
    listing = LongTable(table, colWidths=[34, 61, 96, 53, 254], repeatRows=1)
    listing.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), teal),
                                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F3")]),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("LEFTPADDING", (0, 0), (-1, -1), 7)]))
    story.append(listing)
    for row in deep:
        story.extend([PageBreak(), para(row["name"], title), para("Detailed screening", small), para(row["story"] or "Brand story pending."),
                      para("Spelling and sound variants: " + ", ".join(variants(row["name"])), small)])
        if row.get("notes"):
            story.append(para(row["notes"]))
        category = None
        for entry in sorted(row["entries"], key=lambda item: ("Web", "Trademark", "Company", "Domain", "Social", "Language").index(item["category"])):
            if entry["category"] != category:
                category = entry["category"]
                story.append(para(category, heading))
            result = entry["result"]
            status = displayed_status(entry)
            line = f"{entry['label']} | {status}"
            url = (result["source"] if result else "") or entry["source"]
            contents = [ref(line, url)]
            if result:
                contents += [para(result["date"][:10] + ". " + result["notes"], small),
                             para("Query: " + entry["query"], small)]
            story.append(KeepTogether(contents))
            for record in result["records"] if result else []:
                details = " | ".join(record[key] for key in ("record_id", "record_status", "owner", "goods", "match") if record.get(key))
                story.append(ref(record["title"] + (" | " + details if details else ""), record.get("url", "")))
            for evidence in entry.get("review", []):
                story.extend([ref(evidence["date"] + " | " + evidence["status"] + " | " + evidence["query"], evidence["source"]),
                              para(evidence["notes"], small)])
                image = IMAGE.fullmatch(evidence["screenshot"])
                if image and len(image[1]) <= 700000:
                    try:
                        picture = Image(io.BytesIO(base64.b64decode(image[1], validate=True)))
                        scale = min(1, 480 / picture.imageWidth, 270 / picture.imageHeight)
                        picture.drawWidth, picture.drawHeight = picture.imageWidth * scale, picture.imageHeight * scale
                        story.append(picture)
                    except (ValueError, OSError):
                        story.append(para("The attached screenshot could not be rendered.", small))
            story.append(Spacer(1, 2))
    doc.build(story, onFirstPage=page, onLaterPages=page)


def in_markets(entry, countries):
    if not countries:
        return True
    if entry["key"] == "company-abn":
        return "Australia" in countries
    region = next((name for name, *_ in REGIONS if entry["key"].endswith("-" + name)), None)
    return region is None or region in countries


def write_reports(project, review_path=None):
    scope, rows = project_view(project)
    countries = (project.read("style") or {}).get("countries")
    for row in rows:
        row["entries"] = [entry for entry in row["entries"] if in_markets(entry, countries)]
    reviewed = load_review(review_path, rows, scope) if review_path else {}
    for row in rows:
        attach_reviews(row, reviewed)
    shortlist, deep, final, choice = shortlisted(project, rows, reviewed)
    mode = {"Gemini names": "AI-generated names"}.get(project.read("mode"), project.read("mode"))
    directory = project.directory
    write_names(project)
    write_json(directory / "delivery_status.json", {"status": delivery_status(shortlist, deep, final, choice),
                                                   "shortlist": len(shortlist), "deep_review": len(deep),
                                                   "finalists": len(final)})
    for filename, categories in (
        ("research_results.json", {"Web", "Trademark", "Company", "Language"}),
        ("domain_results.json", {"Domain"}), ("social_results.json", {"Social"}),
    ):
        write_json(directory / filename, [{**entry, "outcome": displayed_status(entry)}
                 for row in rows for entry in row["entries"] if entry["category"] in categories])
    if not reviewed:
        write_json(directory / "workspace-backup.json", browser_backup(scope, rows, {row["name"] for row in deep}))
    text = [scope["title"], mode + ". " + choice + ".", delivery_status(shortlist, deep, final, choice), NOTICE, "", SCORING, "",
            "SHORTLIST", ", ".join(row["name"] for row in shortlist) or "Pending", "", "FINALIST PROFILES"]
    for row in final:
        text.extend([f"{row['name']} ({row['pronunciation']})", row["story"], *finalist_summary(row), ""])
    text.extend(["", "DETAILED SCREENING"])
    for row in deep:
        text.extend(["", row["name"], row.get("notes", "")])
        for entry in row["entries"]:
            result = entry["result"]
            text.append(f"  {entry['label']}: {displayed_status(entry)}")
            text.append("    " + ((result["source"] if result else "") or entry["source"]))
            if result:
                text.append(f"    {result['date']} | {entry['query']} | {result['notes']}")
                text.extend(f"    {record['title']} | {record['url']}" for record in result["records"])
            for item in entry.get("review", []):
                text.append(f"    {item['date']} | {item['query']} | {item['status']} | {item['source']} | {item['notes']}")
    text.extend(["", "INITIAL NAME LIST", ", ".join(row["name"] for row in rows)])
    write_output(directory / "Brand_Research_Report.txt", lambda path: path.write_text("\n".join(text) + "\n", encoding="utf-8"))
    write_output(directory / "Brand_Research_Database.xlsx",
                 lambda path: make_workbook(path, scope, rows, mode, choice, shortlist, deep, final))
    write_output(directory / "Brand_Research_Report.pdf",
                 lambda path: make_pdf(path, scope, rows, mode, choice, shortlist, deep, final, countries))
