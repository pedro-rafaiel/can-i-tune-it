from typing import Optional
from pydantic import BaseModel, Field


class DetectGpuRequest(BaseModel):
    renderer: str


class ScannerResolveRequest(BaseModel):
    gpu_candidates: list[str] = Field(default_factory=list)
    cpu_name: str = ""
    motherboard_name: str = ""
    ram_type: str = Field(default="DDR4", pattern="^(DDR3|DDR4|DDR5)$")
    ram_sticks: int = Field(default=2, ge=1, le=4)
    ram_stick_gb: int = Field(default=8, ge=1, le=128)
    is_dual_channel: bool = True
    has_ssd: bool = True
    is_laptop: bool = False


class RigConfig(BaseModel):
    gpu_id: int
    cpu_id: Optional[int] = None
    motherboard_id: Optional[int] = None
    ram_type: str = Field(default="DDR4", pattern="^(DDR3|DDR4|DDR5)$")
    ram_sticks: int = Field(default=2, ge=1, le=4)
    ram_stick_gb: int = Field(default=8, ge=1, le=128)
    is_dual_channel: bool = True
    has_ssd: bool = True
    is_laptop: bool = False
    lang: str = "pt"
    fps_target: str = "balanced"
    
    @property
    def total_ram_gb(self) -> int:
        return self.ram_sticks * self.ram_stick_gb


class EvaluateRequest(RigConfig):
    game_slug: str

class AnalyzeLogRequest(RigConfig):
    filename: str
    content: str
    game_slug: str | None = None
