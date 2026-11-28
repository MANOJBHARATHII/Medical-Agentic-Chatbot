from functools import lru_cache

import pinecone
from groq import Groq

from app.config import settings


@lru_cache()
def client():
    return (
        pinecone.Pinecone(api_key=settings.PINECONE_API_KEY),
        Groq(api_key=settings.GROQ_API_KEY),
    )


@lru_cache()
def embedding_model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(settings.LOCAL_EMBED_MODEL)


def ensure_index():
    pinecone_client, _ = client()
    if not pinecone_client.has_index(settings.PINECONE_INDEX):
        dimension = embedding_model().get_sentence_embedding_dimension()
        if dimension is None:
            raise RuntimeError("The configured embedding model did not report its dimension.")
        pinecone_client.create_index(
            name=settings.PINECONE_INDEX,
            dimension=dimension,
            metric="cosine",
            spec=pinecone.ServerlessSpec(cloud="aws", region="us-east-1"),
        )
    return pinecone_client.Index(settings.PINECONE_INDEX)


def embed(texts):
    return embedding_model().encode(texts).tolist()


def search_kb(query, top_k=5):
    index = ensure_index()
    vector = embed([query])[0]

    result = index.query(
        vector=vector,
        top_k=top_k,
        include_metadata=True,
    )

    return [
        {
            "page": match.metadata.get("page"),
            "text": match.metadata.get("text", ""),
            "source": "Gale Encyclopedia (2002)",
        }
        for match in result.matches
        if match.score >= 0.30
    ]
