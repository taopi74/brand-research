import { seeds, categories, initialScope, outcomes, checksFor, variants } from "./data.js";

const storageKey = "brand-screening-workspace-v1";
const main = document.querySelector("main");
const dialog = document.querySelector("dialog");
const notice = document.querySelector("#notice");
const stageLabels = ["Draft", "Shortlist", "Deep review", "Finalist"];
const stageLimits = [Infinity, 10, 5, 3];
const namePattern = /^[A-Z]{3,8}$/;
const screen = { filter: 0, search: "", category: "Web" };
let noticeTimer;

function newCandidate(name, pronunciation = "", story = "") {
  return { name, pronunciation, story, stage: 0, notes: "", evidence: [] };
}

const defaultState = () => ({
  version: 1, scope: { ...initialScope }, candidates: seeds.map(seed => newCandidate(...seed))
});

function announce(message) {
  clearTimeout(noticeTimer);
  notice.textContent = message;
  notice.hidden = false;
  noticeTimer = setTimeout(() => { notice.hidden = true; }, 5500);
}

function validEvidence(item) {
  if (!item || !categories.includes(item.category) || !outcomes[item.category].includes(item.status)) return false;
  return ["id", "key", "label", "date", "query", "source", "record", "owner", "recordStatus", "goods", "notes", "screenshot"]
    .every(key => typeof item[key] === "string") &&
    (!item.screenshot || /^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/.test(item.screenshot));
}

function validate(data) {
  if (data?.version !== 1 || !data.scope || !Array.isArray(data.candidates) ||
      data.candidates.length > 200 || !Object.keys(initialScope).every(key => typeof data.scope[key] === "string")) {
    throw new Error("Choose a valid Brand Screening backup.");
  }
  const unique = new Set();
  for (const candidate of data.candidates) {
    if (!candidate || typeof candidate.name !== "string" || !namePattern.test(candidate.name) ||
        unique.has(candidate.name) || !Number.isInteger(candidate.stage) || candidate.stage < 0 || candidate.stage > 3 ||
        !["pronunciation", "story", "notes"].every(key => typeof candidate[key] === "string") ||
        !Array.isArray(candidate.evidence) || !candidate.evidence.every(validEvidence) ||
        new Set(candidate.evidence.map(item => item.id)).size !== candidate.evidence.length) {
      throw new Error("Backup contains an invalid candidate or evidence entry.");
    }
    unique.add(candidate.name);
  }
  if (stageLimits.some((limit, stage) => data.candidates.filter(item => item.stage >= stage).length > limit)) {
    throw new Error("Backup exceeds the shortlist limits.");
  }
  return data;
}

let project;
try {
  const saved = localStorage.getItem(storageKey);
  project = saved ? validate(JSON.parse(saved)) : defaultState();
} catch {
  project = defaultState();
  announce("Saved data could not be loaded. Restore a backup from Research scope.");
}

function save(next) {
  try {
    localStorage.setItem(storageKey, JSON.stringify(next));
  } catch {
    throw new Error("Browser storage is full or disabled. Export a backup and try a smaller screenshot.");
  }
  project = next;
}

function updateCandidate(name, changes) {
  const candidates = project.candidates.map(candidate => candidate.name === name ? { ...candidate, ...changes } : candidate);
  save({ ...project, candidates });
}

function candidateNamed(name) {
  return project.candidates.find(candidate => candidate.name === name);
}

function esc(value) {
  const replacements = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return String(value ?? "").replace(/[&<>"']/g, char => replacements[char]);
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

function link(label, source, className = "") {
  const url = safeUrl(source);
  return url ? `<a class="${className}" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>` : "";
}

function pill(status) {
  const color = ["Potential conflict", "Potential concern", "Taken", "Unavailable"].includes(status)
    ? "risk" : ["Available", "No relevant match found", "Reviewed"].includes(status)
      ? "good" : ["Unverified", "No registration record"].includes(status) ? "review" : "";
  return `<span class="pill ${color}">${esc(status)}</span>`;
}

function dateStamp() {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

function checkHistory(candidate, check) {
  return candidate.evidence.filter(entry => entry.key === check.key && entry.category === check.category)
    .sort((a, b) => b.date.localeCompare(a.date));
}

function checkOutcome(entries) {
  if (!entries.length) return "Pending";
  const latest = entries[0];
  if (["Domain", "Social"].includes(latest.category)) return latest.status;
  const risk = entries.find(entry => ["Potential conflict", "Potential concern", "Unavailable"].includes(entry.status));
  return risk?.status || latest.status;
}

function completed(candidate, scope = project.scope) {
  return checksFor(candidate.name, scope).filter(check => {
    if (check.optional) return false;
    const status = checkOutcome(checkHistory(candidate, check));
    return !["Pending", "Unverified", "No registration record"].includes(status);
  }).length;
}

function heading(title, subtitle, actions = "") {
  return `<header class="heading"><div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div>
    <div class="actions screen-only">${actions}</div></header>`;
}

function candidateRows() {
  const search = screen.search.trim().toUpperCase();
  return project.candidates.filter(item => item.stage >= screen.filter && item.name.includes(search)).map(item => {
    const total = checksFor(item.name, project.scope).filter(check => !check.optional).length;
    return `<tr><td><a class="name" href="#candidate/${item.name}">${item.name}</a></td>
      <td>${esc(item.pronunciation) || "—"}</td><td>${pill(stageLabels[item.stage])}</td>
      <td>${completed(item)} / ${total} resolved</td></tr>`;
  }).join("") || '<tr><td colspan="4" class="empty">No candidates match this view.</td></tr>';
}

function renderCandidates() {
  const metrics = ["All ideas", "Shortlist", "Deep review", "Finalists"].map((label, index) =>
    `<button class="metric" type="button" data-action="filter" data-value="${index}" aria-pressed="${index === screen.filter}">
      <strong>${project.candidates.filter(item => item.stage >= index).length}</strong><span>${label}${index ? " / " + stageLimits[index] : ""}</span></button>`).join("");
  main.innerHTML = heading("Brand candidates", project.scope.title,
    '<button class="primary" data-action="new">Add candidate</button><button data-action="bulk">Bulk add</button>') +
    `<div class="metrics" aria-label="Filter by stage">${metrics}</div><section class="panel flush">
      <div class="toolbar"><input id="search" type="search" aria-label="Search candidates" placeholder="Search names" value="${esc(screen.search)}">
      <div class="actions"><button data-action="csv">Export CSV</button></div></div>
      <div class="table-wrap"><table><thead><tr><th scope="col">Name</th><th scope="col">Pronunciation</th>
      <th scope="col">Stage</th><th scope="col">Research progress</th></tr></thead>
      <tbody id="candidate-rows">${candidateRows()}</tbody></table></div></section>`;
}

function renderEvidence(entry, editable) {
  const details = [
    entry.query && "Query: " + entry.query, entry.record && "Record: " + entry.record,
    entry.owner && "Owner: " + entry.owner, entry.recordStatus && "Record status: " + entry.recordStatus,
    entry.goods && "Goods / services / scope: " + entry.goods
  ].filter(Boolean);
  const screenshot = entry.screenshot ? `<details${editable ? "" : " open"}><summary>Screenshot</summary><img alt="Evidence screenshot for ${esc(entry.label)}" src="${esc(entry.screenshot)}"></details>` : "";
  return `<div class="evidence">${pill(entry.status)} <small>${esc(entry.date)} · ${link("Evidence source", entry.source)}</small>
    ${details.map(detail => `<p><small>${esc(detail)}</small></p>`).join("")}
    ${entry.notes ? `<p>${esc(entry.notes)}</p>` : ""}${screenshot}
    ${editable ? `<button data-action="edit-evidence" data-value="${esc(entry.id)}">Edit evidence</button>` : ""}</div>`;
}

function renderCheck(candidate, check, editable) {
  const entries = checkHistory(candidate, check);
  const action = check.category === "Domain"
    ? `<button data-action="lookup-domain" data-value="${esc(check.key)}">Run RDAP</button>`
    : check.key === "company-UK" ? '<button data-action="lookup-company">Run API search</button>' : "";
  return `<article class="check"><div class="check-head"><div><h3>${esc(check.label)}</h3>
    ${editable ? `<p>${esc(check.hint)}</p>` : ""}</div><div class="actions">
    ${pill(checkOutcome(entries))}${editable ? link("Open source", check.source, "button") + action +
      `<button data-action="evidence" data-value="${esc(check.key)}">Log evidence</button>` : ""}</div></div>
    ${entries.map(entry => renderEvidence(entry, editable)).join("")}</article>`;
}

function renderCandidate(candidate) {
  const checks = checksFor(candidate.name, project.scope);
  const tabs = categories.map(category => `<button data-action="category" data-value="${category}" aria-pressed="${category === screen.category}">${category}</button>`).join("");
  const active = checks.filter(check => check.category === screen.category);
  const archived = candidate.evidence.filter(entry => !checks.some(check => check.key === entry.key && check.category === entry.category));
  main.innerHTML = `<a class="back screen-only" href="#candidates">All candidates</a>` +
    heading(candidate.name, [candidate.pronunciation, stageLabels[candidate.stage]].filter(Boolean).join(" · "),
      '<button data-action="edit-candidate">Edit candidate</button>') +
    `<div class="detail-grid"><section class="panel"><h2>Brand story</h2>
      <p>${esc(candidate.story) || "Pending"}</p>${candidate.notes ? `<p class="muted">${esc(candidate.notes)}</p>` : ""}</section>
      <section class="panel"><h2>Spelling and sound variants</h2><div class="variants">
        ${variants(candidate.name).map(term => pill(term)).join("")}</div></section></div>
    <section class="panel"><div class="check-head"><div><h2>Research checklist</h2>
      <p>${completed(candidate)} of ${checks.filter(check => !check.optional).length} required checks resolved</p></div>
      ${screen.category === "Domain" && active.length ? '<button data-action="lookup-all">Run all RDAP checks</button>' : ""}</div>
      <div class="tabs" aria-label="Research categories">${tabs}</div>
      ${screen.category === "Trademark" ? `<p class="callout">${esc(project.scope.classes)}</p>` : ""}
      ${active.map(check => renderCheck(candidate, check, true)).join("") || '<p class="empty">Add targets in Research scope.</p>'}</section>
      ${archived.length ? `<section class="panel"><h2>Evidence outside current scope</h2>${archived.map(entry =>
        `<h3>${esc(entry.label)}</h3>${renderEvidence(entry, true)}`).join("")}</section>` : ""}`;
}

function renderReport() {
  const shortlist = project.candidates.filter(item => item.stage >= 1);
  const deep = shortlist.filter(item => item.stage >= 2);
  const final = deep.filter(item => item.stage === 3);
  const countsComplete = project.candidates.length >= 30 && project.candidates.length <= 50 &&
    shortlist.length === 10 && deep.length === 5 && final.length === 3;
  const researchComplete = deep.every(item => completed(item) === checksFor(item.name, project.scope).filter(check => !check.optional).length);
  const finalCopyComplete = final.every(item => item.pronunciation.trim() && item.story.trim());
  const draft = !(countsComplete && researchComplete && finalCopyComplete);
  main.innerHTML = heading(project.scope.title, draft ? "Client report · Draft" : "Client report · Preliminary screening",
    '<button class="primary" data-action="print">Print / save PDF</button><button data-action="csv">Export CSV</button>') +
    `<div class="report">
    <section class="panel"><h2>Research scope</h2><p>${esc(project.scope.sectors)}</p><p>${esc(project.scope.classes)}</p>
      <p class="muted">Preliminary search findings reflect the sources and dates recorded below. Open checks remain pending.</p>
      ${draft ? '<p class="callout">Draft · Finish the candidate stages, evidence checks and finalist profiles before delivery.</p>' : ""}</section>
    <section class="panel"><h2>Final recommendations (${final.length} / 3)</h2>
      ${final.map(item => {
        const checks = checksFor(item.name, project.scope);
        return `<article class="check"><h3>${item.name} · ${esc(item.pronunciation) || "Pronunciation pending"}</h3>
          <p>${esc(item.story) || "Brand story pending."}</p>${item.notes ? `<p>${esc(item.notes)}</p>` : ""}
          <p><strong>Domains</strong> · ${checks.filter(check => check.category === "Domain")
            .map(check => `${esc(check.label)} ${pill(checkOutcome(checkHistory(item, check)))}`).join(" · ")}</p>
          <p><strong>Trademark screening</strong> · ${checks.filter(check => check.category === "Trademark")
            .map(check => `${esc(check.label)} ${pill(checkOutcome(checkHistory(item, check)))}`).join(" · ")}</p></article>`;
      }).join("") || '<p class="muted">Finalists appear here after they are selected.</p>'}</section>
    <section class="panel"><h2>Detailed screening (${deep.length} / 5)</h2>
      ${deep.map(item => `<section><h3>${item.name}</h3><p>${esc(item.notes) || "No summary entered."}</p>
        ${categories.map(category => `<section><h3>${category}</h3>${checksFor(item.name, project.scope)
          .filter(check => check.category === category).map(check => renderCheck(item, check, false)).join("")}</section>`).join("")}</section>`).join("")
        || '<p class="muted">Move candidates to Deep review to include their evidence.</p>'}</section>
    <section class="panel"><h2>Shortlist (${shortlist.length} / 10)</h2>
      ${shortlist.map(item => `<p><strong>${item.name}</strong> · ${esc(item.pronunciation || stageLabels[item.stage])}</p>`).join("")
        || '<p class="muted">Shortlisted candidates appear here.</p>'}</section>
    <section class="panel"><h2>Initial names (${project.candidates.length})</h2>
      <p>${project.candidates.map(item => item.name).join(" · ") || "No candidates added."}</p></section>
    </div>`;
}

function renderScope() {
  const scope = project.scope;
  main.innerHTML = heading("Research scope", "Set the coverage for every candidate.",
    '<button data-action="backup">Download backup</button><button data-action="restore">Restore backup</button>') +
    `<section class="panel scope-form"><form class="form-grid" id="scope-form">
    <label>Project title<input name="title" maxlength="150" required value="${esc(scope.title)}"></label>
    <label>Industries and services<textarea name="sectors" maxlength="3000" required>${esc(scope.sectors)}</textarea></label>
    <label>Trademark classes and coverage<textarea name="classes" maxlength="3000" required>${esc(scope.classes)}</textarea></label>
    <label>Domain extensions <small>Separate extensions with commas.</small>
      <input name="extensions" maxlength="220" required value="${esc(scope.extensions)}"></label>
    <label>Languages <small>Separate languages with commas.</small>
      <input name="languages" maxlength="320" required value="${esc(scope.languages)}"></label>
    <div class="actions"><button class="primary">Save research scope</button></div></form></section>`;
}

function render() {
  const [page, name] = location.hash.slice(1).split("/");
  const active = ["scope", "report"].includes(page) ? page : "candidates";
  for (const link of document.querySelectorAll("nav a")) {
    if (link.dataset.page === active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (page === "candidate" && candidateNamed(name)) renderCandidate(candidateNamed(name));
  else if (active === "scope") renderScope();
  else if (active === "report") renderReport();
  else renderCandidates();
}

function currentCandidate() {
  const [page, name] = location.hash.slice(1).split("/");
  return page === "candidate" ? candidateNamed(name) : undefined;
}

function openForm(title, fields, onSubmit, submitLabel = "Save", extra = "") {
  dialog.innerHTML = `<h2 id="dialog-title">${esc(title)}</h2><form class="form-grid">${fields}
    <output aria-live="polite"></output><div class="actions">${extra}
    <button type="button" data-action="close">Cancel</button><button class="primary">${submitLabel}</button></div></form>`;
  const form = dialog.querySelector("form");
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const submit = form.querySelector(".primary");
    submit.disabled = true;
    try {
      await onSubmit(new FormData(form));
      dialog.close();
      render();
    } catch (error) {
      form.querySelector("output").textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  if (!dialog.open) dialog.showModal();
}

function candidateForm(candidate) {
  openForm(candidate ? "Edit " + candidate.name : "Add candidate",
    (candidate ? "" : '<label>Name<input name="name" required pattern="[a-zA-Z]{3,8}" maxlength="8" placeholder="3–8 letters"></label>') +
    `<label>Pronunciation<input name="pronunciation" maxlength="120" value="${esc(candidate?.pronunciation)}"></label>
    <label>Brand story<textarea name="story" maxlength="3000">${esc(candidate?.story)}</textarea></label>
    <label>Screening summary<textarea name="notes" maxlength="3000">${esc(candidate?.notes)}</textarea></label>
    <label>Stage<select name="stage">${stageLabels.map((label, index) =>
      `<option value="${index}" ${candidate?.stage === index ? "selected" : ""}>${label}</option>`).join("")}</select></label>`,
    data => {
      const name = candidate?.name || data.get("name").trim().toUpperCase();
      const stage = Number(data.get("stage"));
      if (!namePattern.test(name)) throw new Error("Enter 3–8 letters.");
      if (!candidate && candidateNamed(name)) throw new Error("That name already exists.");
      if (!candidate && project.candidates.length >= 200) throw new Error("The workspace holds up to 200 candidates.");
      for (let level = 1; level <= stage; level++) {
        if (project.candidates.filter(item => item.name !== name && item.stage >= level).length >= stageLimits[level]) {
          throw new Error(stageLabels[level] + " is full. Move one of its candidates to an earlier stage.");
        }
      }
      const changes = { pronunciation: data.get("pronunciation").trim(), story: data.get("story").trim(),
        notes: data.get("notes").trim(), stage };
      if (candidate) updateCandidate(name, changes);
      else save({ ...project, candidates: [...project.candidates, { ...newCandidate(name), ...changes }] });
      announce("Candidate saved.");
      if (!candidate) location.hash = "candidate/" + name;
    }, "Save candidate", candidate ? '<button type="button" data-action="remove-candidate">Remove candidate</button>' : "");
}

function bulkForm() {
  openForm("Bulk add candidates", '<label>Names <small>Separate 3–8 letter names by spaces, commas or new lines.</small><textarea name="names" required maxlength="2500"></textarea></label>',
    data => {
      const input = [...new Set(data.get("names").trim().toUpperCase().split(/[\s,]+/).filter(Boolean))];
      const invalid = input.filter(name => !namePattern.test(name));
      if (invalid.length) throw new Error("Use 3–8 letters for each name. Invalid: " + invalid.slice(0, 5).join(", "));
      const names = input.filter(name => !candidateNamed(name));
      if (!names.length) throw new Error("All entered names are already in your workspace.");
      if (project.candidates.length + names.length > 200) throw new Error("The workspace holds up to 200 candidates.");
      save({ ...project, candidates: [...project.candidates, ...names.map(name => newCandidate(name))] });
      announce(names.length + " candidates added.");
    }, "Add names");
}

function fileData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("The screenshot could not be opened."));
    reader.readAsDataURL(file);
  });
}

function putEvidence(name, entry, replace = false) {
  const candidate = candidateNamed(name);
  if (!candidate) throw new Error("The candidate was removed.");
  const remaining = replace ? candidate.evidence.filter(item => item.id !== entry.id) : candidate.evidence;
  updateCandidate(name, { evidence: [entry, ...remaining] });
}

function evidenceForm(candidate, check, entry) {
  const label = check?.label || entry.label;
  const category = check?.category || entry.category;
  const field = (name, label, type = "text") =>
    `<label>${label}<input name="${name}" type="${type}" maxlength="1500" value="${esc(entry?.[name] ?? (name === "date" ? dateStamp() : ""))}" ${["date", "source", "query"].includes(name) ? "required" : ""}></label>`;
  openForm("Evidence · " + label, `
    <div class="form-columns"><label>Outcome<select name="status">${outcomes[category].map(status =>
      `<option${(entry?.status || "Unverified") === status ? " selected" : ""}>${status}</option>`).join("")}</select></label>${field("date", "Search date", "date")}</div>
    ${field("query", "Exact search query")}${field("source", "Evidence URL", "url")}
    <div class="form-columns">${field("record", "Record ID")}${field("owner", "Owner")}</div>
    <div class="form-columns">${field("recordStatus", "Record status")}${field("goods", "Goods, services or coverage")}</div>
    <label>Findings and relevance<textarea name="notes" maxlength="4000" required>${esc(entry?.notes)}</textarea></label>
    <label>Screenshot <small>PNG, JPEG or WebP up to 500 KB.${entry?.screenshot ? " A new file replaces the current screenshot." : ""}</small>
      <input type="file" name="screenshot" accept="image/png,image/jpeg,image/webp"></label>
    ${entry?.screenshot ? '<label>Remove current screenshot<select name="removeImage"><option value="">Keep</option><option value="yes">Remove</option></select></label>' : ""}`,
    async data => {
      const source = safeUrl(data.get("source"));
      if (!source) throw new Error("Enter an HTTP or HTTPS evidence URL.");
      const file = data.get("screenshot");
      let screenshot = data.get("removeImage") ? "" : entry?.screenshot || "";
      if (file.size) {
        if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 500000) {
          throw new Error("Choose a PNG, JPEG or WebP under 500 KB.");
        }
        screenshot = await fileData(file);
      }
      const values = Object.fromEntries(["date", "query", "record", "owner", "recordStatus", "goods", "notes", "status"]
        .map(key => [key, data.get(key).trim()]));
      values.notes = values.notes.replace(/^\[Batch import\]\s*/, "");
      if (!values.notes || !values.query) throw new Error("Enter the exact query and a finding.");
      putEvidence(candidate.name, { ...values, id: entry?.id || crypto.randomUUID(), key: check?.key || entry.key,
        category, label, source, screenshot }, Boolean(entry));
      announce("Evidence saved.");
    }, "Save evidence", entry ? `<button type="button" data-action="remove-evidence" data-value="${esc(entry.id)}">Remove evidence</button>` : "");
}

function autoEvidence(check, result, query) {
  return { id: crypto.randomUUID(), key: check.key, label: check.label, category: check.category,
    status: result.status, date: dateStamp(), query, source: result.source, record: result.record || "",
    owner: "", recordStatus: "", goods: "", notes: result.notes, screenshot: "" };
}

async function lookupDomain(candidate, check) {
  const response = await fetch("/api/domain?name=" + encodeURIComponent(check.key));
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  putEvidence(candidate.name, autoEvidence(check, result, check.key));
  return result.status;
}

async function lookupCompany(candidate) {
  const response = await fetch("/api/companies-house?name=" + encodeURIComponent(candidate.name));
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  if (!result.matches) throw new Error(result.notes);
  const matches = result.matches.map(item => `${item.name} (${item.number}, ${item.status || "status unlisted"})`);
  const check = checksFor(candidate.name, project.scope).find(item => item.key === "company-UK");
  const notes = `API returned ${result.total} results. Review exact and similar companies, including name variants.` +
    (matches.length ? " First results: " + matches.join("; ") + "." : "");
  putEvidence(candidate.name, autoEvidence(check, { status: "Unverified", source: result.source, notes }, candidate.name));
  return "Companies House results saved for review.";
}

function download(name, contents, type) {
  const url = URL.createObjectURL(new Blob([contents], { type }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function exportCsv() {
  const rows = [["Name", "Pronunciation", "Stage", "Brand story", "Screening summary", "Category", "Check", "Current outcome",
    "Evidence outcome", "Date", "Query", "Source", "Record", "Owner", "Record status", "Goods/services/scope", "Findings", "Screenshot attached"]];
  for (const candidate of project.candidates) {
    const prefix = [candidate.name, candidate.pronunciation, stageLabels[candidate.stage], candidate.story, candidate.notes];
    const checks = checksFor(candidate.name, project.scope);
    for (const entry of candidate.evidence) {
      if (!checks.some(check => check.key === entry.key && check.category === entry.category)) {
        checks.push({ key: entry.key, category: entry.category, label: entry.label });
      }
    }
    for (const check of checks) {
      const entries = checkHistory(candidate, check);
      const base = [...prefix, check.category, check.label, checkOutcome(entries)];
      if (!entries.length) rows.push([...base, ...Array(10).fill("")]);
      for (const entry of entries) rows.push([...base, entry.status, entry.date, entry.query, entry.source, entry.record,
        entry.owner, entry.recordStatus, entry.goods, entry.notes, entry.screenshot ? "Yes" : ""]);
    }
  }
  const cell = value => {
    const text = String(value);
    const safe = /^[\s\u0000-\u001f]*[=+\-@]/.test(text) || /^[\t\r\n]/.test(text) ? "'" + text : text;
    return '"' + safe.replaceAll('"', '""') + '"';
  };
  download("brand-screening.csv", "\uFEFF" + rows.map(row => row.map(cell).join(",")).join("\r\n"), "text/csv;charset=utf-8");
}

document.addEventListener("input", event => {
  if (event.target.id !== "search") return;
  screen.search = event.target.value;
  document.querySelector("#candidate-rows").innerHTML = candidateRows();
});

document.addEventListener("submit", event => {
  if (event.target.id !== "scope-form") return;
  event.preventDefault();
  const scope = Object.fromEntries([...new FormData(event.target)].map(([key, value]) => [key, value.trim()]));
  const extensions = [...new Set(scope.extensions.toLowerCase().split(",").map(ext => ext.trim().replace(/^\./, "")).filter(Boolean))];
  const languages = [...new Set(scope.languages.split(",").map(language => language.trim()).filter(Boolean))];
  if (!extensions.length || extensions.length > 12 ||
      extensions.some(ext => !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)?[a-z]{2,63}$/.test(ext) ||
        ext.split(".").some(label => label.length < 2))) {
    announce("Enter up to 12 valid extensions, such as com, com.au, org.");
    return;
  }
  if (!languages.length || languages.length > 20 || !scope.title || !scope.sectors || !scope.classes) {
    announce("Enter a project title, industries, classes and up to 20 languages.");
    return;
  }
  try {
    save({ ...project, scope: { ...scope, extensions: extensions.join(", "), languages: languages.join(", ") } });
    announce("Research scope saved.");
    render();
  } catch (error) {
    announce(error.message);
  }
});

document.addEventListener("click", async event => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const { action, value } = button.dataset;
  const candidate = currentCandidate();
  const checks = candidate ? checksFor(candidate.name, project.scope) : [];
  const check = checks.find(item => item.key === value);
  const entry = candidate?.evidence.find(item => item.id === value);
  try {
    switch (action) {
      case "filter": screen.filter = Number(value); render(); break;
      case "category": screen.category = value; render(); break;
      case "new": candidateForm(); break;
      case "bulk": bulkForm(); break;
      case "edit-candidate": candidateForm(candidate); break;
      case "evidence": evidenceForm(candidate, check); break;
      case "edit-evidence": evidenceForm(candidate, checks.find(item => item.key === entry.key), entry); break;
      case "close": dialog.close(); break;
      case "remove-candidate":
        if (window.confirm("Remove " + candidate.name + " and its evidence from this workspace?")) {
          save({ ...project, candidates: project.candidates.filter(item => item.name !== candidate.name) });
          dialog.close();
          location.hash = "candidates";
        }
        break;
      case "remove-evidence":
        if (window.confirm("Remove this evidence entry?")) {
          updateCandidate(candidate.name, { evidence: candidate.evidence.filter(item => item.id !== value) });
          dialog.close();
          render();
        }
        break;
      case "lookup-domain":
        button.disabled = true;
        announce(check.key + " · " + await lookupDomain(candidate, check));
        render();
        break;
      case "lookup-all": {
        button.disabled = true;
        const domains = checks.filter(item => item.category === "Domain");
        const queue = [...domains];
        const results = await Promise.all(Array.from({ length: Math.min(queue.length, 3) }, async () => {
          let saved = 0;
          while (queue.length) {
            try {
              await lookupDomain(candidate, queue.shift());
              saved++;
            } catch (error) {
              announce(error.message);
            }
          }
          return saved;
        }));
        announce(results.reduce((sum, count) => sum + count, 0) + " of " + domains.length + " domain lookup results saved.");
        render();
        break;
      }
      case "lookup-company":
        button.disabled = true;
        announce(await lookupCompany(candidate));
        render();
        break;
      case "csv": exportCsv(); break;
      case "print": window.print(); break;
      case "backup": download("brand-screening-backup.json", JSON.stringify(project, null, 2), "application/json"); break;
      case "restore":
        openForm("Restore backup", '<p>Restoring a backup replaces this browser’s current workspace.</p><label>Backup file<input name="backup" type="file" accept=".json,application/json" required></label><label><span><input type="checkbox" name="confirmed" required> Replace the current workspace</span></label>', async data => {
          try {
            save(validate(JSON.parse(await data.get("backup").text())));
          } catch (error) {
            if (error instanceof SyntaxError) throw new Error("Choose a valid JSON backup file.");
            throw error;
          }
          announce("Backup restored.");
        }, "Restore backup");
        break;
    }
  } catch (error) {
    announce(error.message);
  } finally {
    button.disabled = false;
  }
});

window.addEventListener("hashchange", () => {
  if (dialog.open) dialog.close();
  screen.category = "Web";
  render();
  window.scrollTo(0, 0);
});
render();

// "Review in workspace" from the simple form opens /workspace?import=<run id>.
const importId = new URLSearchParams(location.search).get("import");
if (importId) {
  history.replaceState(null, "", location.pathname + location.hash);
  fetch("/api/download?inline=1&file=workspace-backup.json&id=" + encodeURIComponent(importId))
    .then(response => { if (!response.ok) throw new Error(); return response.json(); })
    .then(data => {
      if (!confirm("Load this research run? It replaces the workspace saved in this browser.")) return;
      save(validate(data));
      render();
      announce("Research run loaded.");
    })
    .catch(() => announce("Could not load that research run."));
}
