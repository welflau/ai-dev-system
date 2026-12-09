"""界面和业务调用方可以读取的模型配置，不持有客户端或访问凭据。"""
from dataclasses import dataclass, fields


@dataclass(frozen=True, slots=True)
class ModelConfig:
    api_format: str | None = None
    model: str | None = None
    base_url: str | None = None
    timeout: int | None = None
    max_retries: int | None = None
    cli_model: str | None = None
    cli_type: str | None = None
    cli_cmd: str | None = None
    cli_timeout: int | None = None

    @property
    def display_model(self) -> str | None:
        if self.api_format != "cli":
            return self.model
        return self.cli_model or ("agy 默认模型" if self.cli_type == "agy" else self.model)


def model_config(client) -> ModelConfig:
    """一次读取白名单字段；兼容只实现部分协议的客户端。"""
    return ModelConfig(**{f.name: getattr(client, f.name, None) for f in fields(ModelConfig)})
