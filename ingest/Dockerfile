# ingest: the official docling-serve image (MIT), plus the tokenizer of the hybrid
# chunker baked in at build time (ADR 0006). Nothing else changes.
# CPU variant; CUDA variants exist (docling-serve-cu128 / -cu130).
# Pinned version: upgrade deliberately, then rebuild (docker compose build ingest).
FROM quay.io/docling-project/docling-serve-cpu:v1.42.0

# Same tokenizer name as core sends (chunking_tokenizer default of docling-serve).
ARG TOKENIZER=sentence-transformers/all-MiniLM-L6-v2
RUN python3 -c "from transformers import AutoTokenizer; AutoTokenizer.from_pretrained('${TOKENIZER}')"

# Never download from Hugging Face at runtime: a missing model fails loudly instead.
ENV HF_HUB_OFFLINE=1
