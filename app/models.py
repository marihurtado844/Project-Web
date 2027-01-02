"""SQLAlchemy models. Import every model here so Alembic autogenerate sees it."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    JSON,
    ForeignKey,
    Index,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        # Second line of defence: the database itself rejects mixed-case emails.
        CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        PrimaryKeyConstraint("id", name="pk_users"),
        UniqueConstraint("email", name="uq_users_email"),
    )

    id: Mapped[int] = mapped_column()
    # 320 = the maximum length of an email address (64 local part + @ + 255 domain).
    email: Mapped[str] = mapped_column(String(320))
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    @validates("email")
    def _normalize_email(self, _key: str, email: str) -> str:
        return email.strip().lower()

    def __repr__(self) -> str:
        return f"User(id={self.id!r}, email={self.email!r})"


class Search(Base):
    """One trip search. user_id is empty for searches made without an account."""

    __tablename__ = "searches"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_searches"),
        CheckConstraint("trip_type IN ('one_way', 'round_trip')", name="ck_searches_trip_type"),
        # A one-way search has no return date; a round trip returns on or after the departure.
        CheckConstraint(
            "(trip_type = 'one_way' AND return_date IS NULL)"
            " OR (trip_type = 'round_trip' AND return_date IS NOT NULL"
            " AND return_date >= departure_date)",
            name="ck_searches_return_date",
        ),
        CheckConstraint("adults >= 1", name="ck_searches_adults_min"),
        CheckConstraint("children >= 0", name="ck_searches_children_min"),
        CheckConstraint("infants >= 0 AND infants <= adults", name="ck_searches_infants_range"),
        # History: the signed-in user's searches, newest first.
        Index("ix_searches_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column()
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_searches_user_id_users", ondelete="CASCADE")
    )
    origin_city: Mapped[str] = mapped_column(String(100))
    destination_city: Mapped[str] = mapped_column(String(100))
    trip_type: Mapped[str] = mapped_column(String(16))
    departure_date: Mapped[date] = mapped_column(Date)
    return_date: Mapped[date | None] = mapped_column(Date)
    adults: Mapped[int] = mapped_column()
    children: Mapped[int] = mapped_column(server_default=text("0"))
    infants: Mapped[int] = mapped_column(server_default=text("0"))
    # Favourites are the searches the user marked; history is every search of the user.
    is_saved: Mapped[bool] = mapped_column(Boolean, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # How each provider did for each direction:
    # [{"provider": "Google Flights", "direction": "outbound", "status": "timeout"}, ...]
    provider_status: Mapped[list[dict]] = mapped_column(
        JSON, default=list, server_default=text("'[]'")
    )

    options: Mapped[list["TravelOption"]] = relationship(
        back_populates="search",
        cascade="all, delete-orphan",
        passive_deletes=True,
        # Saved in the order they are returned: outbound first, then return.
        order_by="TravelOption.id",
    )

    recommendation: Mapped["Recommendation | None"] = relationship(
        back_populates="search", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:
        return (
            f"Search(id={self.id!r}, {self.origin_city!r} -> {self.destination_city!r}, "
            f"{self.trip_type!r})"
        )


def _end_check(end: str) -> str:
    lat, lon = f"{end}_latitude", f"{end}_longitude"
    return (
        f"({lat} IS NULL AND {lon} IS NULL) OR ({lat} IS NOT NULL AND {lon} IS NOT NULL"
        f" AND {lat} BETWEEN -90 AND 90 AND {lon} BETWEEN -180 AND 180)"
    )


# Also in the migration that added the columns (alembic/versions/b5e1c0d4a9f2_add_coordinates_to_travel_options.py).
COORDINATES_CHECK = f"({_end_check('origin')}) AND ({_end_check('destination')})"


class TravelOption(Base):
    """One way of making one leg of a search, as quoted by a provider."""

    __tablename__ = "travel_options"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_travel_options"),
        CheckConstraint("direction IN ('outbound', 'return')", name="ck_travel_options_direction"),
        CheckConstraint("mode IN ('flight', 'coach', 'train')", name="ck_travel_options_mode"),
        CheckConstraint(
            "fare_basis IN ('group_total', 'per_person', 'unknown', 'estimated')",
            name="ck_travel_options_fare_basis",
        ),
        CheckConstraint("duration_min > 0", name="ck_travel_options_duration"),
        CheckConstraint("stops >= 0", name="ck_travel_options_stops"),
        CheckConstraint(
            "price_total_eur IS NULL OR price_total_eur >= 0", name="ck_travel_options_price"
        ),
        # An estimate is a range for the group and has no single price; every other option has
        # no range.
        CheckConstraint(
            "(fare_basis = 'estimated' AND price_total_eur IS NULL AND price_low_eur IS NOT NULL"
            " AND price_high_eur IS NOT NULL AND price_low_eur >= 0"
            " AND price_high_eur >= price_low_eur)"
            " OR (fare_basis <> 'estimated' AND price_low_eur IS NULL AND price_high_eur IS NULL)",
            name="ck_travel_options_estimate",
        ),
        # Each end has both coordinates or neither, in range (#95).
        CheckConstraint(COORDINATES_CHECK, name="ck_travel_options_coordinates"),
        Index("ix_travel_options_search_id", "search_id"),
    )

    id: Mapped[int] = mapped_column()
    search_id: Mapped[int] = mapped_column(
        ForeignKey("searches.id", name="fk_travel_options_search_id_searches", ondelete="CASCADE")
    )
    direction: Mapped[str] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(50))
    carrier: Mapped[str | None] = mapped_column(String(100))
    origin_place: Mapped[str] = mapped_column(String(100))
    destination_place: Mapped[str] = mapped_column(String(100))
    depart_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    arrive_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_min: Mapped[int] = mapped_column()
    stops: Mapped[int] = mapped_column(server_default=text("0"))
    # Empty when the provider gives no price (scheduled trains).
    price_total_eur: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # What price_total_eur means: the whole group, one person, or not verified. "estimated" is
    # not a quote: the group's price is the range price_low_eur to price_high_eur (decision 27).
    fare_basis: Mapped[str] = mapped_column(String(16), server_default="unknown")
    price_low_eur: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_high_eur: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    co2_kg: Mapped[float | None] = mapped_column(Float)
    booking_url: Mapped[str | None] = mapped_column(String(2048))
    # Where the option starts and ends, in WGS 84 degrees, when the provider gives them (#95).
    origin_latitude: Mapped[float | None] = mapped_column(Float)
    origin_longitude: Mapped[float | None] = mapped_column(Float)
    destination_latitude: Mapped[float | None] = mapped_column(Float)
    destination_longitude: Mapped[float | None] = mapped_column(Float)
    # When the provider gave the quote, even if the answer came from the cache.
    quoted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    is_demo: Mapped[bool] = mapped_column(Boolean, server_default=false())

    search: Mapped[Search] = relationship(back_populates="options")

    def __repr__(self) -> str:
        return f"TravelOption(id={self.id!r}, {self.mode!r}, {self.provider!r})"


class Recommendation(Base):
    """The trip assistant's explanation of a search's options, saved when it completes."""

    __tablename__ = "recommendations"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_recommendations"),
        # At most one per search: asking again shows the saved one.
        UniqueConstraint("search_id", name="uq_recommendations_search_id"),
    )

    id: Mapped[int] = mapped_column()
    search_id: Mapped[int] = mapped_column(
        ForeignKey("searches.id", name="fk_recommendations_search_id_searches", ondelete="CASCADE")
    )
    text: Mapped[str] = mapped_column(Text)
    # Which model wrote it (GROQ_MODEL at the time).
    model: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    search: Mapped[Search] = relationship(back_populates="recommendation")

    def __repr__(self) -> str:
        return f"Recommendation(id={self.id!r}, search_id={self.search_id!r})"


class ProviderCacheEntry(Base):
    """One provider's answer for one leg, shared by every search that asks the same thing.

    The key holds only the trip (provider, cities, date, direction, travellers, currency),
    never who asked, so the cache has no personal data.
    """

    __tablename__ = "provider_cache"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_provider_cache"),
        UniqueConstraint("key", name="uq_provider_cache_key"),
        Index("ix_provider_cache_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column()
    key: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(50))
    # The options as ProviderOption JSON, each with the quoted_at the provider gave.
    options: Mapped[list[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"ProviderCacheEntry({self.key!r}, expires_at={self.expires_at!r})"


class ProviderUsage(Base):
    """How many real calls a provider has been asked for in one month (UTC), for its budget."""

    __tablename__ = "provider_usage"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_provider_usage"),
        UniqueConstraint("provider", "month", name="uq_provider_usage_provider_month"),
        CheckConstraint("calls >= 0", name="ck_provider_usage_calls"),
    )

    id: Mapped[int] = mapped_column()
    provider: Mapped[str] = mapped_column(String(50))
    # 'YYYY-MM'. A new month is a new row, so the count starts again by itself.
    month: Mapped[str] = mapped_column(String(7))
    calls: Mapped[int] = mapped_column(server_default=text("0"))

    def __repr__(self) -> str:
        return f"ProviderUsage({self.provider!r}, {self.month!r}, calls={self.calls!r})"
