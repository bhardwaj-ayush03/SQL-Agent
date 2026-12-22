import asyncio
import logging
from pathlib import Path
from uuid import uuid4
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from plotly.offline import get_plotlyjs
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger("uvicorn.error")
app = FastAPI()
frontend = Path(__file__).resolve().parents[1] / "frontend"
app.mount("/assets", StaticFiles(directory=frontend), name="assets")


@app.get("/")
def index():
    return FileResponse(frontend / "index.html")


@app.get("/plotly.js")
def plotly():
    return Response(get_plotlyjs(), media_type="application/javascript")


@app.get("/health")
def health():
    return {"status": "ok"}


def create_agent():
    from app.db.duckdb_manager import DuckDBManager
    from app.config import settings
    if settings.semantic_retrieval:
        from app.embeddings.semantic_store import ColumnStore
    else:
        from app.embeddings.column_store import ColumnStore
    from app.graph.build_graph import build_graph
    from app.llm.client import get_llm_client

    db = DuckDBManager(":memory:")
    return db, build_graph(db, get_llm_client(), ColumnStore())


STAGES = {
    "ingestion": "Loading CSV data",
    "profiling": "Extracting column names and data types",
    "retrieval": "Finding columns relevant to your question",
    "intent_guard": "Checking the requested operation",
    "ambiguity_check": "Checking whether clarification is needed",
    "sql_generator": "Generating SQL",
    "validator": "Validating SQL",
    "executor": "Running the query",
    "formatter": "Preparing the answer and chart",
    "give_up": "Preparing a response",
}


@app.websocket("/ask")
async def ask(socket: WebSocket):
    from json import dumps
    from langgraph.types import Command

    origin = socket.headers.get("origin", "")
    if urlsplit(origin).netloc != socket.headers.get("host"):
        await socket.close(code=1008)
        return
    await socket.accept()
    query_id = uuid4().hex[:10]
    stage = "upload"
    logger.info("Query %s accepted", query_id)
    db = None
    try:
        with TemporaryDirectory() as folder:
            request = await asyncio.wait_for(socket.receive_json(), 60)
            names = request["files"]
            question = request["question"].strip()
            if not question or not isinstance(names, list) or not 1 <= len(names) <= 10:
                raise ValueError
            paths = []
            total = 0
            for i, name in enumerate(names):
                if Path(name).name != name or Path(name).suffix.lower() != ".csv":
                    raise ValueError
                data = await asyncio.wait_for(socket.receive_bytes(), 60)
                total += len(data)
                if total > 10 * 1024**2:
                    raise ValueError
                path = Path(folder, str(i), name)
                path.parent.mkdir()
                path.write_bytes(data)
                paths.append(str(path))

            stage = "engine initialization"
            logger.info("Query %s: %s", query_id, stage)
            await socket.send_json({"progress": "Preparing the analysis engine"})
            db, graph = await run_in_threadpool(create_agent)
            config = {"configurable": {"thread_id": "question"}}
            state = {"user_question": question, "csv_paths": paths, "sql_attempt_count": 0}
            while True:
                async for event in graph.astream(state, config, stream_mode="tasks"):
                    if "input" in event and event["name"] in STAGES:
                        stage = event["name"]
                        logger.info("Query %s: %s", query_id, stage)
                        await socket.send_json({"progress": STAGES[event["name"]]})
                snapshot = await graph.aget_state(config)
                result = snapshot.values
                if not snapshot.interrupts:
                    keys = ("final_answer", "generated_sql", "result_columns", "result_rows", "chart_spec")
                    await socket.send_text(dumps({k: result.get(k) for k in keys}, default=str))
                    break
                await socket.send_json({"clarification": snapshot.interrupts[0].value})
                reply = await asyncio.wait_for(socket.receive_text(), 600)
                state = Command(resume=reply)
        logger.info("Query %s complete", query_id)
        await socket.close()
    except WebSocketDisconnect:
        logger.info("Query %s disconnected during %s", query_id, stage)
    except (ValueError, KeyError, TypeError, AttributeError, asyncio.TimeoutError):
        logger.exception("Query %s failed during %s", query_id, stage)
        await socket.close(code=1008, reason=f"Request failed during {stage} (query {query_id}).")
    except Exception:
        logger.exception("Query %s failed during %s", query_id, stage)
        await socket.close(code=1011, reason=f"Failed during {stage} (query {query_id}).")
    finally:
        if db is not None:
            db.conn.close()
