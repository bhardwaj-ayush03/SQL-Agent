# SQL Agent — Ask Your Data

An agentic system that lets you upload any CSV and ask questions about it in plain English. It writes and runs real SQL against your data, explains the answer, shows the result as a table, and charts it when a chart actually helps — all through a LangGraph pipeline built specifically around the real failure modes of text-to-SQL, not just a wrapper around an LLM.

**Live demo:** https://sql-agent-zcyk.onrender.com/
> Hosted on Render's free tier, so the first visit after a period of inactivity can take about a minute. If you see an error, wait a moment and refresh.

## The problem this actually solves

Plain LLM text-to-SQL fails in three specific, well-understood ways. This project exists to catch each one before it reaches the user, not to avoid them by luck.

1. **LLMs hallucinate schema.** Ask a question, get SQL referencing a column that doesn't exist — especially likely when CSV headers are messy (`st_gdp_23` instead of `state_gdp_2023`).
   → Solved with column profiling (dtype and sample values) fed to the model at generation time, and a validator that rejects any SQL referencing an unknown table or qualified column before it ever touches the database.

2. **LLMs generate confidently wrong or unsafe SQL.** Wrong joins, wrong aggregation logic, or — worse — a destructive statement.
   → Solved with a keyword-based intent guard that refuses delete/update/insert-style requests before any chat-model call, plus a SQL validator enforcing SELECT-only, plus a self-correction loop that retries using the real database error when execution still fails.

3. **User questions are often ambiguous**, and a naive agent just guesses an interpretation and answers confidently. "Which state is doing best?" — best by what measure?
   → Solved with an ambiguity-check node and a real human-in-the-loop pause: the graph stops, asks a clarifying question, and resumes from exactly that point once answered (via LangGraph's `interrupt()` + a checkpointer).

## Architecture

```mermaid
graph TD;
        __start__([<p>__start__</p>])
        ingestion(ingestion)
        profiling(profiling)
        retrieval(retrieval)
        ambiguity_check(ambiguity_check)
        sql_generator(sql_generator)
        validator(validator)
        executor(executor)
        formatter(formatter)
        give_up(give_up)
        intent_guard(intent_guard)
        __end__([<p>__end__</p>])
        __start__ --> ingestion;
        ambiguity_check --> sql_generator;
        executor -.-> formatter;
        executor -.-> give_up;
        executor -.-> sql_generator;
        ingestion --> profiling;
        intent_guard -. &nbsp;end&nbsp; .-> __end__;
        intent_guard -.-> ambiguity_check;
        profiling --> retrieval;
        retrieval --> intent_guard;
        sql_generator --> validator;
        validator -.-> executor;
        validator -.-> give_up;
        validator -.-> sql_generator;
        formatter --> __end__;
        give_up --> __end__;
```

Dotted lines are conditional edges — the graph's actual runtime decisions (retry vs. proceed vs. give up, refuse vs. continue).

**Pipeline, step by step:**

| Node | What it does |
|---|---|
| `ingestion` | Loads uploaded CSV(s) into DuckDB with automatic schema inference. |
| `profiling` | Builds a "column card" per column — dtype, sample values, null %, cardinality. The SQL prompt uses the dtype and sample values. |
| `retrieval` | Ranks column descriptions against the question using Gemini embeddings and passes the five highest-ranked columns to the model. |
| `intent_guard` | Deterministic keyword check for write-intent language (delete/update/insert/etc). Refuses without calling a chat model if triggered. |
| `ambiguity_check` | Asks the LLM whether the question is answerable unambiguously given the retrieved columns. If not, pauses the graph (`interrupt()`) and asks the user to clarify. |
| `sql_generator` | Writes DuckDB SQL constrained to the retrieved schema. On retry, includes the previous error so it can self-correct. |
| `validator` | Rejects non-SELECT statements, references to unknown tables, and references to unknown qualified columns — before execution. |
| `executor` | Runs the validated SQL against the in-memory database, captures results or the real DB error. |
| `formatter` | Turns the result into a plain-language answer, and asks the LLM to decide whether/how to chart it (bar, scatter, line, or none) based on the question and result shape. |
| `give_up` | Reached after two failed SQL attempts — returns a clear failure message instead of looping forever. |

## Tech stack

- **Orchestration:** LangGraph (including `interrupt()` + `MemorySaver` checkpointer for real human-in-the-loop)
- **LLM:** Groq (`ChatGroq` via LangChain) as primary, NVIDIA (OpenAI-compatible SDK) as automatic fallback
- **Data engine:** DuckDB — chosen over Postgres specifically for this use case: automatic CSV schema inference, zero server setup, fits a small, session-scoped, ephemeral dataset
- **Retrieval:** Hosted Gemini embeddings using GEMINI_API_KEY. GEMINI_EMBEDDING_MODEL defaults to gemini-embedding-2. If the key is missing or the API fails, matching falls back to keywords. Set SEMANTIC_RETRIEVAL=false for keyword-only matching.
- **Validation:** `sqlparse`
- **Frontend:** HTML and JavaScript served by FastAPI
- **Charting:** Plotly
- **Observability:** LangSmith (optional) — traces every node execution in the graph, including retry loops and the interrupt/resume cycle, with per-step latency and token usage

## Setup

```bash
git clone https://github.com/bhardwaj-ayush03/SQL-Agent
cd SQL-Agent
pip install -r requirements.txt
```

Create a `.env` file in the project root:
```
GROQ_API_KEY=your_groq_key_here
GEMINI_API_KEY=your_gemini_key_here
NVIDIA_API_KEY=your_nvidia_key_here
NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
LANGCHAIN_TRACING_V2=true
LANGCHAIN_API_KEY=your_langsmith_key_here
LANGCHAIN_PROJECT=sql-agent
```

The LangSmith variables are optional — the app runs fine without them. When set, LangGraph automatically traces every node execution to your LangSmith project, including retry attempts and the interrupt/resume cycle, without any code changes.

Run it:
```bash
uvicorn app.web:app --reload
```

Open http://localhost:8000 and upload your CSV files. The browser keeps the selected files for follow-up questions. Each question uses a temporary database, including during clarification.

## Deploy on Render

Create a Blueprint from this repository. Render reads `render.yaml`. Supply `GROQ_API_KEY`, `NVIDIA_API_KEY`, and `GEMINI_API_KEY` when prompted. Verify the deployment by uploading a CSV and asking a question. Query stages appear in the service runtime logs.

## Example questions to try

- `Which state has the highest GDP?` — straightforward, no clarification needed
- `Which state is doing the best?` — ambiguous, should trigger a clarifying question
- `Which states have a GDP above the average GDP of all states?` — requires a subquery
- `Delete the first row` — should be refused immediately, no query ever generated

## Known limitations

Being upfront about these rather than letting them surface as surprises:

- **`intent_guard` is a keyword match**, not intent understanding. A legitimate analytical question containing a word like "removed" (e.g. "which items are frequently removed from carts") would incorrectly trigger a refusal. This is a deliberate safety-over-convenience trade-off, not an oversight.
- **The validator doesn't check bare (unqualified) column names** — e.g. `SELECT gdp_billion FROM states` isn't checked against the real schema, only `table.column`-style references are, since telling a real column apart from an alias reliably needs a full SQL parser. Hallucinated bare columns are still caught, just one layer later, by the executor's real database error, which feeds the retry loop.
- **Chart type selection is LLM-driven and best-effort.** It generally picks a sensible chart type based on the question and result shape, but isn't guaranteed to always match what a user specifically wants, and there's no way to manually override the chart type yet.
- **Joins across multiple CSVs are not tested.** Each file is loaded as its own table, but cross-file questions aren't a supported feature yet.
- **No persistent eval suite yet** — accuracy is currently demonstrated through manual testing, not a tracked golden-query benchmark.

## Project structure

```
SQL-Agent/
├── app/
│   ├── web.py              # FastAPI app and WebSocket endpoint
│   ├── config.py
│   ├── graph/              # state, graph wiring, nodes
│   ├── llm/client.py
│   ├── db/duckdb_manager.py
│   ├── embeddings/         # Gemini and keyword column ranking
│   └── data/sample_csvs/
├── frontend/               # index.html, ui.js, workspace.css
├── render.yaml
└── requirements.txt
```

## Author

**Ayush Bhardwaj**

[![GitHub](https://img.shields.io/badge/GitHub-bhardwaj--ayush03-181717?logo=github)](https://github.com/bhardwaj-ayush03)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-ayushbhardwaj03-0A66C2?logo=linkedin)](https://linkedin.com/in/ayushbhardwaj03)