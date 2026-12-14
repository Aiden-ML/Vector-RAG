"""在本进程用 BGE-M3 生成稠密向量，词项统一交给 BM25。"""

import asyncio
import hashlib
from pathlib import Path
from threading import Lock

from .embeddings import EmbeddingClient
from .errors import VectorError

M3_COLLECTION = "vector_chunks_m3_bm25"
PREVIOUS_M3_COLLECTION = "vector_chunks_m3"
MAX_TOKENS = 8192


class M3EmbeddingClient:
    """按需加载本地稠密 ONNX 模型，复用 API 或 Worker 内的会话。"""

    def __init__(self, model_path: Path, batch_size: int):
        self._path = model_path.resolve()
        self._batch_size = min(batch_size, 8)
        self._lock = Lock()
        self._runtime = None
        self.profile = hashlib.sha256(f"bge-m3/onnx/bm25/v2\0{self._path}".encode()).hexdigest()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """编码实体或纯稠密调用所需的向量。"""
        try:
            return await asyncio.to_thread(self._run, texts)
        except Exception as exc:
            raise VectorError("embedding_unavailable", "BGE-M3 encoding failed", 503) from exc

    async def embed_query(self, query: str) -> list[float]:
        return (await self.embed([query]))[0]

    def _run(self, texts):
        if not texts:
            return []
        import numpy as np

        with self._lock:
            if self._runtime is None:
                self._runtime = self._load()
            tokenizer, session, input_names, output_names = self._runtime
            results = []
            for start in range(0, len(texts), self._batch_size):
                tokens = tokenizer.encode_batch(texts[start : start + self._batch_size])
                ids = [item.ids for item in tokens]
                feeds = {
                    "input_ids": np.asarray(ids, dtype=np.int64),
                    "attention_mask": np.asarray(
                        [item.attention_mask for item in tokens], dtype=np.int64
                    ),
                    "token_type_ids": np.asarray(
                        [item.type_ids for item in tokens], dtype=np.int64
                    ),
                }
                (dense,) = session.run(
                    output_names,
                    {name: feeds[name] for name in input_names},
                )
                results.extend(EmbeddingClient._validated(item) for item in dense.tolist())
            return results

    def _load(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(str(self._path / "tokenizer.json"))
        pad_id = tokenizer.token_to_id("<pad>")
        if pad_id is None:
            raise ValueError("Missing BGE-M3 special tokens")
        tokenizer.enable_padding(pad_id=pad_id, pad_token="<pad>")
        tokenizer.enable_truncation(max_length=MAX_TOKENS)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        session = ort.InferenceSession(
            str(self._path / "model.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )
        inputs = [item.name for item in session.get_inputs()]
        outputs = [item.name for item in session.get_outputs()]
        requested = ["dense_vecs"]
        if any(name not in outputs for name in requested) or "input_ids" not in inputs:
            raise ValueError("Model lacks BGE-M3 dense output")
        return tokenizer, session, inputs, requested

    async def close(self) -> None:
        """释放本进程的模型会话。"""
        self._runtime = None
