"""将可信来源的联合分类检查点转换为本地推理目录，运行时不读取训练用 pickle。"""

import argparse
from pathlib import Path

import torch
from safetensors.torch import save_file
from tokenizers import Tokenizer
from transformers import LongformerConfig


def prepare(checkpoint: Path, encoder: Path, destination: Path) -> None:
    """从本地检查点提取编码器与两个分类头。拒绝覆盖现有目录或执行自定义加载器。"""
    config = LongformerConfig.from_json_file(str(encoder / "config.json"))
    tokenizer = Tokenizer.from_file(str(encoder / "tokenizer.json"))
    with torch.serialization.safe_globals([argparse.Namespace]):
        payload = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
    state = payload["state_dict"]
    weights = {
        name: tensor.contiguous()
        for name, tensor in state.items()
        if name.startswith(("encoder.", "label_classifier.", "rationale_classifier."))
        and not name.endswith("position_ids")
    }
    config.vocab_size = weights["encoder.embeddings.word_embeddings.weight"].shape[0]
    for head, classes in (("label", 3), ("rationale", 1)):
        if weights[f"{head}_classifier._linear_layers.1.weight"].shape[0] != classes:
            raise ValueError("检查点的分类头与推理协议不匹配")
    destination.mkdir(parents=True, exist_ok=False)
    config.to_json_file(destination / "config.json", use_diff=False)
    tokenizer.save(str(destination / "tokenizer.json"))
    save_file(weights, destination / "model.safetensors")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("checkpoint", "encoder", "destination"):
        parser.add_argument(argument, type=Path)
    prepare(**vars(parser.parse_args()))
