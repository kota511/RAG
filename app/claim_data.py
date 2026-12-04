"""One-time step after accounts were added: data saved before accounts goes to one user.

That data has no user_id, so nobody sees it until it is claimed. On the server,
after the owner has signed in once:

    docker compose exec app python -m app.claim_data owner@example.com
"""
import os
import sys

from qdrant_client import QdrantClient, models

from app import learning
from app.vector_store import COLLECTION_NAME, KEYWORD_COLLECTION, create_qdrant_client


def claim(db_path: str, client: QdrantClient, user_id: str) -> dict[str, int]:
    """Gives every row and chunk without an owner to `user_id`. Returns counts per store."""
    counts = learning.claim_unowned(db_path, user_id)
    no_owner = models.Filter(
        must=[models.IsEmptyCondition(is_empty=models.PayloadField(key="user_id"))]
    )
    for collection in (COLLECTION_NAME, KEYWORD_COLLECTION):
        counts[collection] = client.count(collection, count_filter=no_owner, exact=True).count
        client.set_payload(
            collection_name=collection, payload={"user_id": user_id}, points=no_owner, wait=True
        )
    return counts


def main(email: str) -> None:
    db_path = os.getenv("STUDY_DB_PATH", "data/study.db")
    user = learning.find_user_by_email(db_path, email)
    if user is None:
        sys.exit(f"No account for {email}. Sign in on the site once, then run this again.")
    print(claim(db_path, create_qdrant_client(), user["id"]))


if __name__ == "__main__":
    main(sys.argv[1])
