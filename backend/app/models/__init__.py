"""Import every model here so Alembic autogenerate and tests see the full metadata."""
from app.core.db import Base  # noqa: F401
from app.models.user import ConsentLog, EmailToken, RevokedToken, Role, User  # noqa: F401
from app.models.job import Category, Job, JobStatus  # noqa: F401
from app.models.geocode_cache import GeocodeCache  # noqa: F401
from app.models.contractor_profile import ContractorProfile  # noqa: F401
from app.models.quote import Quote, QuoteStatus  # noqa: F401
from app.models.payment import AdminAction, Payment, PaymentStatus, StripeEvent  # noqa: F401
from app.models.review import Review  # noqa: F401
from app.models.conversation import (ChatReminder, ChatReport, Conversation, Message, MessageKind,  # noqa: F401
                                     OfferTemplate, RequestStatus, SavedReply)
