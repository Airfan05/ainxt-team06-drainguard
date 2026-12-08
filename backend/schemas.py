from typing import Literal
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    AwareDatetime,
    model_validator
)


class Telemetry(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False
    )

    schema_version: Literal["1.0"] = "1.0"

    message_id: str = Field(
        min_length=1,
        max_length=100
    )

    asset_id: Literal[
        "PUMP-01",
        "PUMP-02",
        "PUMP-03"
    ]

    timestamp: AwareDatetime

    source: Literal[
        "synthetic",
        "physical"
    ]

    pump_status: Literal[
        "running",
        "standby",
        "off"
    ]

    sensor_status: Literal[
        "ok",
        "fault",
        "missing"
    ]

    water_level_m: float | None = Field(
        default=None, ge=0, le=5
    )

    speed_pct: float | None = Field(
        default=None, ge=0, le=100
    )

    static_head_m: float | None = Field(
        default=None, ge=0, le=30
    )

    discharge_lpm: float | None = Field(
        default=None, ge=0, le=1000
    )

    inflow_lpm: float | None = Field(
        default=None, ge=0, le=1000
    )

    power_kw: float | None = Field(
        default=None, ge=0, le=50
    )

    current_a: float | None = Field(
        default=None, ge=0, le=100
    )

    @model_validator(mode="after")
    def validate_running(self):

        if (
            self.pump_status == "running"
            and self.sensor_status == "ok"
        ):

            required = (
                self.water_level_m,
                self.speed_pct,
                self.static_head_m,
                self.discharge_lpm
            )

            if any(v is None for v in required):
                raise ValueError(
                    "Running equipment requires "
                    "water level, speed, static head "
                    "and discharge flow."
                )

        return self
