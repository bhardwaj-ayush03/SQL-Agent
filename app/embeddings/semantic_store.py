import logging
from math import hypot

import httpx

from app.config import settings
from app.embeddings.column_store import ColumnStore as KeywordStore

logger = logging.getLogger("uvicorn.error")


def embed(texts):
    model = f"models/{settings.gemini_embedding_model}"
    response = httpx.post(
        f"https://generativelanguage.googleapis.com/v1beta/{model}:batchEmbedContents",
        headers={"x-goog-api-key": settings.gemini_api_key},
        json={"requests": [
            {"model": model, "content": {"parts": [{"text": text}]}} for text in texts
        ]},
        timeout=20,
    )
    response.raise_for_status()
    entries = response.json()["embeddings"]
    if len(entries) != len(texts):
        raise ValueError("Incomplete embedding response")
    vectors = []
    for entry in entries:
        values = entry["values"]
        norm = hypot(*values)
        if not norm:
            raise ValueError("Empty embedding")
        vectors.append([value / norm for value in values])
    return vectors


class ColumnStore(KeywordStore):
    def search(self, question, top_k=5):
        if not self.cards:
            return []
        if not settings.gemini_api_key:
            return super().search(question, top_k)
        try:
            query, = embed([f"task: search result | query: {question}"])
            scored = []
            for start in range(0, len(self.cards), 16):
                batch = self.cards[start:start + 16]
                texts = [f"title: {c['table']} | text: {c['column'].replace('_', ' ')} ({c['dtype']})" for c in batch]
                for card, vector in zip(batch, embed(texts), strict=True):
                    score = sum(a * b for a, b in zip(query, vector, strict=True))
                    scored.append((score, card))
            scored.sort(key=lambda item: item[0], reverse=True)
            return [card for _, card in scored[:top_k]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Gemini embedding request failed (%s), using keyword matching", type(exc).__name__)
            return super().search(question, top_k)
