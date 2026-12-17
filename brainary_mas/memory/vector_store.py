"""vector_store.py — 基于 Ollama embedding 的语义检索（可选能力）

为什么需要
----------
情景记忆原先只用字符 n-gram 匹配，无法处理同义表达：事实是"我每次来都点一份
炖肉"，提问是"我平时喜欢吃什么"，两者没有共同字符片段，召回必然失败。

设计
----------
* embedding 由本地 Ollama 提供（``POST /api/embed``），模型名取自 config.yaml 的
  ``model.embedding_name``（默认 ``bge-m3``，中文友好）。注意对话模型（如
  qwen2.5:7b）不支持 embedding，必须单独拉取向量模型。
* 向量用标准库存储与计算（JSON + 余弦相似度），不引入 numpy / faiss。
* **模型不可用时全部返回 None**，调用方回退到 n-gram 检索，保证离线、CI 环境
  与现有测试行为完全不变。

用法：
    client = EmbeddingClient()
    if client.available():
        vec = client.embed("我平时喜欢吃什么")
"""
from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from typing import Dict, List, Optional

from brainary_mas.config.settings import get_model_settings


class EmbeddingClient:
    """Ollama embedding 的最小客户端，带可用性探测与结果缓存。"""

    def __init__(self, model: str = "", base_url: str = "", timeout: Optional[int] = None):
        cfg = get_model_settings()
        self.model = model or cfg.get("embedding_name", "bge-m3")
        self.base_url = (base_url or cfg.get("base_url", "http://localhost:11434")).rstrip("/")
        self.timeout = timeout if timeout is not None else int(cfg.get("embedding_timeout", 30))
        self._available: Optional[bool] = None
        self._cache: Dict[str, List[float]] = {}

    # ── 可用性探测 ────────────────────────────────────────────────────────
    def _list_models(self) -> List[str]:
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return [item.get("name", "") for item in data.get("models", [])]
        except Exception:
            return []

    def available(self) -> bool:
        """模型已安装且确实能产出向量时才返回 True（结果缓存）。"""
        if self._available is not None:
            return self._available

        names = self._list_models()
        if not names:
            self._available = False
            return False

        base = self.model.split(":")[0]
        if not any(name == self.model or name.startswith(base) for name in names):
            self._available = False
            return False

        # 有些对话模型能通过 tags 检查但调用 embed 会直接崩溃，必须实测一次
        self._available = self._request_embed("可用性探测") is not None
        return self._available

    # ── 向量计算 ──────────────────────────────────────────────────────────
    def _request_embed(self, text: str) -> Optional[List[float]]:
        payload = json.dumps({"model": self.model, "input": text}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/embed",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None

        # /api/embed 返回 {"embeddings": [[...]]}；旧版 /api/embeddings 返回 {"embedding": [...]}
        vectors = data.get("embeddings")
        if isinstance(vectors, list) and vectors and isinstance(vectors[0], list):
            return [float(x) for x in vectors[0]]
        single = data.get("embedding")
        if isinstance(single, list) and single:
            return [float(x) for x in single]
        return None

    def embed(self, text: str) -> Optional[List[float]]:
        """返回文本向量；模型不可用或调用失败时返回 None。"""
        if not text:
            return None
        cached = self._cache.get(text)
        if cached is not None:
            return cached
        vector = self._request_embed(text)
        if vector is not None:
            self._cache[text] = vector
        return vector


def cosine(left: List[float], right: List[float]) -> float:
    """余弦相似度。维度不一致或出现零向量时返回 0.0。"""
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0.0 or right_norm <= 0.0:
        return 0.0
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))
