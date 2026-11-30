"""Import every model here so Alembic autogenerate and tests see the full metadata."""
from app.core.db import Base  # noqa: F401
from app.models.user import ConsentLog, EmailToken, RevokedToken, Role, User  # noqa: F401
from app.models.job import Category, Job, JobPhoto, JobStatus  # noqa: F401
from app.models.geocode_cache import GeocodeCache  # noqa: F401
from app.models.contractor_profile import ContractorProfile  # noqa: F401
from app.models.quote import Quote, QuoteStatus  # noqa: F401
from app.models.moderation import AdminAction, Report, UserWarning  # noqa: F401
from app.models.review import Review  # noqa: F401
from app.models.conversation import (ChatReminder, Conversation, Message, MessageKind,  # noqa: F401
                                     OfferTemplate, RequestStatus, SavedReply)
from app.models.favorite import Favorite  # noqa: F401
from app.models.stats import DailyStat  # noqa: F401
