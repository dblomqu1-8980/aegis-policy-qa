"""Combine semantic and exact matches in the small public policy corpus."""
import os
import re
from dotenv import load_dotenv
from openai import OpenAI
import chromadb
from corpus import ROOT
from ingest import COLLECTION, ensure_index


def select_passages(question, candidates, threshold, limit):
    """Keep exact policy topics even when embedding distances miss the cutoff."""
    tokens = set(re.findall(r'[a-z0-9]{4,}', question.lower())) - {
        'that', 'what', 'with', 'without', 'this', 'when', 'should', 'into', 'from',
        'have', 'would', 'does', 'before', 'after', 'about', 'your', 'could',
    }
    ranked = []
    for passage in candidates:
        heading = re.sub(r'^\d+\.\s*', '', passage['section']).lower()
        exact_topic = len(heading.split()) >= 2 and heading in question.lower()
        body = passage['text']
        matches = tokens.intersection(re.findall(r'[a-z0-9]+', body.lower()))
        # Preserve a specific product's account rules alongside general data rules.
        product = any(word.lower() in tokens for word in re.findall(r'\b[A-Z][a-z]+[A-Z]\w*', body))
        lexical = exact_topic or product or len(matches) >= 2
        # A question naming NIST should not lose a short relevant NIST section
        # merely because longer firm passages have more lexical matches.
        # This is ranking only: the existing eligibility threshold still applies.
        named_nist = 'nist' in tokens and passage['title'].startswith('NIST AI RMF')
        if lexical or passage['distance'] <= threshold:
            ranked.append(((not exact_topic, not named_nist, not lexical, -len(matches), passage['distance']), passage))
    return [p for _, p in sorted(ranked, key=lambda pair: pair[0])[:limit]]


def retrieve(question, limit=5):
    load_dotenv(ROOT / '.env')
    if not os.getenv('OPENAI_API_KEY'):
        raise RuntimeError('Set OPENAI_API_KEY in .env before asking a question.')
    ensure_index()
    col = chromadb.PersistentClient(path=str(ROOT / '.chroma')).get_collection(COLLECTION)
    model = os.getenv('OPENAI_EMBEDDING_MODEL', 'text-embedding-3-small')
    if col.metadata.get('embedding_model') != model:
        raise RuntimeError('Embedding model changed. Rebuild the index with python src/ingest.py.')
    vector = OpenAI(timeout=30, max_retries=0).embeddings.create(model=model, input=[question]).data[0].embedding
    # Only ten public sections. Rank all locally before applying the result limit.
    result = col.query(query_embeddings=[vector], n_results=col.count(),
                       include=['documents', 'metadatas', 'distances'])
    threshold = float(os.getenv('MAX_DISTANCE', '0.65'))
    candidates = [dict(meta, text=doc, distance=distance)
                  for doc, meta, distance in zip(result['documents'][0], result['metadatas'][0],
                                                result['distances'][0])]
    return select_passages(question, candidates, threshold, limit)
