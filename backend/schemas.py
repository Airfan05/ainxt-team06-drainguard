from typing import Literal
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    AwareDatetime,
    field_validator,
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
        "physical",
        "bench"
    ]

    simulation_profile: Literal["flow-demo-v1"] | None = None
    support_for: Literal["PUMP-01"] | None = None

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

        if self.simulation_profile is not None and self.source != "synthetic":
            raise ValueError("The flow demo profile requires synthetic telemetry.")

        if self.support_for is not None and not (
            self.simulation_profile == "flow-demo-v1"
            and self.source == "synthetic"
            and self.asset_id == "PUMP-03"
            and self.pump_status == "running"
        ):
            raise ValueError("Support requires marked synthetic PUMP-03 running for PUMP-01.")

        if self.source == "bench":

            if self.pump_status not in ("running", "off"):
                raise ValueError("Bench telemetry is running or off only.")

            if (
                self.pump_status == "running"
                and self.sensor_status == "ok"
                and self.discharge_lpm is None
            ):
                raise ValueError("Running bench equipment requires discharge flow.")

            return self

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


class AlertSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_email: str = Field(
        default="",
        max_length=200
    )

    email_enabled: bool = True

    @field_validator("alert_email")
    @classmethod
    def valid_address(cls, value):

        value = value.strip()

        if not value:
            return ""

        if " " in value or value.count("@") != 1:
            raise ValueError("Invalid email address")

        if any(ord(character) < 32 for character in value):
            raise ValueError("Invalid email address")

        local, domain = value.split("@")

        if (
            not local
            or "." not in domain
            or domain.startswith(".")
            or domain.endswith(".")
        ):
            raise ValueError("Invalid email address")

        return value


class ChatTurn(BaseModel):

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=400)


class ChatRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    message: str = Field(max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=10)


class LinkSample(BaseModel):

    model_config = ConfigDict(extra="forbid")

    ts: AwareDatetime
    attempt_ms: float | None = Field(default=None, ge=0, le=120000)
    ok: bool
    bytes: int = Field(default=0, ge=0, le=100000000)
    path_label: str | None = Field(default=None, max_length=60)


class RunStart(BaseModel):

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=60)
    asset_id: Literal["PUMP-01", "PUMP-02", "PUMP-03"] = "PUMP-01"
    profile: Literal["legacy", "flow-demo"] = "legacy"
    seed: int | None = None
    onset_s: float | None = Field(default=None, ge=0, le=86400)
    started_at: AwareDatetime
