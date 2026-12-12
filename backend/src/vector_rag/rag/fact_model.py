"""只从本机安全张量加载联合分类器。服务启动时不分配显存，不访问模型仓库。"""

import asyncio
import math
from pathlib import Path
from threading import Lock

from ..core.errors import VectorError


class FactModel:
    """按需加载共享编码器。一次请求最多处理精排前十篇，每篇保留独立上下文。"""

    def __init__(self, folder: Path, device: str):
        self.folder = folder
        self.device = device
        self._lock = Lock()
        self._slot = asyncio.Semaphore(1)
        self._encoder = None

    def _load(self):
        import torch
        from safetensors.torch import load_file
        from tokenizers import Tokenizer
        from transformers import LongformerConfig, LongformerModel

        config = LongformerConfig.from_json_file(str(self.folder / "config.json"))
        weights = load_file(str(self.folder / "model.safetensors"))
        config.vocab_size = weights["encoder.embeddings.word_embeddings.weight"].shape[0]
        with torch.device("meta"):
            encoder = LongformerModel(config)
        state = {
            key.removeprefix("encoder."): value
            for key, value in weights.items()
            if key.startswith("encoder.") and not key.endswith("position_ids")
        }
        encoder.load_state_dict(state, strict=True, assign=True)
        encoder.embeddings.position_ids = torch.arange(config.max_position_embeddings).unsqueeze(0)
        self._tokenizer = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
        self._heads = {
            key: value.to(self.device) for key, value in weights.items() if "_classifier." in key
        }
        self._encoder = encoder.eval().to(self.device)

    def _head(self, hidden, kind):
        from torch.nn import functional

        for index in range(2):
            name = f"{kind}_classifier._linear_layers.{index}"
            hidden = functional.linear(
                hidden, self._heads[name + ".weight"], self._heads[name + ".bias"]
            )
            if not index:
                hidden = functional.gelu(hidden)
        return hidden

    def _predict(self, claim, title, sentences):
        import torch

        # 单独编码各字段再插入分隔符，文档中的保留标记不能伪造句子边界。
        ids = [0]
        ends = []
        for part in (claim, title, *sentences):
            tokens = self._tokenizer.encode(part, add_special_tokens=False).ids
            if any(token in (0, 1, 2) for token in tokens):
                raise VectorError("fact_invalid_input", "证据含模型保留标记", 422)
            ids.extend(tokens)
            ends.append(len(ids))
            ids.append(2)
        if len(ids) > 4096:
            raise VectorError("fact_context_limit", "单篇证据超过事实模型上下文，无法完整核验", 422)
        inputs = torch.tensor([ids], device=self.device)
        mask = torch.zeros_like(inputs)
        mask[:, : ends[0]] = 1
        mask[:, ends] = 1
        output = self._encoder(
            inputs, attention_mask=torch.ones_like(inputs), global_attention_mask=mask
        )
        pooled = output.pooler_output
        probabilities = self._head(pooled, "label").softmax(-1)[0].tolist()
        vectors = output.last_hidden_state[0, ends[2:]]
        features = torch.cat([pooled.expand_as(vectors), vectors], dim=1)
        scores = self._head(features, "rationale").sigmoid().flatten().tolist()
        if (
            len(probabilities) != 3
            or len(scores) != len(sentences)
            or not all(math.isfinite(score) for score in probabilities + scores)
        ):
            raise ValueError("Invalid fact model output")
        return probabilities, scores

    def _run(self, claim, documents):
        import torch

        # 在线程内加锁，异步请求取消时也不会并发装载第二份模型。
        with self._lock, torch.inference_mode():
            if self._encoder is None:
                self._load()
            return [self._predict(claim, title, lines) for title, lines in documents]

    async def predict(
        self, claim: str, documents: list[tuple[str, list[str]]]
    ) -> list[tuple[list[float], list[float]]]:
        """按输入顺序返回反驳、证据不足、支持的概率及逐句分数。故障不得当作证据不足。"""
        try:
            async with self._slot:
                return await asyncio.to_thread(self._run, claim, documents)
        except VectorError:
            raise
        except Exception as exc:
            raise VectorError("fact_model_unavailable", "本地事实模型加载或推理失败", 503) from exc
