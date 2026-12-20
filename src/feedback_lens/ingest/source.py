from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="local", min_length=1, max_length=80)
    precision: Literal["minute", "date", "unknown"] = "unknown"
    zone: Literal["Asia/Shanghai", "UTC", "unknown"] = "unknown"
    complete: bool = False
    sampled: bool = False
    cleaned: bool = False
    start: datetime | None = None
    end: datetime | None = None
    file_key: str = ""  # 无稳定外部 ID 时锁定同一份文件

    @model_validator(mode="after")
    def validate_range(self):
        if self.complete and (
            not self.start
            or not self.end
            or self.start.tzinfo
            or self.end.tzinfo
            or self.start >= self.end
            or self.zone == "unknown"
            or self.precision != "minute"
            or self.sampled
            or self.cleaned
        ):
            raise ValueError("完整覆盖须提供可信精度和上海时间区间，抽稀或清洗后不可声明完整")
        return self
