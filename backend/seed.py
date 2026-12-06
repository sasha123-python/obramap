"""Demo data for local development.  Usage:  python seed.py   (wipes and refills the DEV database)

Accounts (password Demo1234):  cliente@demo.es (client), pro1..pro4@demo.es (contractors)
"""

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base, SessionLocal, engine
from app.core.security import hash_password
from app.models.job import Category, Job, JobStatus
from app.models.user import Role, User
from app.services.geo import point_wkt

PWD = "Demo1234"

JOBS = [
    (
        "Reforma integral de baño 6 m²",
        "Cambiar bañera por plato de ducha, alicatado completo y lavabo nuevo.",
        "renovation",
        450000,
        "Carrer de Mallorca 401",
        "Eixample",
        41.4036,
        2.1744,
    ),
    (
        "Cambiar cuadro eléctrico",
        "Piso antiguo con fusibles. Necesito boletín para la compañía.",
        "electrical",
        90000,
        "Carrer de Verdi 20",
        "Gràcia",
        41.4045,
        2.1570,
    ),
    (
        "Fuga bajo el fregadero",
        "Gotea el sifón y la llave de paso. Urgente.",
        "plumbing",
        15000,
        "Passeig de Joan de Borbó 50",
        "Ciutat Vella",
        41.3807,
        2.1899,
    ),
    (
        "Pintar piso de 80 m²",
        "Paredes y techos en blanco roto. Piso vacío.",
        "painting",
        180000,
        "Carrer de Sants 120",
        "Sants-Montjuïc",
        41.3755,
        2.1330,
    ),
    (
        "Armario empotrado a medida",
        "Hueco de 2,4 m en dormitorio, puertas correderas.",
        "carpentry",
        None,
        "Carrer de Pujades 150",
        "Sant Martí",
        41.4010,
        2.1980,
    ),
    (
        "Parquet flotante en salón",
        "Unos 30 m², retirar moqueta existente.",
        "tiling",
        120000,
        "Avinguda de Sarrià 60",
        "Sarrià-Sant Gervasi",
        41.3930,
        2.1400,
    ),
    (
        "Revisar tejado con goteras",
        "Ático con terraza, entra agua cuando llueve fuerte.",
        "roofing",
        60000,
        "Carrer de Cartagena 300",
        "Horta-Guinardó",
        41.4130,
        2.1760,
    ),
    (
        "Derribar tabique cocina",
        "Abrir cocina al salón, tabique no portante de 3 m.",
        "demolition",
        80000,
        "Carrer de Bilbao 90",
        "Sant Martí",
        41.4030,
        2.2000,
    ),
]


async def main() -> None:
    if "obramap_test" in settings.DATABASE_URL:
        raise SystemExit("Refusing to seed the test database")
    async with engine.begin() as conn:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name != "geocode_cache")
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))

    async with SessionLocal() as db:
        client = User(
            email="cliente@demo.es",
            name="Marta Puig",
            role=Role.client,
            password_hash=hash_password(PWD),
            phone="+34 600 111 222",
            email_verified_at=datetime.now(timezone.utc),
        )
        db.add(client)
        # resolves disputes on admin.html when the server runs with ADMIN_EMAILS=admin@demo.es
        db.add(
            User(
                email="admin@demo.es",
                name="Admin ObraMap",
                role=Role.client,
                password_hash=hash_password(PWD),
                email_verified_at=datetime.now(timezone.utc),
            )
        )
        await db.flush()
        now = datetime.now(timezone.utc)
        for i, (t, d, c, b, a, dist, lat, lng) in enumerate(JOBS):
            db.add(
                Job(
                    owner_id=client.id,
                    title=t,
                    description=d,
                    category=Category(c),
                    budget_cents=b,
                    address=a,
                    district=dist,
                    location=point_wkt(lat, lng),
                    status=JobStatus.open,
                    expires_at=now + timedelta(days=30 - i),
                )
            )
        await seed_contractors(db)
        await db.commit()
    await engine.dispose()
    print(f"Seeded {len(JOBS)} jobs, {len(PROS)} contractors. Password for all: {PWD}")


PROS = [
    (
        "pro1@demo.es",
        "Jordi Ferrer",
        "Fontanero y calefacción, urgencias 24 h",
        ["plumbing", "renovation"],
        "Carrer de Provença 250",
        "Eixample",
        41.3960,
        2.1600,
        12,
        4000,
        15,
        4.8,
        23,
        31,
    ),
    (
        "pro2@demo.es",
        "Laia Soler",
        "Electricista autorizada · boletines",
        ["electrical"],
        "Carrer Gran de Gràcia 100",
        "Gràcia",
        41.4010,
        2.1530,
        8,
        4500,
        9,
        4.6,
        12,
        18,
    ),
    (
        "pro3@demo.es",
        "Reformas Nou Barris SL",
        "Reformas integrales llave en mano",
        ["renovation", "tiling", "demolition", "painting"],
        "Via Júlia 80",
        "Nou Barris",
        41.4410,
        2.1770,
        20,
        None,
        22,
        4.2,
        40,
        65,
    ),
    (
        "pro4@demo.es",
        "Pau Martí",
        "Carpintería y armarios a medida",
        ["carpentry", "painting"],
        "Carrer de Pere IV 200",
        "Sant Martí",
        41.4040,
        2.2010,
        10,
        3500,
        6,
        0.0,
        0,
        0,
    ),
]


async def seed_contractors(db) -> None:
    from app.models.contractor_profile import ContractorProfile

    for email, name, head, cats, addr, dist, lat, lng, radius, rate, years, *_ in PROS:
        u = User(
            email=email,
            name=name,
            role=Role.contractor,
            password_hash=hash_password(PWD),
            email_verified_at=datetime.now(timezone.utc),
        )
        db.add(u)
        await db.flush()
        db.add(
            ContractorProfile(
                user_id=u.id,
                headline=head,
                bio=f"{head}. Presupuesto sin compromiso en toda Barcelona.",
                categories=cats,
                base_address=addr,
                district=dist,
                base_location=point_wkt(lat, lng),
                service_radius_km=radius,
                hourly_rate_cents=rate,
                years_experience=years,
                photos=[],
                rating_avg=0,
                rating_count=0,
                jobs_completed=0,
            )
        )
    await db.flush()
    await seed_reviews(db)


REVIEWS = {  # contractor email -> [(rating, comment)]
    "pro1@demo.es": [
        (5, "Rapidísimo y muy limpio. Repetiría."),
        (5, "Arregló la fuga en una hora."),
        (4, "Buen trabajo, algo caro."),
    ],
    "pro2@demo.es": [(5, "Boletín en dos días, todo perfecto."), (4, "Muy profesional.")],
    "pro3@demo.es": [
        (4, "La reforma quedó bien, se retrasaron una semana."),
        (5, "Equipo serio y ordenado."),
        (3, "Correcto."),
    ],
}


async def seed_reviews(db) -> None:
    """Completed jobs with accepted quotes and real reviews, so ratings are computed, not invented."""
    from sqlalchemy import select

    from app.api.reviews import recompute_rating
    from app.models.contractor_profile import ContractorProfile
    from app.models.quote import Quote, QuoteStatus
    from app.models.review import Review

    client = await db.scalar(select(User).where(User.email == "cliente@demo.es"))
    now = datetime.now(timezone.utc)
    for email, items in REVIEWS.items():
        pro = await db.scalar(select(User).where(User.email == email))
        prof = await db.get(ContractorProfile, pro.id)
        for i, (rating, comment) in enumerate(items):
            job = Job(
                owner_id=client.id,
                title=f"Trabajo terminado #{i + 1}",
                description="Obra finalizada (demo).",
                category=Category(prof.categories[0]),
                budget_cents=50000,
                address="Barcelona",
                district=prof.district,
                location=point_wkt(41.39 + i / 200, 2.16 + i / 200),
                status=JobStatus.completed,
                expires_at=now,
            )
            db.add(job)
            await db.flush()
            db.add(
                Quote(
                    job_id=job.id,
                    contractor_id=pro.id,
                    price_cents=50000,
                    message="Presupuesto demo",
                    status=QuoteStatus.accepted,
                )
            )
            db.add(Review(job_id=job.id, client_id=client.id, contractor_id=pro.id, rating=rating, comment=comment))
        prof.jobs_completed = len(items)
        await db.flush()
        await recompute_rating(db, pro.id)


if __name__ == "__main__":
    asyncio.run(main())
