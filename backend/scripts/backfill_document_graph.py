r"""为已上传的文档回填 / 重抽知识图谱。

用法（在 backend 目录下）：
    .\.venv\Scripts\python.exe scripts\backfill_document_graph.py --missing
    .\.venv\Scripts\python.exe scripts\backfill_document_graph.py --document-id <doc_id>

默认只处理还没有任何图谱节点的上传文档（跳过 doc_seed 预置文档），可重复执行。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.config import settings
from app.db import SessionFactory, engine, init_db
from app.doc_graph import extract_document_graph
from app.models import Document, DocumentConcept


async def _run(document_ids: list[str]) -> None:
    await init_db()
    try:
        if not settings.llm_ready:
            print("LLM 未配置（LLM_API_KEY 为空），无法抽取图谱")
            return
        async with SessionFactory() as session:
            if document_ids:
                docs = (
                    await session.execute(
                        select(Document)
                        .where(Document.id.in_(document_ids))
                        .order_by(Document.created_at)
                    )
                ).scalars().all()
            else:
                existing = select(DocumentConcept.document_id).where(
                    DocumentConcept.document_id == Document.id
                )
                query = (
                    select(Document)
                    .where(~Document.id.like("doc_seed%"), ~existing.exists())
                    .order_by(Document.created_at)
                )
                docs = (await session.execute(query)).scalars().all()
            if not docs:
                print("没有需要回填的文档")
                return
            for document in docs:
                print(f"[抽取] {document.id} 《{document.title}》 chunks={document.chunk_count}")
                result = await extract_document_graph(session, document)
                print(f"       => {result}")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="回填已上传文档的知识图谱")
    parser.add_argument("--document-id", action="append", default=[], help="指定文档 id，可重复")
    parser.add_argument(
        "--missing", action="store_true", help="处理所有还没有图谱节点的上传文档（默认）"
    )
    args = parser.parse_args()
    asyncio.run(_run(args.document_id))


if __name__ == "__main__":
    main()