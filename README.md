# HTS platform

Finds the US tariff code (HTS) of an item and works out its import duty.

![The opening screen: a cargo ship and a world map with a shipment on its way to the United States](docs/opening.jpg)

## Built with

| Tool | What it does here |
|---|---|
| **LangGraph** | Runs a classification as a graph of steps, with a loop back to the model when it needs another heading |
| **LangChain** | Calls the language model (Gemini) |
| **LangSmith** | Records every step: output, time, errors, the full prompt and the tokens |
| **RAG** | The model answers from retrieved tariff headings, legal notes and 34,907 US Customs rulings |
| **pgvector and ONNX** | Search by meaning, with an embedding model that runs inside the app |
| **FastAPI, Postgres (Supabase), Vercel, GitHub Actions** | API and pages, database, hosting, loading new USITC releases |

## How an item is classified

```mermaid
flowchart LR
    item([Item description]) --> find_headings
    find_headings --> find_notes
    find_notes --> ask_model
    ask_model -->|answer is complete| check_answer
    ask_model -->|names a heading it was not shown| add_headings
    add_headings --> find_notes
    check_answer --> reply([Code, or a question])
```

1. `find_headings`: searches the customs rulings and the schedule for the likeliest headings. No model.
2. `find_notes`: looks up the section and chapter notes that matter for them. No model.
3. `ask_model`: the model reads the official text and picks. Usually one call, three at most.
4. `check_answer`: compares the answer with the loaded schedule, so an invented or retired code cannot be returned.

It is a fixed workflow, not an agent: the model does not choose tools. The graph is in `classify` in `api/services/classifier.py`. How to see each step: [Monitoring](#monitoring).

## Layout
- `api/routers/app_page.html`: the screen. Describe an item, answer a question when a fact is missing, get the code and the duty. `api/routers/opening.js` draws the opening scene in the browser (sea in WebGL, ship and map in canvas, no video or pictures): real products from the rulings with their code and the duty of today (`/api/hts/examples`), on the map from `offline/build_map.py`. `api/routers/app.css` is the look of this page and of the update page, `api/routers/fonts/` its fonts (Open Font License).
- `api/services/classifier.py`: description to HTS code in one model call. A search in the customs rulings and the schedule gives the 12 likeliest headings, and the section and chapter notes that matter for them are looked up (`legal_notes`): definitions, inclusions, exclusions, subheading, additional U.S. and statistical notes. Notes about other headings only and quota notes are left out, notes that a used note refers to are added. The model also sees the closest customs ruling under each heading. Neither step needs the model. The model then gets their official outlines and those notes, picks the heading and lists the lines still possible. It also sees the next 38 headings by title. If it names a heading without an outline, it is asked again with that outline, three calls at most. A fact it had to assume adds the line that fits otherwise. The result is a code, or a question with those lines as choices, and the official text of the notes the model says it relied on. Codes always come from the live schedule, so a retired or invented code cannot be returned. When the model is not available, the user picks one of the 12 closest headings and goes down its outline, without the model.
  The steps are a LangGraph graph: `find_headings`, `find_notes`, `ask_model`, `add_headings` (only when it is asked again), `check_answer`. See Monitoring.
- `api/services/indices.py`: the live schedule in memory, the search, and the table `answer`: an item already worked out needs no model call. A new schedule, model or prompt starts afresh; delete a row to have one item worked out again.
- `api/services/rulings.py`: finds those headings from 34,907 rulings of US Customs (`rulings/rulings.npz`) and the search in the schedule. `offline/build_rulings.py` makes the file from the public ruling letters of rulings.cbp.gov, 2000 to 2025, taken from the copy at huggingface.co/datasets/orlandowhite/hts-cross-rulings. Rulings that a later letter in it revokes or modifies are left out; others may have been replaced since, so check a ruling before relying on it.
- `api/services/tariff.py`: picks the rate column for the origin, adds the China, country and Canada duties minus their exemptions, works out the amount. Section 232 (metals, vehicles, wood, medicines, chips, drones): the normal rate is in the total when the code alone proves that it applies (chapters 72, 73, 74, 76, cars). In every other case the page lists what the goods must be and the total for each. Solar products (per kg and per watt), parts certified for making or repairing vehicles, and Russian aluminum are not calculated. `warnings` and `not_included` must be shown to the user: the result is not the full landed duty.
  Nothing about countries is typed in: column 2 countries, trade agreement members, the countries and last day of each trade program (GSP, CBERA, AGOA, CBTPA) and the GSP lapse are read from the General Notes, EU members and the China, Canada and country duties from chapter 99. A version where they cannot be read is not made live. The embargo hint for Cuba and North Korea is typed in: it stands in no note.
- `api/services/duty_programs.py`: which extra duties count, are Section 232 or have ended. The schedule does not say this, so a person decides it on the **Schedule versions** page and it is kept in the table `duty_program`. A duty is recognized by the wording of its legal note, not by its number. New or reworded ones, and known ones that disappeared, stop a version from going live until they are decided. `duty_programs.json` only fills the table the first time.
  For Section 232 the product lists, origins and rates of each heading are read from the note (`note_headings` in `update_schedule.py`), and so is which of them are free of the country duty. When a heading applies ("at least 85% of the steel was melted in the United States") is decided by a person too, in the table `duty_heading`, first filled from `duty_headings.json`. A heading nobody decided never sets a total.
- `api/services/schedule_update.py`: loads a USITC release as a draft version, tags and summarizes its notes. `notes_parser.py` and `notes_files.py` read the PDFs.
- `api/services/llm.py`: the model, called through LangChain, Gemini by default. Its free tier gave 15 requests a minute and 500 a day in December 2026, so roughly 400 new items a day.
- `model/`: bge-small-en-v1.5 (MIT license, 8-bit ONNX), which turns a description into a search vector. No API needed.
- `offline/`: builds the files made from other sources: the rulings, the map. `country_master.csv` is the country list. Not used by the running app.

The General Notes are used for the duty (origins and programs), not for the code. Their origin rules are not checked.

## Hosting
`hts_db.dump`, the first copy of the database, is not part of this repository.

The app runs on Vercel, the database on Supabase, updates as a GitHub workflow.

1. **Supabase**: create a project in East US (North Virginia), next to the app. Copy the *Session pooler* address from Connect and put the password in it.
2. **GitHub**, Settings > Secrets and variables > Actions: add `DATABASE_URL` (that address) and `LLM_API_KEY` (the Gemini key).
3. **GitHub**, Actions > Load the database > Run workflow. It restores `hts_db.dump` from the release tagged `database` (upload the file there first), only into an empty database, and closes the tables to Supabase's public API.
4. **Vercel**: import this repository. Add `DATABASE_URL`, `LLM_API_KEY`, `APP_PASSWORD` and `UPDATE_PASSWORD`, then deploy. Use long passwords. After 10 wrong passwords in 15 minutes an address has to wait (`api/routers/login.py`).

Every push to `main` is then deployed.

## Monitoring
With `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` set in Vercel (a free account at smith.langchain.com), LangSmith records each new classification: the output, time and error of every step, the prompt, the model's answer and its tokens. A key works only in the region of its account, which the address of the LangSmith page shows. For `aws.smith.langchain.com` set `LANGSMITH_ENDPOINT=https://aws.api.smith.langchain.com`, and likewise for `eu` and `apac`. With the wrong region the log says 403 Forbidden. The item descriptions then go to LangSmith. An item answered from the table `answer` runs no steps, so it leaves no trace. Without the two variables nothing is sent.

## Update to a new USITC release
Open **Schedule versions** (`/api/hts/update`, login `UPDATE_PASSWORD`), press **Update from USITC** and run the workflow.

1. It downloads the schedule, the Chapter 99 lists, the General Notes and the notes of chapters 1 to 97, and checks them.
2. It saves everything in one step as a draft: a `document` row (release, status, checks, changes, duties), the codes in `node`, the notes in `gn_content_chunks` with their tags in `gn_chunk_tags`.
3. Codes whose wording did not change keep their search vector.
4. Long notes are summarized, up to 12 to a model call (about 80 calls for a first load). A note with the same text keeps its summary. If the daily quota runs out, run the workflow again later: the app works without them.
5. The page shows failed checks, things to review and what changed. **Make live** switches the app, and an older version can be made live again. A version with a failed check cannot go live.

Not updated: the text of the chapter 98 and 99 notes.

## Run it yourself
Python 3.12 and Postgres with pgvector.

```bash
pip install -r requirements.txt
```

Copy `.env.example` to `.env`, fill it in, restore `hts_db.dump`, then:

```bash
uvicorn main:app --port 8002
```

Tests: `pip install pytest httpx==0.27.2`, then `python -m pytest tests` (some run only when `DATABASE_URL` is set). With the app running, `APP_PASSWORD=... python tests/evaluate_classification.py http://localhost:8002` scores it on the 30 items in `tests/data/classification_items.csv`.

Notes check: `python update_schedule.py`, then `python tests/check_notes.py`, compares the parsed notes with the current USITC files (about 90 MB, no model calls).
