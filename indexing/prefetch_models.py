"""Download every Hugging Face model indexing needs into the local cache.

The Docker image runs this at build time, so a container never has to reach
Hugging Face. Indexing embeds through Cloudflare Workers AI (ADR 0003), so
only the embedding model's tokenizer, which sizes chunks, and Docling's PDF
models are fetched, never the embedding model's weights.

Run with: python -m indexing.prefetch_models <embedding model name>
"""

from __future__ import annotations

import argparse
import logging

from indexing.chunker import DoclingChunker


def prefetch(embedding_model: str) -> None:
    """Load the embedding model's tokenizer and Docling's PDF models.

    Args:
        embedding_model: Hugging Face name of the embedding model whose
            tokenizer sizes chunks (e.g. "BAAI/bge-m3").
    """
    DoclingChunker(tokenizer_model=embedding_model).load_pdf_models()


def main() -> None:
    """Parse the model name from the command line and prefetch."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    parser = argparse.ArgumentParser(description="Download the models indexing needs.")
    parser.add_argument("embedding_model", help='Hugging Face model name, e.g. "BAAI/bge-m3"')
    prefetch(parser.parse_args().embedding_model)


if __name__ == "__main__":
    main()
