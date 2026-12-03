const app = document.querySelector("#app");
const LAST_RUN = "brand-research-last-run";
const STEPS = [
  ["Phase 1", "AI is creating name ideas"],
  ["Phase 2", "Searching Google for each name"],
  ["Phase 3", "Checking domains, social, trademark and company leads"],
  ["Phase 4", "Writing the PDF and Excel report"],
];
const FILES = [
  ["Brand_Research_Report.pdf", "PDF report"],
  ["Brand_Research_Database.xlsx", "Excel database"],
  ["Brand_Research_Report.txt", "Text report"],
];
let config;
let pollTimer;

const esc = value => String(value ?? "").replace(/[&<>"']/g, char =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);

function remember(id) {
  try { id ? localStorage.setItem(LAST_RUN, id) : localStorage.removeItem(LAST_RUN); } catch { /* storage optional */ }
}
function recall() {
  try { return localStorage.getItem(LAST_RUN); } catch { return null; }
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Request failed.");
  return data;
}

function choices(name, values, type, checked, labels = {}) {
  return values.map(value => `<label class="choice"><input type="${type}" name="${name}" value="${esc(value)}"
    ${checked.includes(value) ? "checked" : ""}> ${esc(labels[value] || value)}</label>`).join("");
}

function renderForm(message = "") {
  clearTimeout(pollTimer);
  const warnings = [];
  if (!config.gemini) warnings.push('<div class="alert bad">GEMINI_API_KEY is missing in .env. Name generation cannot start.</div>');
  if (!config.serpapi) warnings.push('<div class="alert">SERPAPI_API_KEY is missing. Names and domains will run; Google, social and trademark searches stay pending.</div>');
  app.innerHTML = `
    <form class="card brief" id="brief">
      <div class="brief-head">
        <div><h1>Create your global brand</h1>
          <p class="muted">Fill in the brief and press Generate. Names, checks and the report are created automatically.</p></div>
        <label class="field title-field">Project / client name
          <input type="text" name="title" maxlength="150" placeholder="e.g. Rahman Group global brand" required></label>
      </div>
      ${warnings.join("")}${message ? `<div class="alert bad">${esc(message)}</div>` : ""}
      <div class="columns">
        <div class="column">
          <fieldset><legend>Business industries</legend>
            <div class="options">${choices("industries", config.industries, "checkbox", config.industries)}</div></fieldset>
          <fieldset><legend>Name length</legend>
            <div class="options">${choices("length", config.lengths, "radio", ["3-6"], { "3-6": "5–6 letters", "6-8": "6–8 letters · best for free .com" })}</div></fieldset>
          <fieldset><legend>Domain extensions</legend>
            <div class="options">${choices("extensions", config.extensions, "checkbox", ["com", "com.au"],
              Object.fromEntries(config.extensions.map(ext => [ext, "." + ext])))}</div></fieldset>
        </div>
        <div class="column">
          <fieldset><legend>Brand personality</legend>
            <div class="options two">${choices("personality", config.personalities, "radio", [config.personalities[0]])}</div></fieldset>
          <fieldset><legend>Cultural inspiration</legend>
            <div class="options two">${choices("culture", config.cultures, "radio", [config.cultures[0]])}</div></fieldset>
          <fieldset><legend>Number of name ideas</legend>
            <div class="range"><output id="count-out">35</output><input type="range" name="count" min="30" max="50" value="35"
              aria-label="Number of names"></div></fieldset>
        </div>
        <div class="column">
          <fieldset><legend>Target countries</legend>
            <div class="options four">${choices("countries", config.countries, "checkbox", config.countries)}</div></fieldset>
          <label class="field">Additional instructions
            <textarea name="instructions" maxlength="800" rows="3">Invented word, globally pronounceable, suitable for a multinational holding company.</textarea></label>
        </div>
      </div>
      <div class="submit-row">
        <div class="estimate" id="estimate"></div>
        <button class="primary" ${config.gemini ? "" : "disabled"}>Generate research →</button>
      </div>
    </form>`;
  const form = document.querySelector("#brief");
  form.addEventListener("input", () => updateEstimate(form));
  form.addEventListener("submit", event => { event.preventDefault(); submit(form); });
  updateEstimate(form);
}

function readForm(form) {
  const data = new FormData(form);
  return {
    title: data.get("title").trim(),
    industries: data.getAll("industries"),
    personality: data.get("personality"),
    length: data.get("length"),
    culture: data.get("culture"),
    countries: data.getAll("countries"),
    extensions: data.getAll("extensions"),
    count: Number(data.get("count")),
    instructions: data.get("instructions").trim(),
  };
}

function updateEstimate(form) {
  const brief = readForm(form);
  document.querySelector("#count-out").textContent = brief.count;
  // Two web searches per name, then sector, social, trademark and company searches for the top five.
  const searches = 2 * brief.count + 5 * (brief.industries.length + 4 + 2 * brief.countries.length) + 1;
  const box = document.querySelector("#estimate");
  const left = config.serpapi_left;
  const over = typeof left === "number" && searches > left;
  box.className = "estimate" + (over ? " over" : "");
  box.textContent = config.serpapi
    ? `About ${searches} Google searches` + (typeof left === "number" ? ` · ${left} left this month.` : ".") +
      (over ? " Choose fewer names or countries." : " Takes about 10–25 minutes.")
    : "Google searches are off. Only AI names and domain checks will run.";
  document.querySelector("#brief .primary").disabled = !config.gemini || over;
}

async function submit(form) {
  const brief = readForm(form);
  const problems = [
    !brief.industries.length && "industry", !brief.countries.length && "target country",
    !brief.extensions.length && "domain extension",
  ].filter(Boolean);
  if (problems.length) return renderError(form, "Choose at least one " + problems.join(", ") + ".");
  const button = form.querySelector("button");
  button.disabled = true;
  button.textContent = "Starting…";
  try {
    const { id } = await api("/api/run", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(brief),
    });
    remember(id);
    poll(id);
  } catch (error) {
    button.disabled = false;
    button.textContent = "Generate research";
    renderError(form, error.message);
  }
}

function renderError(form, message) {
  form.querySelector(".alert.bad")?.remove();
  form.insertAdjacentHTML("afterbegin", `<div class="alert bad">${esc(message)}</div>`);
  form.scrollIntoView({ behavior: "smooth" });
}

async function poll(id) {
  clearTimeout(pollTimer);
  let run;
  try {
    run = await api("/api/run?id=" + encodeURIComponent(id));
  } catch {
    remember(null);
    return renderForm();
  }
  if (run.running) {
    renderProgress(run);
    pollTimer = setTimeout(() => poll(id), 3000);
  } else if (run.exit_code === 0) {
    renderResult(run);
  } else {
    renderFailed(run);
  }
}

function renderProgress(run) {
  const text = run.log.join("\n");
  const reached = STEPS.filter(([marker]) => text.includes(marker)).length;
  app.innerHTML = `<div class="card"><h1>Research in progress</h1>
    <p class="muted">You can leave this page open. It updates every few seconds.</p>
    <ol class="steps">${STEPS.map(([, label], index) =>
      `<li class="${index < reached - 1 ? "done" : index === reached - 1 ? "now" : ""}">${label}</li>`).join("")}</ol>
    <details><summary>Technical log</summary><pre>${esc(text) || "Starting…"}</pre></details></div>`;
}

function renderFailed(run) {
  const text = run.log.join("\n");
  app.innerHTML = `<div class="card"><h1>Research stopped</h1>
    <div class="alert bad">${esc(run.log.filter(line => /stopped|error|missing/i.test(line)).pop() ||
      (run.exit_code === null ? "The server was restarted during the run." : "The run did not finish."))}</div>
    <pre>${esc(text)}</pre>
    <p class="note">Gemini sometimes reports high demand (HTTP 503). Wait a few minutes and try again.</p>
    <div class="downloads"><button data-action="new">New research</button></div></div>`;
}

function comTag(status) {
  const map = { "No registration record": ["good", ".com may be free"], Taken: ["bad", ".com taken"] };
  const [kind, label] = map[status] || ["", ".com " + status.toLowerCase()];
  return `<span class="tag ${kind}">${esc(label)}</span>`;
}

function nameCards(list, top = false) {
  return list.map(item => `<article class="name ${top ? "top" : ""}"><header><h3>${esc(item.name)}</h3>
    <div class="chips">${comTag(item.com)}${item.score === null ? "" : `<span class="tag">flags ${item.score}</span>`}</div></header>
    <p class="muted">${esc(item.pronunciation)}</p><p>${esc(item.story)}</p></article>`).join("");
}

function renderResult(run) {
  const { summary } = run;
  const files = FILES.filter(([file]) => run.files.includes(file));
  app.innerHTML = `
    <div class="card"><div class="row"><h1>Your brand research is ready</h1>
      <button data-action="new">New research</button></div>
      <p class="muted">Ranked automatically by fewest conflicts found. Lower flags = fewer problems seen so far.</p>
      <div class="alert">Download the PDF and Excel now. Files on the server are removed when it restarts.</div>
      <div class="downloads">${files.map(([file, label]) =>
        `<a class="button" href="/api/download?id=${encodeURIComponent(run.id)}&file=${file}">⬇ ${label}</a>`).join("")}</div></div>
    <section class="card"><h2>Top 3 recommendations</h2><div class="names">${nameCards(summary.finalists, true)}</div></section>
    ${summary.deep.length ? `<section class="card"><h2>Also checked in detail</h2><div class="names">${nameCards(summary.deep)}</div></section>` : ""}
    ${summary.shortlist.length ? `<section class="card"><h2>Shortlist</h2><div class="names">${nameCards(summary.shortlist)}</div></section>` : ""}
    ${summary.others.length ? `<section class="card"><h2>Other ideas</h2><div class="chips">${summary.others.map(name =>
      `<span class="tag">${esc(name)}</span>`).join("")}</div></section>` : ""}
    <p class="note">This is preliminary screening, not legal clearance. Confirm trademarks and company names in the official registers before using a name.</p>`;
}

app.addEventListener("click", event => {
  if (event.target.closest("[data-action=new]")) {
    remember(null);
    renderForm();
  }
});

try {
  config = await api("/api/config");
  const last = recall();
  if (last) poll(last); else renderForm();
} catch (error) {
  app.innerHTML = `<div class="alert bad">Could not reach the local server. ${esc(error.message)}</div>`;
}
