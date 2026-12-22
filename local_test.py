# print_graph.py — run from project root

from app.db.duckdb_manager import DuckDBManager
from app.embeddings.column_store import ColumnStore
from app.llm.client import get_llm_client
from app.graph.build_graph import build_graph

db = DuckDBManager()
store = ColumnStore()
llm = get_llm_client()

graph = build_graph(db, llm, store)

print(graph.get_graph().draw_mermaid())