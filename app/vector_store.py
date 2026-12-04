import os
import uuid

from qdrant_client import QdrantClient, models

COLLECTION_NAME = "document_chunks"
# Keyword (BM25) vectors live in their own collection, with the same point IDs.
KEYWORD_COLLECTION = "document_keywords"
EMBEDDING_SIZE = 1536
DEFAULT_QDRANT_URL = "http://localhost:6333"


def create_qdrant_client() -> QdrantClient:
    # An empty key means no key (local Qdrant without auth).
    return QdrantClient(
        url=os.getenv("QDRANT_URL", DEFAULT_QDRANT_URL),
        api_key=os.getenv("QDRANT_API_KEY") or None,
    )


def ensure_collection(client: QdrantClient) -> None:
    if not client.collection_exists(COLLECTION_NAME):
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=models.VectorParams(
                size=EMBEDDING_SIZE,
                distance=models.Distance.COSINE,
            ),
        )
    if not client.collection_exists(KEYWORD_COLLECTION):
        client.create_collection(
            collection_name=KEYWORD_COLLECTION,
            vectors_config={},
            # IDF: Qdrant weighs each word by how rare it is across all chunks.
            sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
    # Every search filters by user; the index keeps that fast with many users.
    for collection in (COLLECTION_NAME, KEYWORD_COLLECTION):
        client.create_payload_index(
            collection_name=collection, field_name="user_id",
            field_schema=models.PayloadSchemaType.KEYWORD,
        )


def generate_point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))
