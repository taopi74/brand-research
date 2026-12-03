# Brand Research Automation

Generate parent-brand candidates, collect preliminary evidence and prepare a review packet for apparel, education, logistics, consultancy and facilities management. The Python CLI runs batch research. The browser workspace handles manual evidence, shortlist decisions and screenshots.

## Start here

Use Python 3.10 or newer. From the project folder on macOS or Linux:

```sh
cd brand-screening
./setup.sh
.venv/bin/python main.py --demo
```

On Windows, run `python -m venv .venv`, then `.venv\Scripts\python -m pip install -r requirements.txt`. Copy `.env.example` to `.env`. Substitute `.venv\Scripts\python` for `.venv/bin/python` in the commands below.

The offline demo writes 40 draft ideas and a report with pending research in `runs/demo/`. It makes no network requests. Each project folder has its own SQLite database and outputs.

## Live research

1. Add `GEMINI_API_KEY` from Google AI Studio to `.env`. Gemini generates a raw pool of 150 ideas and selects 50 drafts by creative fit by default and writes preliminary linguistic notes for the five detailed candidates. `GEMINI_MODEL` defaults to `gemini-3.8-flash`.
2. Add `SERPAPI_API_KEY` for automated Google search results. SerpApi is a separate service. Google closed Custom Search JSON API to new customers. Consult the provider dashboard for quotas and pricing before a batch. A complete 50-name run with the default sectors requests about 225 Google searches before retries.
3. Optionally add `COMPANIES_HOUSE_API_KEY` for UK company leads and `ABN_LOOKUP_GUID` for Australian ABN leads. Verify Australian name availability with ASIC.
4. Run:

```sh
.venv/bin/python main.py --out runs/client-name
```

Keep API keys in `.env` or environment variables. The CLI and local server load `.env` from the project folder. Name generation sends the brief to Gemini. Research sends the relevant terms to SerpApi, Google Gemini, registry RDAP servers and Companies House when enabled.

[Gemini API keys](https://aistudio.google.com/app/apikey) · [Gemini 3.8 Flash](https://aistudio.google.com/docs/models/gemini-3.8-flash) · [SerpApi Google Search](https://serpapi.com/search-api) · [Google Custom Search API notice](https://developers.google.com/custom-search/v1/overview) · [Companies House API](https://developer.company-information.service.gov.uk/get-started)

### Run individual phases or resume

```sh
.venv/bin/python main.py 1 --out runs/client-name --count 50
.venv/bin/python main.py 2 --out runs/client-name
.venv/bin/python main.py 3 --out runs/client-name
.venv/bin/python main.py 4 --out runs/client-name
```

Use the same output folder and omit initialization flags when resuming. Completed checks are reused. Pending, transient or unsuccessful checks can be retried, and `--refresh` repeats completed checks in the requested phases. Run one batch at a time per project folder.

- `--pool-size 200` expands the Gemini creative pool. To skip the extra creative selection call, set `--pool-size` equal to `--count`. The live run saves `raw_names.json` for review.
- `--initial-only` on Phase 3 runs base domains, the configured UK and AU sources, and the supplied trademark export. Run Phase 4 for an initial workbook, review it, then run Phase 3 with `--deep-names` to select the five candidates for detailed screening.
- `--seed` uses the 40 bundled drafts and runs configured searches. `--names-file path/to/names.json --count N` starts with 30 to 50 supplied names in the same format as the generated `names.json`. Each name must have 3 to 6 ASCII letters.
- `--brief path/to/brief.json` overrides `title`, `sectors`, `classes`, `extensions` or `languages` on initialization. Use commas between sectors, extensions and languages. Defaults are `.com`, `.com.au`, `.net` and `.org`.
- `--deep-names AVENI,ORVEL,NIVARO,BAYOR,TARON` selects the five candidates for Phase 3. Otherwise, Phase 3 saves a provisional list based on the signals collected. Use this flag in a new Phase 3 run to change that list.
- `--workers 1` reduces parallel provider requests. Use a different project output folder to start over with a different brief or candidate list.

## Coverage and evidence

| Check | What the batch collects |
| --- | --- |
| Web | Exact and spelling variant queries for every name. Five sector queries per detailed candidate with the default brief. Links and exact-title hit counts are search leads. |
| Domains | Authoritative RDAP for each name and extension. A record confirms registration. A missing record requires registrar confirmation. `.com.au` also requires an eligibility check. Detailed screening can check namegroup.com as a fallback, and links to .co registrars when the registry has no RDAP endpoint. |
| Social | Google-indexed exact profile URLs for Instagram, Facebook, LinkedIn and TikTok for the five detailed candidates. Confirm current use on each platform. |
| Trademark | Indexed leads and direct search links for Australia, Bangladesh, the USA, the UK, Canada, the UAE, the EU and India, plus official WIPO and Madrid review tasks. Registry access and search coverage vary. |
| Company | Indexed leads and official company-register links across the eight markets. Optional direct Companies House and ABN Lookup results. ABN records are distinct from ASIC availability. Record the actual US states, Canadian provinces, EU members and UAE emirates or free zones searched. |
| Language | Gemini triage of the configured languages for the five detailed candidates. Add fluent reviewer findings before treating a language check as resolved. |

For automatic exact and similarity matching within an authorized trademark export, give Phase 3 a UTF-8 CSV:

```text
jurisdiction,mark,record_id,status,owner,classes,goods_services,source_url
```

Use `Australia`, `Bangladesh`, `USA`, `UK`, `Canada`, `UAE`, `EU`, `India`, `WIPO` or `Madrid` in the jurisdiction column. Supply an export you are authorized to use. The report records the file name and number of rows screened. Matching checks exact marks, word matches within longer marks, spelling variants and eligible Soundex matches. Soundex is a lead for human pronunciation review. An export covers only the records supplied. Use the official portal to verify record status, related goods and services, and search coverage.

Results from the batch are preliminary. The flags score is a review-order aid based on observed search leads, registered `.com` domains, dataset matches and AI language concerns. A zero or blank score does not establish availability or trademark clearance. Initial ordering uses the number of completed web, RDAP and export checks before comparing flags. Review creative fit and actual source records before moving a name to the shortlist.

[IANA RDAP registry](https://www.iana.org/assignments/rdap-dns) · [auDA eligibility](https://www.auda.org.au/au-domain-names/the-different-au-domain-names/au-direct-domain-names/) · [WIPO coverage and search terms](https://www.wipo.int/en/web/global-brand-database/terms_and_conditions) · [USPTO bulk data](https://www.uspto.gov/trademarks/apply/check-status-view-documents/trademark-bulk-data) · [ABN Lookup web services](https://abr.business.gov.au/Tools/WebServices/1000) · [ASIC name availability](https://www.asic.gov.au/online-services/search-asic-registers/business-names-register)

## Review in the browser

```sh
.venv/bin/python server.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). In **Research scope**, save a backup of any existing project. Then restore the batch project's `workspace-backup.json`. Restore replaces the data for that browser address. Use a different port, such as `--port 8766`, to keep projects in separate browser storage.

Review each lead and add your findings with a source URL and optional screenshot. Use the stage control to select ten shortlisted names, five for detailed review and three finalists. Export an updated browser backup. Keep its candidate list and scope aligned with the batch run. Change scope or replace candidates by starting a new batch project.

```sh
.venv/bin/python main.py 4 --out runs/client-name --reviewed /path/to/reviewed-backup.json
```

Give that backup again when regenerating the reviewed reports. Exports stay marked Draft until 10 shortlisted names, five detailed candidates, three finalists, specialist reviews in the recorded scope and finalist profiles are present. Links with access gaps stay Unverified. Optional ABN leads and fallback domains do not count against completion. The source records collected by the batch remain in SQLite. A browser backup includes the recorded reviewer findings and screenshot images.

## Output files

- `Brand_Research_Database.xlsx` contains sortable and filterable Candidates, Review queue, Evidence and Scope sheets.
- `Brand_Research_Report.pdf` and `Brand_Research_Report.txt` contain the 3/5/10 review groups and initial names. Page count varies with the evidence collected.
- `names.json`, `research_results.json`, `domain_results.json` and `social_results.json` contain the machine-readable data.
- `workspace-backup.json` makes the batch easy to open in the local browser.
