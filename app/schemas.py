from datetime import datetime

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, model_validator


class LinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: AnyHttpUrl = Field(examples=["https://example.com/some/very/long/path?with=query"])
    custom_alias: str | None = Field(default=None, examples=["my-launch"])
    expires_in_seconds: int | None = Field(default=None, ge=60, le=60 * 60 * 24 * 365 * 5)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def _one_expiry(self):
        if self.expires_in_seconds is not None and self.expires_at is not None:
            raise ValueError("give expires_in_seconds or expires_at, not both")
        return self


class LinkOut(BaseModel):
    code: str
    short_url: str
    target_url: str
    is_custom: bool
    created_at: datetime
    expires_at: datetime | None
    click_count: int


class LinkCreated(LinkOut):
    delete_token: str = Field(description="Shown once. Send as X-Delete-Token to delete the link.")


class DailyClicks(BaseModel):
    date: str
    clicks: int


class ReferrerCount(BaseModel):
    referrer: str
    clicks: int


class LinkStats(BaseModel):
    code: str
    total_clicks: int
    last_30_days: list[DailyClicks]
    top_referrers: list[ReferrerCount]
