"""Measure retrieval quality of an embedding model on a small labelled question set.

Usage (needs Ollama, not the database):
    uv run python -m evals.run                                  # the configured model
    uv run python -m evals.run --model bge-m3 --verbose
    uv run python -m evals.run --min-hit-rate 0.9               # exit code 1 if below

Every question in ``questions.jsonl`` names the file and a phrase of the passage that answers
it; a retrieved chunk is correct when it comes from that file and contains the phrase.
Questions with ``"file": null`` are off-topic: nothing should pass the score threshold.
Ranking is exact cosine similarity, so the numbers describe the model and the chunking.
"""

import argparse
import asyncio
import io
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from ollama import AsyncClient

from local_rag_system.config import Settings
from local_rag_system.repositories.ollama_repository import OllamaRepository
from local_rag_system.services.chunking_service import chunk_text
from local_rag_system.services.embedding_service import EmbeddingService
from local_rag_system.services.text_extraction_service import extract_sections

ROOT = Path(__file__).resolve().parent
CORPUS_DIRS = (ROOT.parent / "sample_docs", ROOT / "corpus")


@dataclass(frozen=True, slots=True)
class Question:
    text: str
    lang: str
    file: str | None
    evidence: str


@dataclass(frozen=True, slots=True)
class Chunk:
    file: str
    text: str

    def answers(self, question: Question) -> bool:
        # Line breaks inside a phrase depend on how the source file is wrapped.
        return self.file == question.file and question.evidence in " ".join(self.text.split())


@dataclass(frozen=True, slots=True)
class Result:
    question: Question
    rank: int | None  # 1-based rank of the first correct chunk
    correct_score: float  # score of that chunk
    top_score: float


def load_questions(path: Path = ROOT / "questions.jsonl") -> list[Question]:
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    return [Question(r["q"], r["lang"], r["file"], r.get("evidence", "")) for r in rows]


async def load_chunks(size: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(p for folder in CORPUS_DIRS for p in folder.iterdir()):
        for section in await extract_sections(path.name, path.read_bytes()):
            chunks += [Chunk(path.name, t) for t in chunk_text(section.text, size, overlap)]
    return chunks


async def evaluate(
    embeddings: EmbeddingService, chunks: Sequence[Chunk], questions: Sequence[Question]
) -> list[Result]:
    matrix = np.array(await embeddings.embed_documents([c.text for c in chunks]))
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    results = []
    for question in questions:
        vector = np.array(await embeddings.embed_query(question.text))
        scores = matrix @ (vector / np.linalg.norm(vector))
        order = np.argsort(-scores)
        hits = [
            (rank, float(scores[i]))
            for rank, i in enumerate(order, start=1)
            if chunks[i].answers(question)
        ]
        rank, score = hits[0] if hits else (None, 0.0)
        results.append(Result(question, rank, score, float(scores[order[0]])))
    return results


def hit_rate(results: Sequence[Result], top_k: int, min_score: float = 0.0) -> float:
    """Share of questions whose answer is in the top k and passes the threshold."""
    hits = [
        r.rank is not None and r.rank <= top_k and r.correct_score >= min_score for r in results
    ]
    return sum(hits) / len(hits) if hits else 0.0


def report(results: Sequence[Result], top_k: int, min_score: float) -> None:
    answerable = [r for r in results if r.question.file is not None]
    off_topic = [r for r in results if r.question.file is None]
    print(f"{'questions':<12}{'n':>4}{'hit@1':>8}{f'hit@{top_k}':>8}{'MRR':>8}{'+threshold':>12}")
    for lang in [*sorted({r.question.lang for r in answerable}), "all"]:
        group = [r for r in answerable if lang in ("all", r.question.lang)]
        mrr = sum(1 / r.rank for r in group if r.rank) / len(group)
        print(
            f"{lang:<12}{len(group):>4}{hit_rate(group, 1):>8.2f}{hit_rate(group, top_k):>8.2f}"
            f"{mrr:>8.2f}{hit_rate(group, top_k, min_score):>12.2f}"
        )
    passed = sum(r.top_score >= min_score for r in off_topic)
    print(f"off-topic questions that still get a chunk: {passed}/{len(off_topic)}")
    print("\nthreshold sweep (answers kept / off-topic questions let through)")
    for step in range(20, 72, 4):
        threshold = step / 100
        let_through = sum(r.top_score >= threshold for r in off_topic)
        kept = hit_rate(answerable, top_k, threshold)
        print(f"  {threshold:.2f}  {kept:.2f}  {let_through}/{len(off_topic)}")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate retrieval quality.")
    parser.add_argument("--model", help="embedding model (default: the configured one)")
    parser.add_argument("--dim", type=int, help="vector size, for models without a profile")
    parser.add_argument("--top-k", type=int, default=4)
    parser.add_argument("--chunk-size", type=int, default=800)
    parser.add_argument("--chunk-overlap", type=int, default=100)
    parser.add_argument("--min-hit-rate", type=float, default=0.0)
    parser.add_argument("--verbose", action="store_true", help="print every question")
    args = parser.parse_args()

    overrides = {"embedding_model": args.model, "embedding_dim": args.dim}
    settings = Settings(**{k: v for k, v in overrides.items() if v is not None})
    client = AsyncClient(host=settings.ollama_host, timeout=settings.ollama_timeout_seconds)
    embeddings = EmbeddingService(OllamaRepository(client, settings.num_ctx), settings)

    chunks = await load_chunks(args.chunk_size, args.chunk_overlap)
    questions = load_questions()
    for question in questions:
        if question.file is not None and not any(c.answers(question) for c in chunks):
            raise SystemExit(f"No chunk contains the evidence for: {question.text}")

    results = await evaluate(embeddings, chunks, questions)
    print(
        f"model={settings.embedding_model} chunks={len(chunks)} top_k={args.top_k} "
        f"threshold={settings.effective_min_score}\n"
    )
    report(results, args.top_k, settings.effective_min_score)
    if args.verbose:
        print()
        for r in sorted(results, key=lambda r: r.correct_score or r.top_score):
            print(
                f"  rank={r.rank or '-'} correct={r.correct_score:.3f} top={r.top_score:.3f} "
                f"[{r.question.lang}] {r.question.text}"
            )
    answerable = [r for r in results if r.question.file is not None]
    achieved = hit_rate(answerable, args.top_k, settings.effective_min_score)
    return 0 if achieved >= args.min_hit_rate else 1


if __name__ == "__main__":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy code page
    sys.exit(asyncio.run(main()))
