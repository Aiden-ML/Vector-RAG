"""只从本机安全张量加载事实核验器（支持通用三分类 NLI 模型与 Longformer 联合分类器）。
服务启动时不分配显存，不访问远程模型仓库。"""

import asyncio
import json
import math
from pathlib import Path
from threading import Lock

from ..core.errors import VectorError

_NLI_LABELS = ("contradiction", "neutral", "entailment")
_NLI_MIN_CONFIDENCE = 0.50
_NLI_MAX_LENGTH = 512
_NLI_BATCH_SIZE = 16


def _nli_label_indices(config_data: dict) -> tuple[int, int, int] | None:
    """若模型配置声明了三分类 NLI 标签，返回 (contradiction, neutral, entailment) 索引。"""
    id2label = config_data.get("id2label")
    if not isinstance(id2label, dict):
        return None
    normalized = {str(label).strip().lower(): int(idx) for idx, label in id2label.items()}
    if not all(name in normalized for name in _NLI_LABELS):
        return None
    return (
        normalized["contradiction"],
        normalized["neutral"],
        normalized["entailment"],
    )


class FactModel:
    """按需加载本地事实核验器。一次请求最多处理精排前十篇，每篇保留独立上下文。"""

    def __init__(self, folder: Path, device: str):
        self.folder = folder
        self.device = device
        self._lock = Lock()
        self._slot = asyncio.Semaphore(1)
        self._encoder = None
        self._backend: str | None = None
        self._nli_indices: tuple[int, int, int] | None = None

    def _load(self):
        config_path = self.folder / "config.json"
        config_data = json.loads(config_path.read_text(encoding="utf-8"))
        nli_indices = _nli_label_indices(config_data)
        if nli_indices is not None:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(self.folder, local_files_only=True)
            model = AutoModelForSequenceClassification.from_pretrained(
                self.folder, local_files_only=True, use_safetensors=True
            )
            self._encoder = model.eval().to(self.device)
            self._backend = "nli"
            self._nli_indices = nli_indices
            return

        import torch
        from safetensors.torch import load_file
        from tokenizers import Tokenizer
        from transformers import LongformerConfig, LongformerModel

        config = LongformerConfig.from_json_file(str(config_path))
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
        self._backend = "multivers"

    def _nli_probs(self, pairs: list[tuple[str, str]]) -> list[list[float]]:

        assert self._nli_indices is not None
        idx_con, idx_neu, idx_ent = self._nli_indices
        results: list[list[float]] = []
        for start in range(0, len(pairs), _NLI_BATCH_SIZE):
            batch = pairs[start : start + _NLI_BATCH_SIZE]
            encoded = self._tokenizer(
                [premise for premise, _ in batch],
                [hypothesis for _, hypothesis in batch],
                padding=True,
                truncation=True,
                max_length=_NLI_MAX_LENGTH,
                return_tensors="pt",
            )
            encoded = {key: value.to(self.device) for key, value in encoded.items()}
            logits = self._encoder(**encoded).logits
            for row in logits.softmax(-1).tolist():
                results.append([row[idx_con], row[idx_neu], row[idx_ent]])
        return results

    def _predict_nli(self, claim: str, title: str, sentences: list[str]) -> tuple[list[float], list[float]]:
        if not sentences:
            return [0.0, 1.0, 0.0], []
        joined = " ".join(sentences)
        passage = f"{title}. {joined}".strip() if title else joined
        probs = self._nli_probs([(passage, claim)])[0]
        p_con, p_neu, p_ent = probs
        if not all(math.isfinite(score) for score in probs):
            raise ValueError("Invalid NLI model output")
        # 篇章级非中性概率低于置信度底线时，统一收敛为证据不足，避免低置信度误放行。
        if max(p_con, p_ent) < _NLI_MIN_CONFIDENCE or p_neu >= max(p_con, p_ent):
            if max(p_con, p_ent) < _NLI_MIN_CONFIDENCE and p_neu < max(p_con, p_ent):
                scaled_con, scaled_ent = p_con * 0.5, p_ent * 0.5
                probs = [scaled_con, 1.0 - scaled_con - scaled_ent, scaled_ent]
            return probs, [0.0] * len(sentences)

        winning_idx = 0 if p_con >= p_ent else 2
        sentence_pairs = [(f"{title}: {line}" if title else line, claim) for line in sentences]
        sent_probs = self._nli_probs(sentence_pairs)
        scores = [row[winning_idx] for row in sent_probs]
        if len(scores) != len(sentences) or not all(math.isfinite(score) for score in scores):
            raise ValueError("Invalid NLI sentence scores")
        # 多句联合推理场景下，若篇章已达到高置信度但单句分数略低于 0.5，保留最关键一句供下游复核。
        if scores and max(scores) < 0.5:
            best_idx = max(range(len(scores)), key=lambda idx: scores[idx])
            scores[best_idx] = max(scores[best_idx], probs[winning_idx])
        return probs, scores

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
            if self._backend == "nli":
                return [self._predict_nli(claim, title, lines) for title, lines in documents]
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
