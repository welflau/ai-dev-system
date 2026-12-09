"""根据历史模型单价估算对话费用。"""
# ── Anthropic 定价表（$/1M tokens，2025-05 版）──────────────────────────────
# 格式：model_prefix → (input_per_1m, output_per_1m)
_MODEL_PRICING: dict = {
    "claude-opus-4":         (15.0,  75.0),
    "claude-opus":           (15.0,  75.0),
    "claude-sonnet-4":       (3.0,   15.0),
    "claude-sonnet-3-7":     (3.0,   15.0),
    "claude-sonnet-3-5":     (3.0,   15.0),
    "claude-sonnet":         (3.0,   15.0),
    "claude-haiku-4":        (0.8,   4.0),
    "claude-haiku-3-5":      (0.8,   4.0),
    "claude-haiku":          (0.25,  1.25),
}

def _calc_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """根据模型和 token 数计算 USD 费用（粗估，仅供参考）"""
    if not model or not input_tokens:
        return 0.0
    model_lower = model.lower()
    price_in, price_out = 3.0, 15.0  # 默认 sonnet 价格
    for prefix, prices in _MODEL_PRICING.items():
        if prefix in model_lower:
            price_in, price_out = prices
            break
    cost = (input_tokens * price_in + (output_tokens or 0) * price_out) / 1_000_000
    return round(cost, 6)
