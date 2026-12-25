"""Search vectors, computed here with the small BGE model in model/ (no API). A change of model needs all of node.embedding again."""
from functools import lru_cache
from pathlib import Path
from typing import List

import numpy as np
import onnxruntime
from tokenizers import Tokenizer

MODEL = Path(__file__).resolve().parents[2] / "model"
QUERY = "Represent this sentence for searching relevant passages: "  # the model expects it on searches, not on stored texts


@lru_cache
def _load():
    tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
    tokenizer.enable_truncation(512)
    tokenizer.enable_padding()
    return tokenizer, onnxruntime.InferenceSession(str(MODEL / "model.onnx"), providers=["CPUExecutionProvider"])


def embed(texts: List[str]) -> List[List[float]]:
    tokenizer, session = _load()
    rows = tokenizer.encode_batch(texts)
    first_token = session.run(None, {
        "input_ids": np.array([r.ids for r in rows], dtype=np.int64),
        "attention_mask": np.array([r.attention_mask for r in rows], dtype=np.int64),
        "token_type_ids": np.array([r.type_ids for r in rows], dtype=np.int64),
    })[0][:, 0]
    return (first_token / np.linalg.norm(first_token, axis=1, keepdims=True)).tolist()


def embed_query(text: str) -> List[float]:
    return embed([QUERY + text])[0]
