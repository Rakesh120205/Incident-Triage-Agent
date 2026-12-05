"""Runbook retrieval (RAG) using TF-IDF.

This is real retrieval over real documents, but lexical rather than semantic.
To upgrade: embed the runbooks (sentence-transformers / an embeddings API) and
store them in Chroma or pgvector behind the same `search` method.
"""
from __future__ import annotations

import re
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

DEFAULT_DIR = Path(__file__).parent / "runbooks"


class RunbookRetriever:
    def __init__(self, directory: Path | str = DEFAULT_DIR):
        self.docs = []
        for path in sorted(Path(directory).glob("*.md")):
            text = path.read_text()
            lines = text.splitlines()
            title = lines[0].lstrip("# ").strip() if lines else path.stem
            match = re.search(r"^Category:\s*(\S+)", text, re.M)
            self.docs.append(
                {
                    "title": title,
                    "category": match.group(1) if match else path.stem,
                    "path": path.name,
                    "text": text,
                }
            )
        if not self.docs:
            raise FileNotFoundError(f"no runbooks found in {directory}")
        self._vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
        self._matrix = self._vectorizer.fit_transform([d["text"] for d in self.docs])

    def search(self, query: str, k: int = 2, min_score: float = 0.03) -> list:
        if not query.strip():
            return []
        scores = cosine_similarity(self._vectorizer.transform([query]), self._matrix)[0]
        ranked = sorted(range(len(self.docs)), key=lambda i: scores[i], reverse=True)[:k]
        results = []
        for i in ranked:
            if scores[i] < min_score:
                continue
            doc = self.docs[i]
            body = "\n".join(doc["text"].splitlines()[2:]).strip()
            results.append(
                {
                    "title": doc["title"],
                    "category": doc["category"],
                    "path": doc["path"],
                    "score": round(float(scores[i]), 3),
                    "excerpt": body[:500],
                }
            )
        return results
