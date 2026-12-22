import logging
from math import hypot

from openai import APIError

from app.config import settings
from app.embeddings.column_store import ColumnStore as KeywordStore
from app.llm.client import nvidia_client

logger = logging.getLogger("uvicorn.error")


def embed(texts, input_type):
    response = nvidia_client.with_options(timeout=20, max_retries=0).embeddings.create(
        model=settings.nvidia_embedding_model,
        input=texts,
        encoding_format="float",
        extra_body={"input_type": input_type, "truncate": "END"},
    )
    entries = sorted(response.data, key=lambda entry: entry.index)
    if [entry.index for entry in entries] != list(range(len(texts))):
        raise ValueError("Incomplete embedding response")
    vectors = []
    for entry in entries:
        norm = hypot(*entry.embedding)
        if not norm:
            raise ValueError("Empty embedding")
        vectors.append([value / norm for value in entry.embedding])
    return vectors


class ColumnStore(KeywordStore):
    def search(self, question, top_k=5):
        if not self.cards:
            return []
        try:
            query, = embed([question], "query")
            scored = []
            for start in range(0, len(self.cards), 16):
                batch = self.cards[start:start + 16]
                texts = [f"{c['table']}: {c['column'].replace('_', ' ')} ({c['dtype']})" for c in batch]
                for card, vector in zip(batch, embed(texts, "passage"), strict=True):
                    score = sum(a * b for a, b in zip(query, vector, strict=True))
                    scored.append((score, card))
            scored.sort(key=lambda item: item[0], reverse=True)
            return [card for _, card in scored[:top_k]]
        except (APIError, ValueError) as exc:
            logger.warning("NVIDIA embedding request failed (%s), using keyword matching", type(exc).__name__)
            return super().search(question, top_k)
