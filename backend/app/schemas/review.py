from datetime import datetime

from pydantic import BaseModel, Field


class ReviewIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)


class ReviewOut(BaseModel):
    id: int
    job_id: int
    job_title: str
    contractor_id: int
    client_name: str  # first name only
    rating: int
    comment: str
    created_at: datetime
