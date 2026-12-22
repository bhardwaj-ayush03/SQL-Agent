import asyncio
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from plotly.offline import get_plotlyjs
from starlette.concurrency import run_in_threadpool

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
    from app.embeddings.column_store import ColumnStore
    from app.graph.build_graph import build_graph
    from app.llm.client import get_llm_client

    db = DuckDBManager(":memory:")
    return db, build_graph(db, get_llm_client(), ColumnStore())


@app.websocket("/ask")
async def ask(socket: WebSocket):
    from json import dumps
    from langgraph.types import Command

    origin = socket.headers.get("origin", "")
    if urlsplit(origin).netloc != socket.headers.get("host"):
        await socket.close(code=1008)
        return
    await socket.accept()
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

            db, graph = await run_in_threadpool(create_agent)
            config = {"configurable": {"thread_id": "question"}}
            state = {"user_question": question, "csv_paths": paths, "sql_attempt_count": 0}
            while True:
                result = await run_in_threadpool(graph.invoke, state, config)
                if not result.get("__interrupt__"):
                    keys = ("final_answer", "generated_sql", "result_columns", "result_rows", "chart_spec")
                    await socket.send_text(dumps({k: result.get(k) for k in keys}, default=str))
                    break
                await socket.send_json({"clarification": result["__interrupt__"][0].value})
                reply = await asyncio.wait_for(socket.receive_text(), 600)
                state = Command(resume=reply)
        await socket.close()
    except WebSocketDisconnect:
        pass
    except (ValueError, KeyError, TypeError, AttributeError, asyncio.TimeoutError):
        await socket.close(code=1008, reason="Invalid upload or session timed out.")
    except Exception:
        logging.exception("Question failed")
        await socket.close(code=1011, reason="Could not process this question.")
    finally:
        if db is not None:
            db.conn.close()
