"""Download every Hugging Face model indexing needs into the local cache.

The Docker image runs this at build time, so a container never has to reach
Hugging Face. It loads the models the same way indexing does, which fetches
exactly the files indexing will read.

Run with: python -m indexing.prefetch_models <embedding model name>
"""

from __future__ import annotations

import argparse
import logging

from sentence_transformers import SentenceTransformer

from indexing.chunker import DoclingChunker


def prefetch(embedding_model: str) -> None:
    """Load the embedding model, its tokenizer and Docling's PDF models.

    Args:
        embedding_model: Hugging Face name of the embedding model
            (e.g. "BAAI/bge-m3").
    """
    SentenceTransformer(embedding_model)
    DoclingChunker(tokenizer_model=embedding_model).load_pdf_models()


def main() -> None:
    """Parse the model name from the command line and prefetch."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    parser = argparse.ArgumentParser(description="Download the models indexing needs.")
    parser.add_argument("embedding_model", help='Hugging Face model name, e.g. "BAAI/bge-m3"')
    prefetch(parser.parse_args().embedding_model)


if __name__ == "__main__":
    main()
