"""
MIXMATE Cloud Server
- WebSocket bridge tussen machines en klantportaal
- REST API voor portaal
- Eigen e-mail + wachtwoord authenticatie
"""

import asyncio
import json
import os
import secrets
import hashlib
import hmac
import csv
import io
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import base64
import html as html_lib
import re
import time
from datetime import datetime, timedelta, date, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Depends, Request, UploadFile, File, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlmodel import Field, Session, SQLModel, create_engine, select, delete, Relationship
from sqlalchemy import text, Column, LargeBinary
import httpx
import jwt
import boto3
from botocore.exceptions import ClientError
try:
    from .employment_contract import build_sections, render_pdf, ContractError, missing, check_personal
except ImportError:
    from employment_contract import build_sections, render_pdf, ContractError, missing, check_personal
try:
    from .academy_content import MODULES as ACADEMY_MODULES
except ImportError:
    from academy_content import MODULES as ACADEMY_MODULES
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# ── Database ──────────────────────────────────────────────────────────────────

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./mixmate_cloud.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {},
)

class Customer(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(index=True, unique=True)
    name: str = ""
    password_hash: str = ""
    must_change_password: bool = Field(default=False)
    newsletter_subscribed: bool = Field(default=False)
    company: str = ""
    phone: str = ""
    address_line1: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = "Nederland"
    created_at: datetime = Field(default_factory=datetime.utcnow)
    last_login: Optional[datetime] = None
    email_verified: bool = Field(default=False)
    verify_code_hash: Optional[str] = None
    verify_expires: Optional[datetime] = None
    twofa_method: str = Field(default="")             # "" = nog niet gekozen, "totp" of "email"
    twofa_secret: Optional[str] = None                # base32 TOTP-geheim (alleen bij method=totp)
    twofa_last_step: int = Field(default=0)           # laatst gebruikte 30s-stap: een code werkt maar één keer
    twofa_code_hash: Optional[str] = None             # mailcode (method=email)
    twofa_code_expires: Optional[datetime] = None
    academy_welcomed_at: Optional[datetime] = None   # welkomst- en cursusmail verstuurd
    employee_status: str = Field(default="")   # "" = volgens e-maildomein, "active" = toegevoegd, "removed" = geen toegang
    machines: list["Machine"] = Relationship(back_populates="customer")

class Machine(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    machine_id: str = Field(index=True, unique=True)
    pair_code: str = Field(index=True)
    pair_code_expires: datetime
    paired: bool = False
    name: str = "Mijn Machine"
    model: str = ""
    version: str = ""
    serial_number: str = ""
    serial_number_confirmed: bool = False  # True zodra machine zelf het serienummer heeft gestuurd
    short_code: str = ""                   # Laatste 4 alfanumerieke chars van serial_number / machine_id
    last_seen: Optional[datetime] = None
    last_error: str = ""                   # Laatste foutmelding van de machine
    last_error_at: Optional[datetime] = None
    linked_machine_id: str = ""            # machine_id van gekoppelde Cocktailmachine (Pi 5)
    linked_machine_version: str = ""       # Softwareversie van de Cocktailmachine
    pump_count: int = 0                          # Aantal aangesloten pompen (via heartbeat)
    blocked: bool = False                        # Machine geblokkeerd (bijv. bij uitstaande factuur)
    blocked_by: str = ""                         # "admin" | "customer" | ""
    blocked_reason: str = ""
    installation_date: Optional[date] = None   # datum van fysieke installatie (door monteur)
    warranty_start: Optional[date] = None      # ingangsdatum garantie (kan eerder zijn)
    warranty_years: int = 2                    # totale garantieduur in jaren (2 t/m 5)
    warranty_type: str = "factory"             # "factory" | "mixcare"
    customer_id: Optional[int] = Field(default=None, foreign_key="customer.id")
    customer: Optional[Customer] = Relationship(back_populates="machines")

class MachineMember(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    machine_id: str = Field(index=True)
    customer_id: int = Field(foreign_key="customer.id")
    role: str = "staff"   # "manager" | "staff"
    added_at: datetime = Field(default_factory=datetime.utcnow)

class FlushLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    machine_id: str = Field(index=True)
    flushed_at: datetime = Field(default_factory=datetime.utcnow)
    pump_slots: str = "[]"        # JSON: [1, 2, 4]
    durations_json: str = "{}"    # JSON: {"1": 14, "2": 8}
    flushed_by: Optional[int] = Field(default=None, foreign_key="customer.id")

class RecipeLock(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    machine_id: str = Field(index=True)
    recipe_id: int

class FlushSchedule(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    machine_id: str = Field(index=True, unique=True)
    enabled: bool = True
    day_of_week: int = 0   # 0=maandag … 6=zondag

class MachineBackup(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(index=True, foreign_key="customer.id")
    source_machine_id: str
    source_machine_name: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)
    # JSON: {"ingredient_categories": [...], "ingredients": [...], "glasses": [...], "categories": [...], "recipes": [...]}
    data_json: str = "{}"

class FinanceEntry(SQLModel, table=True):
    """Rekening van een investering (inbreng) of privé-uitgave van een vennoot. Bedragen in centen."""
    id: Optional[int] = Field(default=None, primary_key=True)
    entry_type: str = Field(default="investering", index=True)   # investering | prive
    person_email: str = Field(index=True)
    entry_date: date
    description: str = ""
    supplier: str = ""
    amount_cents: int = 0            # totaalbedrag incl. BTW
    vat_cents: int = 0               # BTW-bedrag
    vat_rate: float = 21.0
    in_tax_return: bool = True       # meenemen in de belastingaangifte
    vat_to_person: bool = False      # BTW hiervan gaat terug naar de persoon (privé)
    vat_paid_at: Optional[date] = None
    notes: str = ""
    attachment_name: str = ""
    attachment_mime: str = ""
    created_by: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)

class FinanceVatDraft(SQLModel, table=True):
    """Handmatig ingevulde bedragen (omzet e.d.) voor de BTW-aangifte van één periode, in centen."""
    period_key: str = Field(primary_key=True)      # bijv. 2026-Q3 of 2026-M09
    data_json: str = "{}"
    updated_by: str = ""
    updated_at: datetime = Field(default_factory=datetime.utcnow)

class AcademyResult(SQLModel, table=True):
    """Beste quizresultaat per medewerker en module van de Academy."""
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(index=True, foreign_key="customer.id")
    module_id: str
    score: int = 0
    total: int = 0
    passed: bool = False
    updated_at: datetime = Field(default_factory=datetime.utcnow)

class AcademySignoff(SQLModel, table=True):
    """Praktijkaftekening: een beheerder bevestigt dat de handeling is voorgedaan."""
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(index=True, foreign_key="customer.id")
    module_id: str
    signed_by: str = ""
    signed_at: datetime = Field(default_factory=datetime.utcnow)

class EmployeeDocument(SQLModel, table=True):
    """Contract of ander document in het dossier van een medewerker, met bewijs van ondertekening."""
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(index=True, foreign_key="customer.id")
    title: str
    filename: str = ""
    sha256: str = ""                      # vingerafdruk van het bestand zoals het is ondertekend
    needs_signature: bool = True
    uploaded_by: str = ""
    uploaded_at: datetime = Field(default_factory=datetime.utcnow)
    viewed_at: Optional[datetime] = None
    signed_at: Optional[datetime] = None
    signed_name: str = ""
    signed_email: str = ""
    signature_png: str = ""
    signed_ip: str = ""
    signed_agent: str = ""
    contract: str = ""                    # JSON met de tekst van een in het portaal opgesteld contract
    verification: str = ""                # JSON: uitkomst van de identiteitscontrole (geen beelden)
    seal: str = ""                        # HMAC over alles wat bij de ondertekening hoort

class EmployeeDocumentData(SQLModel, table=True):
    """Bestandsinhoud; in de database (achter inlog), niet in /uploads (publiek)."""
    document_id: int = Field(primary_key=True, foreign_key="employeedocument.id")
    data: bytes = Field(sa_column=Column(LargeBinary))

class FinanceAttachment(SQLModel, table=True):
    """Bonnetje/factuur bij een FinanceEntry. Bewust in de database (achter inlog) en niet in /uploads (publiek)."""
    entry_id: int = Field(primary_key=True, foreign_key="financeentry.id")
    data: bytes = Field(sa_column=Column(LargeBinary))

class PartyTicket(SQLModel, table=True):
    id: str = Field(primary_key=True)                 # uuid4
    email: str = Field(index=True)                    # meerdere tickets per adres toegestaan (zie TICKET_MAX_PER_EMAIL)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    status: str = "issued"                            # issued | used
    used_at: Optional[datetime] = None
    scanned_by: Optional[str] = None

class TicketResponse(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    ticket_id: int = Field(foreign_key="supportticket.id", index=True)
    author_name: str = ""
    message: str = ""
    is_admin: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)

class SupportTicket(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: int = Field(foreign_key="customer.id", index=True)
    ticket_type: str = "service"        # service | offerte
    machine_name: str = ""
    machine_serial: str = ""
    category: str = ""
    urgency: str = ""
    description: str = ""
    preferred_date: str = ""
    preferred_time: str = ""
    status: str = "open"               # open | ingepland | in_behandeling | opgelost
    appointment_at: Optional[datetime] = None
    appointment_note: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)

# ── Webshop ───────────────────────────────────────────────────────────────────

class ShopSettings(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_name: str = ""
    address_line1: str = ""
    address_line2: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = "Nederland"
    kvk: str = ""
    btw_number: str = ""
    iban: str = ""
    email: str = ""
    phone: str = ""
    website: str = ""
    btw_rate: float = 21.0
    invoice_prefix: str = "INV"
    next_invoice_number: int = 1
    payment_days: int = 14
    invoice_note: str = ""
    faire_api_token: str = ""

class GlassSeries(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = ""
    description: str = ""
    sort_order: int = 0

class GlassProduct(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    series_id: Optional[int] = Field(default=None, foreign_key="glassseries.id")
    name: str = ""
    description: str = ""
    volume_ml: float = 0.0
    price_excl: float = 0.0
    purchase_price: float = 0.0
    unit: str = "stuk"
    min_order: int = 1
    image_url: str = ""
    active: bool = True
    created_at: datetime = Field(default_factory=datetime.utcnow)

class GlassOrder(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_name: str = ""
    customer_company: str = ""
    customer_email: str = ""
    customer_phone: str = ""
    address_line1: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = "Nederland"
    notes: str = ""
    invoice_number: str = ""
    invoice_sent_at: Optional[datetime] = None
    btw_rate_snapshot: float = 21.0
    status: str = "nieuw"              # nieuw | bevestigd | verzonden | afgeleverd | geannuleerd
    payment_status: str = "openstaand"  # openstaand | betaald | te_laat
    paid_at: Optional[datetime] = None
    reminder_sent_at: Optional[datetime] = None
    refund_amount: float = 0.0
    refund_reason: str = ""
    refund_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)

class GlassOrderItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="glassorder.id", index=True)
    product_id: int
    product_name: str = ""
    price_excl: float = 0.0
    quantity: int = 1

class MixcareInvoice(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    invoice_number: str = Field(index=True)
    customer_id: int = Field(foreign_key="customer.id", index=True)
    machine_id: str = ""
    machine_name: str = ""
    warranty_years: int = 0
    amount: float = 0.0
    due_date: Optional[date] = None
    status: str = "openstaand"   # openstaand | betaald
    created_at: datetime = Field(default_factory=datetime.utcnow)

class ManualInvoice(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    invoice_number: str = Field(index=True, default="")
    customer_id: Optional[int] = Field(default=None, foreign_key="customer.id")
    customer_name: str = ""
    customer_email: str = ""
    machine_id: str = ""
    subject: str = ""
    lines: str = "[]"            # JSON: [{description, quantity, unit_price_excl}]
    btw_rate: float = 21.0
    status: str = "openstaand"   # openstaand | betaald
    due_date: Optional[date] = None
    notes: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)

# ── Personeelsportaal ─────────────────────────────────────────────────────────

HR_ADMIN_EMAIL = "r.muller@mixmate.nl"

UPLOADS_DIR = Path(__file__).parent.parent / "uploads" / "tickets"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

R2_BUCKET = os.environ.get("R2_BUCKET_NAME", "")
R2_ENDPOINT = os.environ.get("R2_ENDPOINT_URL", "")
R2_ACCESS_KEY = os.environ.get("R2_ACCESS_KEY_ID", "")
R2_SECRET_KEY = os.environ.get("R2_SECRET_ACCESS_KEY", "")
USE_R2 = bool(R2_BUCKET and R2_ENDPOINT and R2_ACCESS_KEY and R2_SECRET_KEY)

def _r2_client():
    return boto3.client(
        "s3",
        endpoint_url=R2_ENDPOINT,
        aws_access_key_id=R2_ACCESS_KEY,
        aws_secret_access_key=R2_SECRET_KEY,
        region_name="auto",
    )

def r2_upload(content: bytes, key: str, content_type: str):
    _r2_client().put_object(Bucket=R2_BUCKET, Key=key, Body=content, ContentType=content_type)

def r2_download(key: str) -> bytes:
    resp = _r2_client().get_object(Bucket=R2_BUCKET, Key=key)
    return resp["Body"].read()

def r2_delete(key: str):
    try:
        _r2_client().delete_object(Bucket=R2_BUCKET, Key=key)
    except ClientError:
        pass

class Employee(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    customer_id: Optional[int] = Field(default=None, foreign_key="customer.id", unique=True)
    first_name: str = ""
    last_name: str = ""
    email: str = Field(index=True, unique=True)
    phone: str = ""
    address: str = ""
    city: str = ""
    postal_code: str = ""
    iban: str = ""
    bsn: str = ""
    date_of_birth: str = ""
    birth_place: str = ""
    hourly_rate: float = 0.0
    contract_type: str = ""   # vast | flex | oproep
    notes: str = ""
    active: bool = True
    invite_token: Optional[str] = Field(default=None, index=True)
    invite_expires: Optional[datetime] = None
    data_confirmed: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)

class Festival(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = ""
    location: str = ""
    date_start: str = ""
    date_end: str = ""
    description: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)

class FestivalAssignment(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    festival_id: int = Field(foreign_key="festival.id", index=True)
    employee_id: int = Field(foreign_key="employee.id", index=True)
    role: str = ""
    notes: str = ""

class FestivalTicket(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    festival_id: int = Field(foreign_key="festival.id", index=True)
    employee_id: Optional[int] = Field(default=None, foreign_key="employee.id")  # None = voor iedereen
    filename: str = ""
    original_name: str = ""
    mime_type: str = ""
    ticket_date: str = ""   # bijv. "2025-07-04" — dag waarvoor het ticket geldt
    release_date: str = ""  # leeg = direct zichtbaar, anders datum vanaf wanneer zichtbaar
    uploaded_at: datetime = Field(default_factory=datetime.utcnow)

class EmployeeTask(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    employee_id: int = Field(foreign_key="employee.id", index=True)
    key: str = ""        # bijv. "confirm_data", "change_password"
    label: str = ""
    completed: bool = False
    completed_at: Optional[datetime] = None
    form_fields: str = ""   # JSON: [{id, label, type: text|yesno|number, required}]
    form_response: str = "" # JSON: {field_id: antwoord}

class PilotOffer(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = ""
    price: float = 949.0
    conditions: str = ""   # JSON list of bullet strings
    extra_info: str = ""   # extra vrije tekst
    is_active: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)

class PilotApplication(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    pilot_offer_id: Optional[int] = Field(default=None, foreign_key="pilotoffer.id")
    name: str = ""
    company: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    message: str = ""
    status: str = "nieuw"  # nieuw | in_behandeling | goedgekeurd | afgewezen
    notes: str = ""
    applied_at: datetime = Field(default_factory=datetime.utcnow)

class NewsletterSend(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    subject: str = ""
    content: str = ""
    sent_count: int = 0
    failed_count: int = 0
    sent_at: datetime = Field(default_factory=datetime.utcnow)

def create_tables():
    SQLModel.metadata.create_all(engine)
    # Voeg nieuwe kolommen toe aan bestaande tabellen als ze nog niet bestaan
    migrations = [
        "ALTER TABLE machine ADD COLUMN serial_number VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE machine ADD COLUMN serial_number_confirmed BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE supportticket ADD COLUMN appointment_note VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE supportticket ADD COLUMN ticket_type VARCHAR NOT NULL DEFAULT 'service'",
        "ALTER TABLE customer ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE customer ADD COLUMN newsletter_subscribed BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE glassproduct ADD COLUMN purchase_price REAL NOT NULL DEFAULT 0.0",
        "ALTER TABLE glassproduct ALTER COLUMN sort_order SET DEFAULT 0",
        "ALTER TABLE glassorder ADD COLUMN refund_amount REAL NOT NULL DEFAULT 0.0",
        "ALTER TABLE glassorder ADD COLUMN refund_reason VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE glassorder ADD COLUMN refund_at TIMESTAMP",
        "ALTER TABLE customer ADD COLUMN company VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE customer ADD COLUMN phone VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE customer ADD COLUMN address_line1 VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE customer ADD COLUMN postal_code VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE customer ADD COLUMN city VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE customer ADD COLUMN country VARCHAR NOT NULL DEFAULT 'Nederland'",
        "ALTER TABLE glassorder ADD COLUMN payment_status VARCHAR NOT NULL DEFAULT 'openstaand'",
        "ALTER TABLE glassorder ADD COLUMN paid_at TIMESTAMP",
        "ALTER TABLE glassorder ADD COLUMN reminder_sent_at TIMESTAMP",
        "ALTER TABLE glassproduct ADD COLUMN series_id INTEGER REFERENCES glassseries(id)",
        "ALTER TABLE glassproduct ADD COLUMN volume_ml REAL NOT NULL DEFAULT 0.0",
        "ALTER TABLE employee ADD COLUMN birth_place VARCHAR NOT NULL DEFAULT ''",
        "DROP INDEX IF EXISTS ix_partyticket_email",
        "ALTER TABLE festivalticket ADD COLUMN ticket_date VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE festivalticket ADD COLUMN release_date VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE employeetask ADD COLUMN form_fields TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE employeetask ADD COLUMN form_response TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE pilotapplication ADD COLUMN pilot_offer_id INTEGER REFERENCES pilotoffer(id)",
        "ALTER TABLE machine ADD COLUMN short_code VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE machine ADD COLUMN last_error VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE machine ADD COLUMN last_error_at TIMESTAMP",
        "ALTER TABLE machine ADD COLUMN linked_machine_id VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE machine ADD COLUMN linked_machine_version VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE customer ADD COLUMN last_login TIMESTAMP",
        "ALTER TABLE machine ADD COLUMN installation_date DATE",
        "ALTER TABLE machine ADD COLUMN warranty_start DATE",
        "ALTER TABLE machine ADD COLUMN warranty_years INTEGER NOT NULL DEFAULT 2",
        "ALTER TABLE machine ADD COLUMN warranty_type VARCHAR NOT NULL DEFAULT 'factory'",
        "ALTER TABLE machine ADD COLUMN pump_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE machine ADD COLUMN blocked BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE machine ADD COLUMN blocked_by VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE machine ADD COLUMN blocked_reason VARCHAR NOT NULL DEFAULT ''",
        """CREATE TABLE IF NOT EXISTS mixcareinvoice (
            id SERIAL PRIMARY KEY,
            invoice_number VARCHAR NOT NULL,
            customer_id INTEGER REFERENCES customer(id),
            machine_id VARCHAR NOT NULL DEFAULT '',
            machine_name VARCHAR NOT NULL DEFAULT '',
            warranty_years INTEGER NOT NULL DEFAULT 0,
            amount REAL NOT NULL DEFAULT 0.0,
            due_date DATE,
            status VARCHAR NOT NULL DEFAULT 'openstaand',
            created_at TIMESTAMP NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS manualinvoice (
            id SERIAL PRIMARY KEY,
            invoice_number VARCHAR NOT NULL DEFAULT '',
            customer_id INTEGER REFERENCES customer(id),
            customer_name VARCHAR NOT NULL DEFAULT '',
            customer_email VARCHAR NOT NULL DEFAULT '',
            machine_id VARCHAR NOT NULL DEFAULT '',
            subject VARCHAR NOT NULL DEFAULT '',
            lines TEXT NOT NULL DEFAULT '[]',
            btw_rate REAL NOT NULL DEFAULT 21.0,
            status VARCHAR NOT NULL DEFAULT 'openstaand',
            due_date DATE,
            notes TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP NOT NULL DEFAULT NOW()
        )""",
        "ALTER TABLE shopsettings ADD COLUMN IF NOT EXISTS faire_api_token VARCHAR NOT NULL DEFAULT ''",
    ]
    for sql in migrations:
        try:
            with engine.connect() as conn:
                conn.execute(text(sql))
                conn.commit()
                print(f"[MIGRATION OK] {sql[:60]}", flush=True)
        except Exception as exc:
            print(f"[MIGRATION SKIP] {sql[:60]} — {exc}", flush=True)

    # E-mailverificatie: bestaande accounts blijven werken. De UPDATE draait alleen als de kolom
    # zojuist is toegevoegd, anders zouden nieuwe (ongeverifieerde) accounts elke start alsnog geverifieerd worden.
    try:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE customer ADD COLUMN email_verified BOOLEAN NOT NULL DEFAULT FALSE"))
            conn.commit()
        with engine.connect() as conn:
            conn.execute(text("UPDATE customer SET email_verified = TRUE"))
            conn.commit()
        print("[MIGRATION OK] email_verified toegevoegd; bestaande accounts geverifieerd", flush=True)
    except Exception as exc:
        print(f"[MIGRATION SKIP] email_verified — {exc}", flush=True)
    for sql in (
        "ALTER TABLE customer ADD COLUMN verify_code_hash VARCHAR",
        "ALTER TABLE customer ADD COLUMN verify_expires TIMESTAMP",
        "ALTER TABLE customer ADD COLUMN twofa_method VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE customer ADD COLUMN twofa_secret VARCHAR",
        "ALTER TABLE customer ADD COLUMN twofa_last_step BIGINT NOT NULL DEFAULT 0",
        "ALTER TABLE customer ADD COLUMN twofa_code_hash VARCHAR",
        "ALTER TABLE customer ADD COLUMN twofa_code_expires TIMESTAMP",
        "ALTER TABLE customer ADD COLUMN academy_welcomed_at TIMESTAMP",
        "ALTER TABLE customer ADD COLUMN employee_status VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE employeedocument ADD COLUMN contract VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE employeedocument ADD COLUMN verification VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE employeedocument ADD COLUMN seal VARCHAR NOT NULL DEFAULT ''",
    ):
        try:
            with engine.connect() as conn:
                conn.execute(text(sql)); conn.commit()
        except Exception:
            pass

def get_session():
    with Session(engine) as session:
        yield session

# ── Wachtwoord hashing ────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    h = hashlib.sha256((salt + password).encode()).hexdigest()
    return f"{salt}:{h}"

def verify_password(password: str, password_hash: str) -> bool:
    try:
        salt, h = password_hash.split(":", 1)
        return hashlib.sha256((salt + password).encode()).hexdigest() == h
    except Exception:
        return False

# ── JWT Auth ──────────────────────────────────────────────────────────────────

JWT_SECRET   = os.getenv("JWT_SECRET", "")
if not JWT_SECRET:
    print("WARNING: JWT_SECRET env var not set — tokens will be invalidated on every restart!", flush=True)
    JWT_SECRET = secrets.token_hex(32)
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "")   # geheim wachtwoord voor admin endpoints
ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "r.muller@mixmate.nl,info@mixmate.nl,h.louwrink@mixmate.nl").split(",") if e.strip()}

security = HTTPBearer(auto_error=False)

def create_token(customer_id: int) -> str:
    payload = {"sub": str(customer_id), "exp": datetime.utcnow() + timedelta(days=30)}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)) -> int:
    if not credentials:
        raise HTTPException(status_code=401, detail="Niet ingelogd")
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=["HS256"])
        return int(payload["sub"])
    except Exception:
        raise HTTPException(status_code=401, detail="Sessie verlopen — log opnieuw in")

def verify_admin(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not credentials or not ADMIN_SECRET:
        raise HTTPException(status_code=401, detail="Admin niet geconfigureerd")
    if credentials.credentials != ADMIN_SECRET:
        raise HTTPException(status_code=403, detail="Ongeldig admin wachtwoord")

def verify_admin_user(credentials: HTTPAuthorizationCredentials = Depends(security), db: Session = Depends(get_session)) -> int:
    """Admin-check op basis van klantsessie: alleen e-mailadressen in ADMIN_EMAILS."""
    customer_id = verify_token(credentials)
    customer = db.get(Customer, customer_id)
    if not customer or customer.email.lower() not in ADMIN_EMAILS:
        raise HTTPException(status_code=403, detail="Geen beheerderstoegang")
    return customer_id

# ── WebSocket machine verbindingen ────────────────────────────────────────────

class MachineConnection:
    def __init__(self, machine_id: str, ws: WebSocket):
        self.machine_id = machine_id
        self.ws = ws
        self.pending: dict[str, asyncio.Future] = {}
        self.local_ip: str | None = None
        self.local_port: int = 8000
        self.ssl: bool = True
        self.pairing_mode: bool = True
        self.pour_queue: asyncio.Queue | None = None

    async def send(self, msg: dict):
        await self.ws.send_json(msg)

    async def request(self, msg: dict, timeout: float = 30.0) -> dict:
        req_id = secrets.token_hex(8)
        msg["req_id"] = req_id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[req_id] = fut
        try:
            await self.ws.send_json(msg)
            return await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
        except asyncio.TimeoutError:
            self.pending.pop(req_id, None)
            raise HTTPException(status_code=504, detail="Machine reageert niet — probeer opnieuw")
        except Exception:
            self.pending.pop(req_id, None)
            raise HTTPException(status_code=503, detail="Verbinding met machine verbroken")

    def resolve(self, req_id: str, data: dict):
        if req_id in self.pending:
            self.pending[req_id].set_result(data)
            del self.pending[req_id]

connected_machines: dict[str, MachineConnection] = {}

# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(title="MIXMATE Cloud")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
async def startup():
    create_tables()
    scheduler = AsyncIOScheduler()
    scheduler.add_job(_check_overdue_payments, "cron", hour=8, minute=0)
    scheduler.start()

async def _check_overdue_payments():
    with Session(engine) as db:
        settings = _get_shop_settings(db)
        payment_days = settings.payment_days or 14
        cutoff = datetime.utcnow() - timedelta(days=payment_days)

        orders = db.exec(
            select(GlassOrder)
            .where(GlassOrder.payment_status == "openstaand")
            .where(GlassOrder.invoice_sent_at != None)
            .where(GlassOrder.invoice_sent_at <= cutoff)
            .where(GlassOrder.status != "geannuleerd")
        ).all()

        for order in orders:
            order.payment_status = "te_laat"
            # Herinnering sturen als dat nog niet gedaan is
            if not order.reminder_sent_at and order.customer_email:
                order.reminder_sent_at = datetime.utcnow()
                db.add(order)
                db.commit()
                await _send_payment_reminder(order, payment_days)
            else:
                db.add(order)
                db.commit()

async def _send_payment_reminder(order: GlassOrder, payment_days: int):
    due_date = (order.invoice_sent_at + timedelta(days=payment_days)).strftime("%-d %B %Y")
    content = f"""
      <div style="width:48px;height:48px;border-radius:50%;background:#fff8ee;text-align:center;line-height:48px;margin:0 0 20px;font-size:22px">⚠</div>
      <h1 style="margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;letter-spacing:-0.3px">Betalingsherinnering</h1>
      <p style="margin:0 0 28px;font-size:14px;color:#6e6e73">MIXMATE Glazenwinkel</p>

      <p style="margin:0 0 12px;font-size:15px;color:#1d1d1f">Beste {order.customer_name},</p>
      <p style="margin:0 0 24px;font-size:15px;color:#3a3a3c;line-height:1.6">
        Wij hebben geconstateerd dat onderstaande factuur nog niet is voldaan.
        Wij verzoeken u vriendelijk de betaling zo spoedig mogelijk te regelen.
      </p>

      <div style="background:#fff8ee;border-radius:10px;padding:18px 20px;margin:0 0 28px">
        <table width="100%" cellpadding="0" cellspacing="0">
          {"<tr><td style='font-size:13px;color:#6e6e73;padding:4px 0'>Factuurnummer</td><td style='font-size:14px;font-weight:600;color:#1d1d1f;text-align:right'>" + order.invoice_number + "</td></tr>" if order.invoice_number else ""}
          <tr><td style="font-size:13px;color:#6e6e73;padding:4px 0">Vervaldatum</td><td style="font-size:14px;font-weight:600;color:#ff3b30;text-align:right">{due_date}</td></tr>
          <tr><td style="font-size:13px;color:#6e6e73;padding:4px 0">Status</td><td style="font-size:14px;font-weight:600;color:#ff9500;text-align:right">Openstaand</td></tr>
        </table>
      </div>

      <p style="margin:0 0 24px;font-size:14px;color:#6e6e73;line-height:1.6">
        Heeft u de betaling al overgemaakt? Dan kunt u deze e-mail als niet verzonden beschouwen.
        Neem bij vragen contact met ons op via <a href="mailto:info@mixmate.nl" style="color:#007aff;text-decoration:none">info@mixmate.nl</a>.
      </p>

      <hr style="border:none;border-top:1px solid #f2f2f7;margin:24px 0">
      <p style="margin:0;font-size:14px;color:#6e6e73;line-height:1.6">Met vriendelijke groet,<br>
      <strong style="color:#1d1d1f">Het MIXMATE team</strong></p>
    """
    await _resend(
        to=order.customer_email,
        subject=f"Betalingsherinnering{' — ' + order.invoice_number if order.invoice_number else ''} — MIXMATE",
        html=_email_base(content),
    )
    _create_admin_if_needed()

def _create_admin_if_needed():
    """Maak een standaard admin-account aan als er nog geen klanten zijn."""
    with Session(engine) as db:
        if db.exec(select(Customer)).first():
            return
        admin_email = os.getenv("ADMIN_EMAIL", "")
        admin_pass  = os.getenv("ADMIN_PASSWORD", "")
        if admin_email and admin_pass:
            customer = Customer(
                email=admin_email,
                name="Admin",
                password_hash=hash_password(admin_pass),
                email_verified=True,
            )
            db.add(customer)
            db.commit()

# ── Machine WebSocket ─────────────────────────────────────────────────────────

@app.websocket("/ws/machine/{machine_id}")
async def machine_ws(machine_id: str, websocket: WebSocket, db: Session = Depends(get_session)):
    await websocket.accept()
    conn = MachineConnection(machine_id, websocket)
    connected_machines[machine_id] = conn

    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        import re as _re
        _sc = "".join(_re.findall(r"[A-Za-z0-9]", machine_id))[-4:].upper()
        machine = Machine(
            machine_id=machine_id,
            pair_code=str(secrets.randbelow(900000) + 100000),
            pair_code_expires=datetime.utcnow() + timedelta(hours=24),
            short_code=_sc,
        )
        db.add(machine)
        db.commit()
        db.refresh(machine)
    elif not machine.paired:
        # Ververs de koppelcode bij elke reconnect zolang niet gekoppeld
        machine.pair_code = str(secrets.randbelow(900000) + 100000)
        machine.pair_code_expires = datetime.utcnow() + timedelta(hours=24)
        db.add(machine)
        db.commit()
        db.refresh(machine)

    # Stuur koppelstatus — inclusief accountinfo als al gekoppeld
    pair_msg: dict = {"type": "pair_code", "code": machine.pair_code, "paired": machine.paired}
    if machine.paired and machine.customer_id:
        customer = db.get(Customer, machine.customer_id)
        if customer:
            pair_msg["account_name"]  = customer.name
            pair_msg["account_email"] = customer.email
    await websocket.send_json(pair_msg)

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "heartbeat":
                machine.last_seen = datetime.utcnow()
                if data.get("version"): machine.version = data["version"]
                if data.get("model"):   machine.model   = data["model"]
                if data.get("serial_number") and not machine.serial_number_confirmed:
                    import re as _re
                    machine.serial_number           = data["serial_number"]
                    machine.serial_number_confirmed = True
                    machine.short_code = "".join(_re.findall(r"[A-Za-z0-9]", data["serial_number"]))[-4:].upper()
                if data.get("local_ip"):     conn.local_ip     = data["local_ip"]
                if data.get("local_port"):   conn.local_port   = int(data["local_port"])
                if "ssl" in data:            conn.ssl          = bool(data["ssl"])
                if "pairing_mode" in data:   conn.pairing_mode = bool(data["pairing_mode"])
                if data.get("cocktail_machine_id"):
                    machine.linked_machine_id = data["cocktail_machine_id"]
                if data.get("cocktail_machine_version"):
                    machine.linked_machine_version = data["cocktail_machine_version"]
                if data.get("pump_count"):
                    machine.pump_count = int(data["pump_count"])
                db.add(machine)
                db.commit()
                ack: dict = {"type": "heartbeat_ack"}
                if machine.blocked:
                    # Herbereken openstaand bedrag voor de ack
                    _ack_total = 0.0
                    if machine.customer_id:
                        _mc = db.exec(select(MixcareInvoice).where(MixcareInvoice.customer_id == machine.customer_id).where(MixcareInvoice.status == "openstaand")).all()
                        _ack_total += sum(inv.amount for inv in _mc)
                        _cust = db.get(Customer, machine.customer_id)
                        if _cust:
                            _go = db.exec(select(GlassOrder).where(GlassOrder.customer_email == _cust.email).where(GlassOrder.payment_status == "openstaand").where(GlassOrder.status != "geannuleerd")).all()
                            for _o in _go:
                                _items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == _o.id)).all()
                                _ack_total += round(sum(i.price_excl * i.quantity for i in _items) * (1 + _o.btw_rate_snapshot / 100), 2)
                    ack["block"] = True
                    ack["blocked_by"] = machine.blocked_by
                    ack["reason"] = machine.blocked_reason
                    ack["amount"] = round(_ack_total, 2)
                await websocket.send_json(ack)

            elif msg_type == "request_maintenance_token":
                token = create_maintenance_token(machine_id)
                url   = f"{PORTAL_URL}/onderhoud/{token}"
                await websocket.send_json({
                    "type":          "maintenance_token",
                    "token":         token,
                    "url":           url,
                    "expires_hours": 8,
                })

            elif msg_type == "error_report":
                machine.last_error    = data.get("error", "")[:500]
                machine.last_error_at = datetime.utcnow()
                db.add(machine)
                db.commit()

            elif msg_type and msg_type.startswith("pour_"):
                if conn.pour_queue:
                    await conn.pour_queue.put(data)

            elif "req_id" in data:
                conn.resolve(data["req_id"], data)

    except WebSocketDisconnect:
        pass
    finally:
        connected_machines.pop(machine_id, None)

# ── Auth ──────────────────────────────────────────────────────────────────────

VERIFY_CODE_TTL_MIN = 30

def _hash_verify_code(code: str) -> str:
    return hashlib.sha256(f"verify:{code}".encode()).hexdigest()

async def _send_verification_email(customer: Customer, db: Session) -> None:
    """Maakt een nieuwe 6-cijferige code aan (vervangt de vorige) en mailt die."""
    code = f"{secrets.randbelow(1000000):06d}"
    customer.verify_code_hash = _hash_verify_code(code)
    customer.verify_expires = datetime.utcnow() + timedelta(minutes=VERIFY_CODE_TTL_MIN)
    db.add(customer)
    db.commit()
    if not RESEND_API_KEY:
        print(f"[VERIFY] geen RESEND_API_KEY; code voor {customer.email}: {code}", flush=True)
    verify_url = f"{PORTAL_URL}/login?mode=verifyemail&email={customer.email}&code={code}"
    body = (
        "<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
        "letter-spacing:-0.5px;'>Bevestig je e-mailadres</h2>"
        f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;line-height:1.6;'>"
        f"Hallo {customer.name or customer.email}, gebruik de onderstaande code om je account te activeren.</p>"
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
        " style='background:#f5f5f7;border-radius:16px;margin-bottom:24px;'><tr>"
        "<td style='padding:24px;text-align:center;'>"
        "<p style='margin:0 0 10px;font-size:11px;font-weight:700;color:#6e6e73;"
        "text-transform:uppercase;letter-spacing:1.5px;'>Verificatiecode</p>"
        f"<p style='margin:0 0 10px;font-size:40px;font-weight:800;letter-spacing:14px;"
        f"color:#1d1d1f;font-family:Courier New,Courier,monospace;'>{code}</p>"
        f"<p style='margin:0;font-size:12px;color:#aeaeb2;'>Geldig voor {VERIFY_CODE_TTL_MIN} minuten</p>"
        "</td></tr></table>"
        + _email_button(verify_url, "E-mailadres bevestigen →") +
        "<p style='margin:16px 0 0;font-size:13px;color:#aeaeb2;line-height:1.6;'>"
        "Heb je geen account aangemaakt? Dan kun je deze e-mail negeren.</p>"
    )
    await _resend(customer.email, "Bevestig je e-mailadres — MIXMATE", _email_html(body))

def _login_response(customer: Customer) -> dict:
    return {
        "token": create_token(customer.id),
        "name": customer.name,
        "email": customer.email,
        "must_change_password": customer.must_change_password,
        "is_admin": customer.email in ADMIN_EMAILS,
    }

# ── Tweestapsverificatie (2FA) ────────────────────────────────────────────────
# Na een correct wachtwoord geeft de server nooit direct een sessietoken, maar een kort
# geldig "challenge"- of "setup"-token (claim "tfa", geen "sub" → werkt niet als sessie).
# Methode "totp": RFC 6238 (SHA-1, 6 cijfers, 30 s) — compatibel met Microsoft Authenticator.
# Methode "email": 6-cijferige code per mail.

TWOFA_TTL_MIN = 10

def _tfa_token(customer_id: int, kind: str, minutes: int = TWOFA_TTL_MIN, **extra) -> str:
    payload = {"tfa": kind, "cid": customer_id, "exp": datetime.utcnow() + timedelta(minutes=minutes), **extra}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def _tfa_decode(token: str, kind: str) -> dict:
    try:
        payload = jwt.decode(token or "", JWT_SECRET, algorithms=["HS256"])
        if payload.get("tfa") != kind:
            raise ValueError("verkeerd tokentype")
        return payload
    except Exception:
        raise HTTPException(status_code=401, detail="Sessie verlopen — log opnieuw in")

def _totp_code(secret: str, step: int) -> str:
    import struct
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    return f"{(struct.unpack('>I', mac[o:o + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"

def _totp_match(secret: str, code: str, last_step: int = 0) -> Optional[int]:
    """Geeft de gebruikte tijdstap terug als de code klopt (±30 s afwijking toegestaan en nog niet gebruikt)."""
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return None
    now = int(time.time() // 30)
    for step in (now - 1, now, now + 1):
        if step > last_step and hmac.compare_digest(_totp_code(secret, step), code):
            return step
    return None

def _hash_twofa_code(code: str) -> str:
    return hashlib.sha256(f"2fa:{code}".encode()).hexdigest()

async def _send_twofa_email(customer: Customer, db: Session) -> None:
    code = f"{secrets.randbelow(1000000):06d}"
    customer.twofa_code_hash = _hash_twofa_code(code)
    customer.twofa_code_expires = datetime.utcnow() + timedelta(minutes=TWOFA_TTL_MIN)
    db.add(customer)
    db.commit()
    if not RESEND_API_KEY:
        print(f"[2FA] geen RESEND_API_KEY; code voor {customer.email}: {code}", flush=True)
    body = (
        "<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
        "letter-spacing:-0.5px;'>Je inlogcode</h2>"
        f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;line-height:1.6;'>"
        f"Hallo {customer.name or customer.email}, gebruik deze code om in te loggen bij het MIXMATE-portaal.</p>"
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
        " style='background:#f5f5f7;border-radius:16px;margin-bottom:24px;'><tr>"
        "<td style='padding:24px;text-align:center;'>"
        f"<p style='margin:0 0 10px;font-size:40px;font-weight:800;letter-spacing:14px;"
        f"color:#1d1d1f;font-family:Courier New,Courier,monospace;'>{code}</p>"
        f"<p style='margin:0;font-size:12px;color:#aeaeb2;'>Geldig voor {TWOFA_TTL_MIN} minuten</p>"
        "</td></tr></table>"
        "<p style='margin:16px 0 0;font-size:13px;color:#aeaeb2;line-height:1.6;'>"
        "Was jij dit niet? Wijzig dan direct je wachtwoord en geef deze code aan niemand.</p>"
    )
    await _resend(customer.email, "Je inlogcode — MIXMATE", _email_html(body))

def _challenge_response(customer: Customer) -> dict:
    return {
        "twofa_required": True,
        "method": customer.twofa_method,
        "challenge": _tfa_token(customer.id, "challenge"),
    }

async def _auth_gate(customer: Customer, db: Session) -> dict:
    """Wachtwoord (of resetcode) is geaccepteerd: bepaal of er nog een tweede stap nodig is."""
    if customer.twofa_method == "totp" and customer.twofa_secret:
        return _challenge_response(customer)
    if customer.twofa_method == "email":
        # Medewerkers die nog een mailcode gebruiken, bevestigen die eerst en stellen daarna de app in
        if not _rate_limited(f"2fa-mail:{customer.id}", 5):
            await _send_twofa_email(customer, db)
        return _challenge_response(customer)
    return _setup_response(customer)

def _setup_response(customer: Customer) -> dict:
    return {"twofa_setup_required": True, "setup_token": _tfa_token(customer.id, "setup", 15),
            "email": customer.email, "app_required": _is_staff(customer)}

def _finish_login(customer: Customer, db: Session) -> dict:
    customer.last_login = datetime.utcnow()
    db.add(customer)
    db.commit()
    return _login_response(customer)

def _twofa_try_limit(customer_id: int) -> None:
    if _rate_limited(f"2fa-try:{customer_id}", 8, 900):
        raise HTTPException(status_code=429, detail="Te veel pogingen, probeer het over een kwartier opnieuw")

@app.post("/api/auth/2fa/setup")
def twofa_setup(body: dict, db: Session = Depends(get_session)):
    """Eerste keer: toont geheim + QR voor de authenticator-app."""
    cid = _tfa_decode(body.get("setup_token"), "setup")["cid"]
    customer = db.get(Customer, cid)
    if not customer:
        raise HTTPException(status_code=401, detail="Sessie verlopen — log opnieuw in")
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    from urllib.parse import quote
    uri = (f"otpauth://totp/{quote('MIXMATE')}:{quote(customer.email)}"
           f"?secret={secret}&issuer=MIXMATE&algorithm=SHA1&digits=6&period=30")
    import segno
    qr = segno.make(uri, error="m").svg_data_uri(scale=6, border=2)
    return {
        "secret": secret,
        "manual_key": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)),
        "otpauth": uri,
        "qr": qr,
        "enroll_token": _tfa_token(cid, "enroll", 15, secret=secret),
    }

@app.post("/api/auth/2fa/enable")
def twofa_enable(body: dict, db: Session = Depends(get_session)):
    payload = _tfa_decode(body.get("enroll_token"), "enroll")
    customer = db.get(Customer, payload["cid"])
    if not customer:
        raise HTTPException(status_code=401, detail="Sessie verlopen — log opnieuw in")
    _twofa_try_limit(customer.id)
    step = _totp_match(payload["secret"], body.get("code"))
    if step is None:
        raise HTTPException(status_code=400, detail="Code klopt niet. Controleer de code in je app (en de tijd op je telefoon).")
    customer.twofa_method = "totp"
    customer.twofa_secret = payload["secret"]
    customer.twofa_last_step = step
    customer.twofa_code_hash = None
    customer.twofa_code_expires = None
    return _finish_login(customer, db)

@app.post("/api/auth/2fa/use-email")
async def twofa_use_email(body: dict, db: Session = Depends(get_session)):
    """Overslaan: 2FA via e-mailcode. Pas ingelogd zodra de eerste code is ingevoerd."""
    cid = _tfa_decode(body.get("setup_token"), "setup")["cid"]
    customer = db.get(Customer, cid)
    if not customer:
        raise HTTPException(status_code=401, detail="Sessie verlopen — log opnieuw in")
    if _is_staff(customer):
        raise HTTPException(status_code=403, detail="Voor medewerkers is een authenticator-app verplicht")
    customer.twofa_method = "email"
    customer.twofa_secret = None
    customer.twofa_last_step = 0
    db.add(customer)
    db.commit()
    return await _auth_gate(customer, db)

@app.post("/api/auth/2fa/verify")
def twofa_verify(body: dict, db: Session = Depends(get_session)):
    cid = _tfa_decode(body.get("challenge"), "challenge")["cid"]
    customer = db.get(Customer, cid)
    if not customer:
        raise HTTPException(status_code=401, detail="Sessie verlopen — log opnieuw in")
    _twofa_try_limit(cid)
    code = re.sub(r"\s", "", body.get("code") or "")
    if customer.twofa_method == "totp" and customer.twofa_secret:
        step = _totp_match(customer.twofa_secret, code, customer.twofa_last_step)
        if step is None:
            raise HTTPException(status_code=400, detail="Ongeldige of al gebruikte code")
        customer.twofa_last_step = step
    elif customer.twofa_method == "email":
        if (not customer.twofa_code_hash or not customer.twofa_code_expires
                or datetime.utcnow() > customer.twofa_code_expires
                or not hmac.compare_digest(customer.twofa_code_hash, _hash_twofa_code(code))):
            raise HTTPException(status_code=400, detail="Ongeldige of verlopen code")
        customer.twofa_code_hash = None
        customer.twofa_code_expires = None
        if _is_staff(customer):          # voor medewerkers is de authenticator-app verplicht
            db.add(customer)
            db.commit()
            return _setup_response(customer)
    else:
        raise HTTPException(status_code=401, detail="Sessie verlopen — log opnieuw in")
    return _finish_login(customer, db)

@app.post("/api/auth/2fa/resend")
async def twofa_resend(body: dict, db: Session = Depends(get_session)):
    cid = _tfa_decode(body.get("challenge"), "challenge")["cid"]
    customer = db.get(Customer, cid)
    if not customer or customer.twofa_method != "email":
        raise HTTPException(status_code=400, detail="Niet beschikbaar")
    if _rate_limited(f"2fa-mail:{cid}", 5):
        raise HTTPException(status_code=429, detail="Probeer het later opnieuw")
    await _send_twofa_email(customer, db)
    return {"ok": True}

@app.get("/api/account/2fa")
def account_twofa_status(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    c = db.get(Customer, customer_id)
    return {"method": c.twofa_method or ""}

@app.post("/api/account/2fa/begin")
def account_twofa_begin(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Methode wijzigen vanuit Account: wachtwoord (en bij een app ook de huidige code) opnieuw bevestigen."""
    c = db.get(Customer, customer_id)
    _twofa_try_limit(customer_id)
    if not verify_password(body.get("password") or "", c.password_hash):
        raise HTTPException(status_code=401, detail="Wachtwoord klopt niet")
    if c.twofa_method == "totp" and c.twofa_secret:
        if _totp_match(c.twofa_secret, body.get("code"), c.twofa_last_step) is None:
            raise HTTPException(status_code=400, detail="Vul ook de huidige code uit je authenticator-app in")
    return {"setup_token": _tfa_token(customer_id, "setup", 15)}

@app.post("/api/admin/customers/{cid}/reset-2fa")
def admin_reset_twofa(cid: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Telefoon kwijt: wist de 2FA-instelling; bij de volgende login moet de klant opnieuw kiezen."""
    customer = db.get(Customer, cid)
    if not customer:
        raise HTTPException(status_code=404, detail="Klant niet gevonden")
    customer.twofa_method = ""
    customer.twofa_secret = None
    customer.twofa_last_step = 0
    customer.twofa_code_hash = None
    customer.twofa_code_expires = None
    db.add(customer)
    db.commit()
    return {"ok": True}

@app.post("/api/auth/login")
async def login(body: dict, db: Session = Depends(get_session)):
    email    = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""

    customer = db.exec(select(Customer).where(Customer.email == email)).first()
    if not customer or not verify_password(password, customer.password_hash):
        raise HTTPException(status_code=401, detail="Onjuist e-mailadres of wachtwoord")

    if not customer.email_verified:
        # Wachtwoord klopt, maar het adres is nog niet bevestigd: stuur (beperkt) een nieuwe code
        if not _rate_limited(f"verify-mail:{email}", 3):
            await _send_verification_email(customer, db)
        raise HTTPException(status_code=403, detail="E-mailadres nog niet geverifieerd. We hebben een code gestuurd.")

    return await _auth_gate(customer, db)

@app.post("/api/auth/register")
async def register(body: dict, request: Request, db: Session = Depends(get_session)):
    email    = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    name     = (body.get("name") or "").strip()
    if not email or not password or not name:
        raise HTTPException(status_code=400, detail="Naam, e-mail en wachtwoord zijn verplicht")
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Wachtwoord moet minimaal 8 tekens zijn")
    if db.exec(select(Customer).where(Customer.email == email)).first():
        raise HTTPException(status_code=409, detail="Dit e-mailadres is al in gebruik")
    if _rate_limited(f"register-ip:{_client_ip(request)}", 10):
        raise HTTPException(status_code=429, detail="Probeer het later opnieuw")
    customer = Customer(email=email, name=name, password_hash=hash_password(password), email_verified=False)
    db.add(customer)
    db.commit()
    db.refresh(customer)
    await _send_verification_email(customer, db)
    return {"verification_required": True, "email": customer.email}

@app.post("/api/auth/verify-email")
async def verify_email(body: dict, db: Session = Depends(get_session)):
    email = (body.get("email") or "").strip().lower()
    code  = (body.get("code") or "").strip()
    if _rate_limited(f"verify-try:{email}", 10):
        raise HTTPException(status_code=429, detail="Te veel pogingen, probeer het later opnieuw")
    customer = db.exec(select(Customer).where(Customer.email == email)).first()
    if (not customer or not customer.verify_code_hash or not customer.verify_expires
            or datetime.utcnow() > customer.verify_expires
            or not hmac.compare_digest(customer.verify_code_hash, _hash_verify_code(code))):
        raise HTTPException(status_code=400, detail="Ongeldige of verlopen code")
    customer.email_verified = True
    customer.verify_code_hash = None
    customer.verify_expires = None
    db.add(customer)
    db.commit()
    if _is_staff(customer) and not customer.academy_welcomed_at:
        await _send_academy_mails(customer, db)     # nieuwe medewerker: welkom + cursus klaar
    return await _auth_gate(customer, db)

@app.post("/api/auth/resend-verification")
async def resend_verification(body: dict, request: Request, db: Session = Depends(get_session)):
    email = (body.get("email") or "").strip().lower()
    if _rate_limited(f"resend-ip:{_client_ip(request)}", 10) or _rate_limited(f"verify-mail:{email}", 3):
        raise HTTPException(status_code=429, detail="Probeer het later opnieuw")
    customer = db.exec(select(Customer).where(Customer.email == email)).first()
    if customer and not customer.email_verified:
        await _send_verification_email(customer, db)
    return {"ok": True}   # altijd hetzelfde antwoord: geen bevestiging of een adres bestaat

@app.post("/api/auth/set-password")
def set_password(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Wachtwoord instellen zonder huidig wachtwoord — alleen toegestaan als must_change_password=True."""
    new_pass = body.get("new_password") or ""
    if len(new_pass) < 8:
        raise HTTPException(status_code=400, detail="Wachtwoord moet minimaal 8 tekens zijn")
    customer = db.get(Customer, customer_id)
    if not customer.must_change_password:
        raise HTTPException(status_code=403, detail="Gebruik /api/auth/change-password")
    customer.password_hash = hash_password(new_pass)
    customer.must_change_password = False
    db.add(customer)
    db.commit()
    return {"ok": True}

@app.post("/api/auth/change-password")
def change_password(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    current  = body.get("current_password") or ""
    new_pass = body.get("new_password") or ""
    if len(new_pass) < 8:
        raise HTTPException(status_code=400, detail="Wachtwoord moet minimaal 8 tekens zijn")
    customer = db.get(Customer, customer_id)
    if not verify_password(current, customer.password_hash):
        raise HTTPException(status_code=401, detail="Huidig wachtwoord klopt niet")
    customer.password_hash = hash_password(new_pass)
    customer.must_change_password = False
    db.add(customer)
    db.commit()
    return {"ok": True}

# ── Account ───────────────────────────────────────────────────────────────────

@app.get("/api/account/me")
def account_me(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    c = db.get(Customer, customer_id)
    return {
        "name": c.name, "email": c.email,
        "newsletter_subscribed": c.newsletter_subscribed,
        "company": c.company or "", "phone": c.phone or "",
        "address_line1": c.address_line1 or "", "postal_code": c.postal_code or "",
        "city": c.city or "", "country": c.country or "Nederland",
    }

@app.patch("/api/account/profile")
def update_profile(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    c = db.get(Customer, customer_id)
    for k in ("company", "phone", "address_line1", "postal_code", "city", "country"):
        if k in body:
            setattr(c, k, body[k])
    db.add(c); db.commit(); db.refresh(c)
    return {"ok": True}

@app.patch("/api/account/newsletter")
def toggle_newsletter(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    customer = db.get(Customer, customer_id)
    customer.newsletter_subscribed = bool(body.get("subscribed"))
    db.add(customer)
    db.commit()
    return {"newsletter_subscribed": customer.newsletter_subscribed}

# ── Wachtwoord vergeten via machine ──────────────────────────────────────────

# { customer_id: {"code": "123456", "expires": datetime} }
_password_reset_codes: dict[int, dict] = {}

RESEND_API_KEY  = os.getenv("RESEND_API_KEY", "")
PORTAL_URL      = os.getenv("PORTAL_URL", "https://mixmate-cloud-production.up.railway.app")
FROM_EMAIL      = "noreply@mixmate.nl"

def _email_html(body: str) -> str:
    """Gedeelde e-mail wrapper met MIXMATE branding, mobiel-vriendelijk."""
    return (
        "<!DOCTYPE html><html lang='nl'><head>"
        "<meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta name='color-scheme' content='light'>"
        "</head>"
        "<body style='margin:0;padding:0;background:#f5f5f7;"
        "font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif;"
        "-webkit-font-smoothing:antialiased;'>"
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
        " style='background:#f5f5f7;padding:32px 16px;'>"
        "<tr><td align='center'>"
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
        " style='max-width:540px;'>"
        # Logo
        "<tr><td style='padding:0 0 20px 2px;'>"
        "<table cellpadding='0' cellspacing='0' role='presentation'><tr>"
        "<td style='background:#1d1d1f;border-radius:10px;width:36px;height:36px;"
        "text-align:center;vertical-align:middle;'>"
        "<span style='color:#fff;font-size:16px;font-weight:800;line-height:36px;"
        "display:block;letter-spacing:-0.5px;'>M</span></td>"
        "<td style='padding-left:10px;vertical-align:middle;'>"
        "<span style='font-size:17px;font-weight:700;color:#1d1d1f;"
        "letter-spacing:-0.4px;'>MIXMATE</span></td>"
        "</tr></table>"
        "</td></tr>"
        # Card
        "<tr><td style='background:#ffffff;border-radius:20px;padding:32px 28px;"
        "box-shadow:0 2px 8px rgba(0,0,0,0.07);'>"
        + body +
        "</td></tr>"
        # Footer
        "<tr><td style='padding:20px 4px 0;text-align:center;'>"
        "<p style='margin:0;font-size:12px;color:#aeaeb2;line-height:1.6;'>"
        "MIXMATE &nbsp;&middot;&nbsp; "
        "<a href='https://portaal.mixmate.nl' style='color:#aeaeb2;text-decoration:none;'>"
        "portaal.mixmate.nl</a></p>"
        "</td></tr>"
        "</table>"
        "</td></tr></table>"
        "</body></html>"
    )

def _email_button(url: str, label: str) -> str:
    return (
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
        " style='margin:20px 0;'><tr><td>"
        f"<a href='{url}' style='display:inline-block;background:#1d1d1f;color:#ffffff;"
        "text-decoration:none;border-radius:12px;padding:14px 26px;"
        "font-size:15px;font-weight:600;letter-spacing:-0.2px;'>"
        f"{label}</a>"
        "</td></tr></table>"
    )

def _email_info_row(label: str, value: str, last: bool = False) -> str:
    border = "" if last else "border-bottom:1px solid #f2f2f7;"
    return (
        f"<tr>"
        f"<td style='padding:10px 0;{border}font-size:13px;color:#6e6e73;"
        f"width:130px;vertical-align:top;'>{label}</td>"
        f"<td style='padding:10px 0;{border}font-size:13px;color:#1d1d1f;"
        f"font-weight:600;vertical-align:top;'>{value}</td>"
        f"</tr>"
    )

async def _resend(to: str | list, subject: str, html: str, reply_to: str = "", attachments: list | None = None) -> bool:
    if not RESEND_API_KEY:
        return False
    payload: dict = {"from": FROM_EMAIL, "to": to if isinstance(to, list) else [to], "subject": subject, "html": html}
    if reply_to:
        payload["reply_to"] = reply_to
    if attachments:
        payload["attachments"] = attachments
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"},
                json=payload,
                timeout=10,
            )
            if r.status_code >= 400:
                print(f"[RESEND ERROR] status={r.status_code} to={to} body={r.text[:300]}", flush=True)
                return False
            return True
    except Exception as exc:
        print(f"[RESEND EXCEPTION] to={to} subject={subject!r}: {exc}", flush=True)
        return False

async def _send_reset_email(to_email: str, to_name: str, code: str):
    reset_url = f"{PORTAL_URL}/login?mode=reset&email={to_email}&code={code}"
    body = (
        "<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
        "letter-spacing:-0.5px;'>Wachtwoord herstellen</h2>"
        f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;line-height:1.6;'>"
        f"Hallo {to_name}, gebruik de onderstaande code om je wachtwoord in te stellen.</p>"
        # Code box
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
        " style='background:#f5f5f7;border-radius:16px;margin-bottom:24px;'><tr>"
        "<td style='padding:24px;text-align:center;'>"
        "<p style='margin:0 0 10px;font-size:11px;font-weight:700;color:#6e6e73;"
        "text-transform:uppercase;letter-spacing:1.5px;'>Verificatiecode</p>"
        f"<p style='margin:0 0 10px;font-size:40px;font-weight:800;letter-spacing:14px;"
        f"color:#1d1d1f;font-family:Courier New,Courier,monospace;'>{code}</p>"
        "<p style='margin:0;font-size:12px;color:#aeaeb2;'>Geldig voor 10 minuten</p>"
        "</td></tr></table>"
        + _email_button(reset_url, "Wachtwoord instellen →") +
        "<p style='margin:16px 0 0;font-size:13px;color:#aeaeb2;line-height:1.6;'>"
        "Heb je dit niet aangevraagd? Dan kun je deze e-mail negeren.</p>"
    )
    await _resend(to_email, "Wachtwoord herstellen — MIXMATE", _email_html(body))

@app.post("/api/auth/forgot-password")
async def forgot_password(body: dict, db: Session = Depends(get_session)):
    email = (body.get("email") or "").strip().lower()
    customer = db.exec(select(Customer).where(Customer.email == email)).first()
    # Altijd 200 teruggeven zodat je niet kunt raden welke e-mails bestaan
    if not customer:
        return {"ok": True}

    code = str(secrets.randbelow(900000) + 100000)
    _password_reset_codes[customer.id] = {
        "code": code,
        "expires": datetime.utcnow() + timedelta(minutes=10),
    }

    # Stuur code naar machine als die online is
    machine = db.exec(select(Machine).where(Machine.customer_id == customer.id, Machine.paired == True)).first()
    if machine:
        conn = connected_machines.get(machine.machine_id)
        if conn:
            await conn.send({"type": "reset_code", "code": code, "email": email})

    # Stuur altijd een e-mail
    await _send_reset_email(email, customer.name or email, code)
    return {"ok": True}


@app.post("/api/auth/reset-password")
async def reset_password(body: dict, db: Session = Depends(get_session)):
    email    = (body.get("email") or "").strip().lower()
    code     = (body.get("code") or "").strip()
    new_pass = body.get("password") or ""

    customer = db.exec(select(Customer).where(Customer.email == email)).first()
    if not customer:
        raise HTTPException(status_code=400, detail="Onbekend e-mailadres")

    entry = _password_reset_codes.get(customer.id)
    if not entry or entry["code"] != code or datetime.utcnow() > entry["expires"]:
        raise HTTPException(status_code=400, detail="Ongeldige of verlopen code")

    if len(new_pass) < 8:
        raise HTTPException(status_code=400, detail="Wachtwoord moet minimaal 8 tekens zijn")

    customer.password_hash = hash_password(new_pass)
    customer.email_verified = True   # de resetcode kwam per e-mail aan: mailbezit is bewezen
    db.add(customer)
    db.commit()
    _password_reset_codes.pop(customer.id, None)
    return await _auth_gate(customer, db)


def _ticket_dict(t: SupportTicket) -> dict:
    return {
        "id":               t.id,
        "ticket_type":      t.ticket_type,
        "machine_name":     t.machine_name,
        "machine_serial":   t.machine_serial,
        "category":         t.category,
        "urgency":          t.urgency,
        "description":      t.description,
        "preferred_date":   t.preferred_date,
        "preferred_time":   t.preferred_time,
        "status":           t.status,
        "appointment_at":   t.appointment_at.isoformat() if t.appointment_at else None,
        "appointment_note": t.appointment_note,
        "created_at":       t.created_at.isoformat(),
    }

@app.post("/api/support")
async def submit_support(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    ticket_type = body.get("ticket_type", "service")
    ticket = SupportTicket(
        customer_id    = customer_id,
        ticket_type    = ticket_type,
        machine_name   = body.get("machine_name",   ""),
        machine_serial = body.get("machine_id",     ""),
        category       = body.get("category",       ""),
        urgency        = body.get("urgency",         ""),
        description    = body.get("description",     ""),
        preferred_date = body.get("preferred_date",  ""),
        preferred_time = body.get("preferred_time",  ""),
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    customer_name  = body.get("customer_name",  "")
    customer_email = body.get("customer_email", "")

    if ticket_type == "offerte":
        subject = f"Nieuwe offerte-aanvraag #{ticket.id}"
        email_body = (
            f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
            f"letter-spacing:-0.5px;'>Nieuwe offerte-aanvraag</h2>"
            f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;'>Aanvraag #{ticket.id} via portaal.mixmate.nl</p>"
            "<table width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;margin-bottom:20px;'>"
            + _email_info_row("Klant", f"{customer_name} &lt;{customer_email}&gt;")
            + _email_info_row("Omschrijving", body.get("description", "").replace("\n", "<br>"), last=True)
            + "</table>"
            + _email_button("https://portaal.mixmate.nl/admin?tab=Offertes", "Bekijk in portaal →")
        )
    else:
        subject = f"Nieuwe servicemelding #{ticket.id}"
        voorkeur = f"{body.get('preferred_date', '')} – {body.get('preferred_time', '')}"
        email_body = (
            f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
            f"letter-spacing:-0.5px;'>Nieuwe servicemelding</h2>"
            f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;'>Melding #{ticket.id} via portaal.mixmate.nl</p>"
            "<table width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;margin-bottom:20px;'>"
            + _email_info_row("Klant",   f"{customer_name} &lt;{customer_email}&gt;")
            + _email_info_row("Machine", f"{body.get('machine_name', '')} &mdash; {body.get('machine_id', '')}")
            + _email_info_row("Urgentie", body.get("urgency", ""))
            + _email_info_row("Voorkeur", voorkeur, last=True)
            + "</table>"
            + f"<div style='background:#f5f5f7;border-radius:14px;padding:18px;margin-bottom:20px;'>"
            + f"<p style='margin:0 0 8px;font-size:11px;font-weight:700;color:#6e6e73;"
            + f"text-transform:uppercase;letter-spacing:1px;'>Omschrijving</p>"
            + f"<p style='margin:0;font-size:14px;color:#1d1d1f;line-height:1.6;"
            + f"white-space:pre-wrap;'>{body.get('description', '')}</p>"
            + "</div>"
            + _email_button("https://portaal.mixmate.nl/admin?tab=Meldingen", "Bekijk in portaal →")
        )

    await _resend("info@mixmate.nl", subject, _email_html(email_body), reply_to=customer_email)
    return {"ok": True, "ticket_id": ticket.id}

@app.post("/api/support/factuur")
async def contact_factuur(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Stuur een factuurvraag naar facturatie@mixmate.nl."""
    name    = body.get("name", "")
    email   = body.get("email", "")
    subject = body.get("subject", "Vraag over factuur")
    message = body.get("message", "")
    await _resend(
        to=["facturatie@mixmate.nl"],
        subject=f"Factuurvraag: {subject}",
        html=_email_html(
            f"<p><strong>Van:</strong> {name} &lt;{email}&gt;</p>"
            f"<p><strong>Onderwerp:</strong> {subject}</p>"
            f"<p><strong>Bericht:</strong><br>{message.replace(chr(10), '<br>')}</p>"
        ),
    )
    return {"ok": True}

@app.get("/api/support/tickets")
def list_tickets(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    tickets = db.exec(
        select(SupportTicket)
        .where(SupportTicket.customer_id == customer_id, SupportTicket.ticket_type == "service")
        .order_by(SupportTicket.created_at.desc())
    ).all()
    return [_ticket_dict(t) for t in tickets]

@app.patch("/api/support/tickets/{ticket_id}/resolve")
def resolve_ticket(ticket_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket or ticket.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="Ticket niet gevonden")
    if ticket.status == "opgelost":
        return _ticket_dict(ticket)
    ticket.status = "opgelost"
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return _ticket_dict(ticket)

@app.get("/api/support/tickets/{ticket_id}/responses")
def get_responses(ticket_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket or ticket.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="Ticket niet gevonden")
    responses = db.exec(select(TicketResponse).where(TicketResponse.ticket_id == ticket_id).order_by(TicketResponse.created_at)).all()
    return [{"id": r.id, "author_name": r.author_name, "message": r.message, "is_admin": r.is_admin, "created_at": r.created_at.isoformat()} for r in responses]

# ── Admin endpoints (vereist ingelogd admin-account) ─────────────────────────

@app.get("/api/admin/me")
def admin_me(customer_id: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Check of de ingelogde gebruiker admin is."""
    customer = db.get(Customer, customer_id)
    return {"is_admin": True, "name": customer.name, "email": customer.email, "id": customer.id}


def _version_tuple(v: str):
    import re
    parts = re.findall(r"\d+", v or "0")
    return tuple(int(x) for x in parts[:3]) if parts else (0,)


_cached_latest_version: dict = {"version": "", "fetched_at": None}

def _get_latest_mixmate_version() -> str:
    """Haal de nieuwste versie op uit GitHub (gecached per uur)."""
    import urllib.request, json as _json
    from datetime import datetime, timedelta
    cache = _cached_latest_version
    if cache["fetched_at"] and datetime.utcnow() - cache["fetched_at"] < timedelta(hours=1):
        return cache["version"]
    try:
        url = "https://raw.githubusercontent.com/mixmatenl/mixmate/main/frontend/package.json"
        with urllib.request.urlopen(url, timeout=5) as r:
            data = _json.loads(r.read())
            ver = data.get("version", "")
            cache["version"] = ver
            cache["fetched_at"] = datetime.utcnow()
            return ver
    except Exception:
        return cache.get("version", "")


@app.get("/api/admin/dashboard")
def admin_dashboard(_: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    all_machines = db.exec(select(Machine)).all()
    now = datetime.utcnow()

    # Bepaal "huidige" versie = nieuwste op GitHub (of als fallback: hoogste geziene versie)
    github_version = _get_latest_mixmate_version()
    versions = [m.version for m in all_machines if m.version]
    local_max = max(versions, key=_version_tuple) if versions else ""
    current_version = github_version if github_version else local_max
    if local_max and _version_tuple(local_max) > _version_tuple(current_version):
        current_version = local_max

    offline, errors, outdated = [], [], []

    for m in all_machines:
        online = m.machine_id in connected_machines
        short = m.short_code or m.machine_id[-4:].upper()
        base = {
            "machine_id": m.machine_id,
            "short_code": short,
            "name": m.name,
            "version": m.version,
            "serial_number": m.serial_number,
            "paired": m.paired,
            "online": online,
            "last_seen": m.last_seen.isoformat() if m.last_seen else None,
        }

        # Offline = ooit gezien maar nu niet online, of nooit gezien
        if not online:
            last_seen_ago = None
            if m.last_seen:
                delta = now - m.last_seen
                last_seen_ago = int(delta.total_seconds())
            offline.append({**base, "last_seen_seconds_ago": last_seen_ago})

        # Storing
        if m.last_error:
            error_age = int((now - m.last_error_at).total_seconds()) if m.last_error_at else None
            errors.append({
                **base,
                "last_error": m.last_error,
                "last_error_at": m.last_error_at.isoformat() if m.last_error_at else None,
                "error_age_seconds": error_age,
            })

        # Verouderd
        if m.version and current_version and _version_tuple(m.version) < _version_tuple(current_version):
            outdated.append({
                **base,
                "current_version": current_version,
            })

    # Recente bestellingen (webshop glazen)
    recent_orders = db.exec(
        select(GlassOrder).order_by(GlassOrder.created_at.desc()).limit(20)
    ).all()
    orders = []
    for o in recent_orders:
        items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == o.id)).all()
        orders.append({
            "id": o.id,
            "customer_name": o.customer_name,
            "customer_company": o.customer_company,
            "status": o.status,
            "payment_status": o.payment_status,
            "created_at": o.created_at.isoformat(),
            "item_count": sum(i.quantity for i in items),
            "total_excl": round(sum(i.price_excl * i.quantity for i in items), 2),
        })

    # Koppelstatus
    paired_machines = [m for m in all_machines if m.paired]
    unpaired_machines = [m for m in all_machines if not m.paired]
    coupling = {
        "paired": [{"machine_id": m.machine_id, "short_code": m.short_code or m.machine_id[-4:].upper(), "name": m.name, "online": m.machine_id in connected_machines} for m in paired_machines],
        "unpaired": [{"machine_id": m.machine_id, "short_code": m.short_code or m.machine_id[-4:].upper(), "name": m.name, "pair_code": m.pair_code, "online": m.machine_id in connected_machines} for m in unpaired_machines],
    }

    # Lang offline (>7 dagen)
    cutoff_long = now - timedelta(days=7)
    long_offline = []
    for m in all_machines:
        if m.machine_id not in connected_machines and m.last_seen and m.last_seen < cutoff_long:
            delta = int((now - m.last_seen).total_seconds())
            long_offline.append({
                "machine_id": m.machine_id,
                "short_code": m.short_code or m.machine_id[-4:].upper(),
                "name": m.name,
                "version": m.version,
                "last_seen": m.last_seen.isoformat(),
                "last_seen_seconds_ago": delta,
            })
    long_offline.sort(key=lambda x: x["last_seen_seconds_ago"], reverse=True)

    # Open servicetickets
    open_tickets = db.exec(
        select(SupportTicket)
        .where(SupportTicket.status.in_(["open", "ingepland", "in_behandeling"]))
        .where(SupportTicket.ticket_type == "service")
        .order_by(SupportTicket.created_at.desc())
        .limit(20)
    ).all()
    tickets = [{
        "id": t.id,
        "machine_name": t.machine_name,
        "category": t.category,
        "urgency": t.urgency,
        "status": t.status,
        "created_at": t.created_at.isoformat(),
    } for t in open_tickets]

    # Klantactiviteit (recent ingelogd)
    active_customers = db.exec(
        select(Customer)
        .where(Customer.last_login.is_not(None))
        .order_by(Customer.last_login.desc())
        .limit(15)
    ).all()
    customer_activity = [{
        "id": c.id,
        "name": c.name,
        "email": c.email,
        "last_login": c.last_login.isoformat() if c.last_login else None,
        "last_login_seconds_ago": int((now - c.last_login).total_seconds()) if c.last_login else None,
    } for c in active_customers]

    return {
        "current_version": current_version,
        "offline": offline,
        "errors": errors,
        "outdated": outdated,
        "orders": orders,
        "coupling": coupling,
        "long_offline": long_offline,
        "tickets": tickets,
        "customer_activity": customer_activity,
        "counts": {
            "total_machines": len(all_machines),
            "online_machines": sum(1 for m in all_machines if m.machine_id in connected_machines),
            "offline_machines": len(offline),
            "error_machines": len(errors),
            "outdated_machines": len(outdated),
            "new_orders": sum(1 for o in recent_orders if o.status == "nieuw"),
            "paired_machines": len(paired_machines),
            "unpaired_machines": len(unpaired_machines),
            "long_offline_machines": len(long_offline),
            "open_tickets": len(open_tickets),
        },
    }

@app.get("/api/admin/customers")
def admin_search_customers(q: str = "", customer_id: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    query = select(Customer)
    if q:
        like = f"%{q}%"
        query = query.where((Customer.name.ilike(like)) | (Customer.email.ilike(like)))
    customers = db.exec(query.order_by(Customer.name).limit(50)).all()
    result = []
    for c in customers:
        machines = db.exec(select(Machine).where(Machine.customer_id == c.id)).all()
        result.append({
            "id": c.id, "name": c.name, "email": c.email,
            "newsletter_subscribed": c.newsletter_subscribed,
            "machine_count": len(machines),
            "machines": [{**_machine_dict(m), "online": m.machine_id in connected_machines} for m in machines],
        })
    return result

@app.patch("/api/admin/customers/{cid}")
def admin_update_customer(cid: int, body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    customer = db.get(Customer, cid)
    if not customer:
        raise HTTPException(status_code=404, detail="Klant niet gevonden")
    if "name"  in body: customer.name  = (body["name"] or "").strip()
    if "email" in body:
        new_email = (body["email"] or "").strip().lower()
        if new_email != customer.email:
            existing = db.exec(select(Customer).where(Customer.email == new_email)).first()
            if existing:
                raise HTTPException(status_code=409, detail="E-mailadres al in gebruik")
            customer.email = new_email
    if "newsletter_subscribed" in body:
        customer.newsletter_subscribed = bool(body["newsletter_subscribed"])
    db.add(customer)
    db.commit()
    db.refresh(customer)
    machines = db.exec(select(Machine).where(Machine.customer_id == customer.id)).all()
    return {
        "id": customer.id, "name": customer.name, "email": customer.email,
        "newsletter_subscribed": customer.newsletter_subscribed,
        "machine_count": len(machines),
        "machines": [{**_machine_dict(m), "online": m.machine_id in connected_machines} for m in machines],
    }

@app.delete("/api/admin/customers/{cid}")
def admin_delete_customer(cid: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    customer = db.get(Customer, cid)
    if not customer:
        raise HTTPException(status_code=404, detail="Klant niet gevonden")
    tickets = db.exec(select(SupportTicket).where(SupportTicket.customer_id == cid)).all()
    for t in tickets:
        db.exec(delete(TicketResponse).where(TicketResponse.ticket_id == t.id))
        db.delete(t)
    db.exec(delete(Machine).where(Machine.customer_id == cid))
    # Opruimen van gekoppelde employee records (via customer_id of via e-mail)
    emps = db.exec(select(Employee).where(
        (Employee.customer_id == cid) | (Employee.email == customer.email)
    )).all()
    for emp in emps:
        db.exec(delete(EmployeeTask).where(EmployeeTask.employee_id == emp.id))
        db.exec(delete(FestivalAssignment).where(FestivalAssignment.employee_id == emp.id))
        db.delete(emp)
    db.delete(customer)
    db.commit()
    return {"ok": True}

@app.delete("/api/admin/machines/{machine_id}")
def admin_delete_machine(machine_id: str, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Verwijder een (offline) machine volledig uit het portaal."""
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    if machine_id in connected_machines:
        raise HTTPException(status_code=409, detail="Machine is online — verwijder alleen offline machines")
    db.exec(delete(MachineMember).where(MachineMember.machine_id == machine_id))
    db.exec(delete(FlushLog).where(FlushLog.machine_id == machine_id))
    db.exec(delete(RecipeLock).where(RecipeLock.machine_id == machine_id))
    db.exec(delete(FlushSchedule).where(FlushSchedule.machine_id == machine_id))
    db.delete(machine)
    db.commit()
    return {"ok": True}


@app.delete("/api/admin/orders/{order_id}")
def admin_delete_order(order_id: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Verwijder een webshop bestelling."""
    order = db.get(GlassOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Bestelling niet gevonden")
    db.exec(delete(GlassOrderItem).where(GlassOrderItem.order_id == order_id))
    db.delete(order)
    db.commit()
    return {"ok": True}


@app.get("/api/admin/machines/search")
def admin_search_machines(q: str = "", _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Zoek machines op naam, short_code, machine_id of serienummer."""
    q = q.strip().upper()
    if not q:
        machines = db.exec(select(Machine).limit(50)).all()
    else:
        like = f"%{q}%"
        machines = db.exec(
            select(Machine).where(
                Machine.short_code.ilike(like) |
                Machine.name.ilike(like) |
                Machine.machine_id.ilike(like) |
                Machine.serial_number.ilike(like)
            ).limit(50)
        ).all()
    result = []
    for m in machines:
        customer = db.get(Customer, m.customer_id) if m.customer_id else None
        result.append({
            **_machine_dict(m),
            "online": m.machine_id in connected_machines,
            "last_seen": m.last_seen.isoformat() if m.last_seen else None,
            "customer_id": customer.id if customer else None,
            "customer_name": customer.name if customer else None,
            "customer_email": customer.email if customer else None,
            "customer_company": customer.company if customer else None,
            "customer_phone": customer.phone if customer else None,
            "linked_machine_id": m.linked_machine_id,
            "linked_machine_version": m.linked_machine_version,
            "linked_online": bool(m.linked_machine_id and m.linked_machine_id in connected_machines),
        })
    return result


@app.post("/api/admin/machines/{machine_id}/trigger-cocktailmachine-update")
async def admin_trigger_cocktailmachine_update(machine_id: str, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Stuurt update-trigger door naar de gekoppelde Cocktailmachine via de Pompmodule."""
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(404, "Machine niet gevonden")
    if not machine.linked_machine_id:
        raise HTTPException(409, "Geen Cocktailmachine gekoppeld aan deze Pompmodule")
    conn = connected_machines.get(machine.linked_machine_id)
    if not conn:
        raise HTTPException(503, "Cocktailmachine is niet online")
    await conn.request({"type": "trigger_update"}, timeout=15)
    return {"ok": True}


@app.post("/api/admin/machines/{machine_id}/link-cocktailmachine")
async def admin_link_cocktailmachine(machine_id: str, body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Koppel een Cocktailmachine (Pi 5) aan een Pompmodule. Pusht ook naar Pompmodule via WS."""
    cocktail_id = str(body.get("cocktail_machine_id", "")).strip()
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(404, "Pompmodule niet gevonden")
    machine.linked_machine_id = cocktail_id
    machine.linked_machine_version = ""
    db.add(machine)
    db.commit()
    # Push naar Pompmodule zodat die het lokaal opslaat voor heartbeats
    conn = connected_machines.get(machine_id)
    if conn:
        try:
            await conn.send({"type": "set_cocktail_machine", "cocktail_machine_id": cocktail_id})
        except Exception:
            pass
    return {"ok": True}


@app.delete("/api/admin/machines/{machine_id}/link-cocktailmachine")
async def admin_unlink_cocktailmachine(machine_id: str, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Verwijder de koppeling tussen Pompmodule en Cocktailmachine."""
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(404, "Machine niet gevonden")
    machine.linked_machine_id = ""
    machine.linked_machine_version = ""
    db.add(machine)
    db.commit()
    conn = connected_machines.get(machine_id)
    if conn:
        try:
            await conn.send({"type": "set_cocktail_machine", "cocktail_machine_id": ""})
        except Exception:
            pass
    return {"ok": True}


def _admin_conn(machine_id: str) -> "MachineConnection":
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(status_code=503, detail="Machine is offline")
    return conn

@app.post("/api/admin/machines/{machine_id}/restart")
async def admin_restart_machine(machine_id: str, _: int = Depends(verify_admin_user)):
    await _admin_conn(machine_id).request({"type": "restart"}, timeout=10)
    return {"ok": True}

@app.post("/api/admin/machines/{machine_id}/block")
async def admin_block_machine(machine_id: str, body: dict = {}, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404)

    # Bereken totaal openstaand bedrag voor deze klant
    total = 0.0
    if machine.customer_id:
        customer = db.get(Customer, machine.customer_id)

        # Openstaande MIXCARE facturen
        mc_invoices = db.exec(
            select(MixcareInvoice)
            .where(MixcareInvoice.customer_id == machine.customer_id)
            .where(MixcareInvoice.status == "openstaand")
        ).all()
        total += sum(inv.amount for inv in mc_invoices)

        # Openstaande glasbestellingen
        if customer:
            glass_orders = db.exec(
                select(GlassOrder)
                .where(GlassOrder.customer_email == customer.email)
                .where(GlassOrder.payment_status == "openstaand")
                .where(GlassOrder.status != "geannuleerd")
            ).all()
            for order in glass_orders:
                items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == order.id)).all()
                excl = sum(i.price_excl * i.quantity for i in items)
                total += round(excl * (1 + order.btw_rate_snapshot / 100), 2)

    total = round(total, 2)
    amount_str = f"€ {total:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    machine.blocked = True
    machine.blocked_by = "admin"
    machine.blocked_reason = body.get("reason") or (
        f"Openstaande betalingen: {amount_str}" if total > 0 else "Openstaande betalingen"
    )
    db.add(machine); db.commit()

    conn = connected_machines.get(machine_id)
    if conn:
        try:
            await conn.ws.send_json({
                "type": "block_machine",
                "blocked_by": "admin",
                "reason": machine.blocked_reason,
                "amount": total,
            })
        except Exception:
            pass
    return {"ok": True, "blocked": True, "amount": total}

@app.post("/api/admin/machines/{machine_id}/unblock")
async def admin_unblock_machine(machine_id: str, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404)
    machine.blocked = False
    machine.blocked_by = ""
    machine.blocked_reason = ""
    db.add(machine); db.commit()
    conn = connected_machines.get(machine_id)
    if conn:
        try:
            await conn.ws.send_json({"type": "unblock_machine"})
        except Exception:
            pass
    return {"ok": True, "blocked": False}

@app.post("/api/admin/machines/{machine_id}/restart-app")
async def admin_restart_app(machine_id: str, _: int = Depends(verify_admin_user)):
    await _admin_conn(machine_id).request({"type": "restart_app"}, timeout=10)
    return {"ok": True}

@app.post("/api/machines/{machine_id}/restart-app")
async def customer_restart_app(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _require_machine_feature(machine_id, "restart_app", db)
    await _get_conn(machine_id, customer_id, db).request({"type": "restart_app"}, timeout=10)
    return {"ok": True}

@app.post("/api/admin/machines/{machine_id}/trigger-update")
async def admin_trigger_update(machine_id: str, _: int = Depends(verify_admin_user)):
    await _admin_conn(machine_id).request({"type": "trigger_update"}, timeout=15)
    return {"ok": True}

@app.post("/api/admin/machines/{machine_id}/set-bartender-pin")
async def admin_set_bartender_pin(machine_id: str, body: dict, _: int = Depends(verify_admin_user)):
    return await _admin_conn(machine_id).request({
        "type": "set_bartender_pin",
        "pin": body.get("pin"),
        "admin_pin": body.get("admin_pin"),
    }, timeout=10)

@app.post("/api/admin/machines/{machine_id}/remove-bartender-pin")
async def admin_remove_bartender_pin(machine_id: str, body: dict, _: int = Depends(verify_admin_user)):
    return await _admin_conn(machine_id).request({
        "type": "remove_bartender_pin",
        "admin_pin": body.get("admin_pin"),
    }, timeout=10)

@app.post("/api/admin/machines/{machine_id}/set-admin-pin")
async def admin_set_admin_pin(machine_id: str, body: dict, _: int = Depends(verify_admin_user)):
    return await _admin_conn(machine_id).request({
        "type": "set_admin_pin",
        "pin": body.get("pin"),
        "old_pin": body.get("old_pin"),
    }, timeout=10)

@app.get("/api/admin/machines/{machine_id}/recipes")
async def admin_get_recipes(machine_id: str, _: int = Depends(verify_admin_user)):
    return await _admin_conn(machine_id).request({"type": "get_recipes"})

@app.get("/api/admin/machines/{machine_id}/pumps")
async def admin_get_pumps(machine_id: str, _: int = Depends(verify_admin_user)):
    return await _admin_conn(machine_id).request({"type": "get_pumps"})

_PUMP_EDIT_KEYS = ("slot", "pump_type", "gpio_pin", "ml_per_second", "enabled", "ingredient_id")

def _admin_machine_or_404(machine_id: str, db: Session) -> Machine:
    m = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not m:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    return m

@app.get("/api/admin/machines/{machine_id}/pumps-full")
async def admin_get_pumps_full(machine_id: str, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    m = _admin_machine_or_404(machine_id, db)
    conn = _admin_conn(machine_id)
    if _machine_features(m.version).get("get_pumps_full", True):
        return await conn.request({"type": "get_pumps_full"})
    result = await conn.request({"type": "get_pumps"})   # oudere machine: geen pin/snelheid beschikbaar
    result["limited"] = True
    return result

@app.patch("/api/admin/machines/{machine_id}/pumps/{pump_id}")
async def admin_update_pump(machine_id: str, pump_id: int, body: dict, _: int = Depends(verify_admin_user)):
    data = {k: body[k] for k in _PUMP_EDIT_KEYS if k in body}
    return await _admin_conn(machine_id).request({"type": "update_pump", "id": pump_id, "data": data})

@app.post("/api/admin/machines/{machine_id}/pumps")
async def admin_create_pump(machine_id: str, body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    _admin_machine_or_404(machine_id, db)
    _require_machine_feature(machine_id, "create_pump", db)
    try:
        data = {
            "slot": int(body["slot"]), "gpio_pin": int(body["gpio_pin"]),
            "pump_type": str(body.get("pump_type", "peristaltic")),
            "ml_per_second": float(body.get("ml_per_second", 1.0)),
            "enabled": bool(body.get("enabled", True)),
            "ingredient_id": body.get("ingredient_id"),
        }
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Slot en gpio-pin zijn verplicht (getallen)")
    return await _admin_conn(machine_id).request({"type": "create_pump", "data": data})

@app.delete("/api/admin/machines/{machine_id}/pumps/{pump_id}")
async def admin_delete_pump(machine_id: str, pump_id: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    _admin_machine_or_404(machine_id, db)
    _require_machine_feature(machine_id, "delete_pump", db)
    return await _admin_conn(machine_id).request({"type": "delete_pump", "id": pump_id})

@app.get("/api/admin/machines/{machine_id}/ingredients")
async def admin_get_ingredients(machine_id: str, _: int = Depends(verify_admin_user)):
    return await _admin_conn(machine_id).request({"type": "get_ingredients"})

@app.post("/api/admin/machines/{machine_id}/unpair")
async def admin_unpair_machine(machine_id: str, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    machine.paired = False
    machine.customer_id = None
    db.add(machine)
    db.commit()
    conn = connected_machines.get(machine_id)
    if conn:
        try:
            await conn.send({"type": "unpaired"})
        except Exception:
            pass
    return {"ok": True}

# ── Admin verificatie e-mail ──────────────────────────────────────────────────

# In-memory verificatiestatus per machine: {machine_id: {status, ts}}
_verification_state: dict[str, dict] = {}


@app.get("/api/admin/machines/{machine_id}/verification-status")
async def admin_verification_status(machine_id: str, _: int = Depends(verify_admin_user)):
    """Admin pollt dit endpoint totdat de klant reageert."""
    state = _verification_state.get(machine_id)
    if not state:
        return {"status": "none"}
    import time
    if time.time() - state["ts"] > 3600:
        _verification_state.pop(machine_id, None)
        return {"status": "expired"}
    return {"status": state["status"]}


@app.post("/api/machines/{machine_id}/customer-verify-machine")
async def customer_verify_machine(machine_id: str, body: dict):
    """Pompmodule stuurt klantrespons (JA/NEE van het scherm) naar de cloud."""
    import time
    response = body.get("response", "").lower()
    state    = _verification_state.get(machine_id, {})
    if state.get("status") != "pending":
        return {"ok": False, "detail": "Geen actieve verificatie"}

    db = next(get_session())
    machine  = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    name     = machine.name if machine else machine_id

    if response == "ja":
        _verification_state[machine_id] = {"status": "approved", "ts": time.time()}
        await _resend(
            to=["r.muller@mixmate.nl", "h.louwrink@mixmate.nl"],
            subject=f"✅ Klant akkoord (machine) — {name}",
            html=_email_html(f"<p>De klant van <strong>{name}</strong> heeft via het machinescherm <strong>akkoord gegeven</strong>.</p>"),
        )
    else:
        _verification_state[machine_id] = {"status": "denied", "ts": time.time()}
        await _resend(
            to=["r.muller@mixmate.nl", "h.louwrink@mixmate.nl"],
            subject=f"❌ Klant niet akkoord (machine) — {name}",
            html=_email_html(f"<p>De klant van <strong>{name}</strong> heeft via het machinescherm <strong>geen toestemming gegeven</strong>.</p>"),
        )
    return {"ok": True}


@app.get("/api/machines/{machine_id}/customer-verify")
async def customer_verify_response(machine_id: str, token: str, response: str, db: Session = Depends(get_session)):
    """Klant klikt JA of NEE in de verificatie-e-mail."""
    from fastapi.responses import HTMLResponse
    import time
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        if payload.get("purpose") != "customer_verify" or payload.get("machine_id") != machine_id:
            raise ValueError("ongeldig token")
    except Exception:
        return HTMLResponse("<h2>Link verlopen of ongeldig.</h2>", status_code=400)

    machine  = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    customer = db.exec(select(Customer).where(Customer.id == machine.customer_id)).first() if machine else None
    name     = machine.name or machine_id

    if response.lower() == "ja":
        _verification_state[machine_id] = {"status": "approved", "ts": time.time()}
        await _resend(
            to=["r.muller@mixmate.nl", "h.louwrink@mixmate.nl"],
            subject=f"✅ Klant akkoord (mail) — {name}",
            html=_email_html(f"<p>De klant van <strong>{name}</strong> heeft via e-mail <strong>akkoord gegeven</strong> voor het beheer van de machine.</p>"),
        )
        html = """
<div style="text-align:center;margin-bottom:32px">
  <div style="width:64px;height:64px;background:#000;border-radius:16px;display:flex;align-items:center;justify-content:center;margin:0 auto 20px">
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>
  </div>
  <p style="font-size:11px;font-weight:700;letter-spacing:.18em;text-transform:uppercase;color:#FF751F;margin:0 0 10px">MIXMATE</p>
  <h1 style="font-size:26px;font-weight:800;color:#000;margin:0 0 12px;line-height:1.2">Bedankt voor uw toestemming!</h1>
  <p style="font-size:15px;color:rgba(0,0,0,.5);margin:0 0 32px;line-height:1.6">MIXMATE kan nu aan de slag. We zorgen voor alles — u hoeft niets meer te doen.</p>
  <a href="https://portaal.mixmate.nl" style="display:inline-block;padding:14px 32px;background:#000;color:#fff;border-radius:50px;font-size:14px;font-weight:700;text-decoration:none;letter-spacing:.01em">Naar het portaal →</a>
</div>"""
    else:
        _verification_state[machine_id] = {"status": "denied", "ts": time.time()}
        await _resend(
            to=["r.muller@mixmate.nl", "h.louwrink@mixmate.nl"],
            subject=f"❌ Klant niet akkoord (mail) — {name}",
            html=_email_html(f"<p>De klant van <strong>{name}</strong> heeft via e-mail <strong>geen toestemming gegeven</strong> voor beheer van de machine.</p>"),
        )
        html = """
<div style="text-align:center;margin-bottom:32px">
  <div style="width:64px;height:64px;background:#ff3b30;border-radius:16px;display:flex;align-items:center;justify-content:center;margin:0 auto 20px">
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
  </div>
  <p style="font-size:11px;font-weight:700;letter-spacing:.18em;text-transform:uppercase;color:#FF751F;margin:0 0 10px">MIXMATE</p>
  <h1 style="font-size:26px;font-weight:800;color:#000;margin:0 0 12px;line-height:1.2">Bericht ontvangen</h1>
  <p style="font-size:15px;color:rgba(0,0,0,.5);margin:0 0 32px;line-height:1.6">MIXMATE is op de hoogte gesteld. U kunt dit venster sluiten.</p>
  <a href="https://portaal.mixmate.nl" style="display:inline-block;padding:14px 32px;background:#000;color:#fff;border-radius:50px;font-size:14px;font-weight:700;text-decoration:none;letter-spacing:.01em">Naar het portaal →</a>
</div>"""

    return HTMLResponse(f"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><style>*{{box-sizing:border-box;margin:0;padding:0}}body{{min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f4f2ef;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;padding:40px 24px}}.card{{background:#fff;border-radius:24px;padding:48px 40px;max-width:420px;width:100%;box-shadow:0 2px 24px rgba(0,0,0,.06)}}</style></head><body><div class="card">{html}</div></body></html>""")


@app.post("/api/admin/machines/{machine_id}/send-contact-email")
async def admin_send_contact_email(
    machine_id: str,
    _: int = Depends(verify_admin_user),
    db: Session = Depends(get_session),
):
    """Stuurt verificatie-e-mail naar de klant met JA/NEE knoppen."""
    machine  = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    customer = db.exec(select(Customer).where(Customer.id == machine.customer_id)).first()
    if not customer or not customer.email:
        raise HTTPException(status_code=404, detail="Klantgegevens niet gevonden")

    import time as _time
    _verification_state[machine_id] = {"status": "pending", "ts": _time.time()}
    token = jwt.encode(
        {"purpose": "customer_verify", "machine_id": machine_id, "exp": datetime.utcnow() + timedelta(hours=24)},
        JWT_SECRET, algorithm="HS256",
    )
    ja_url  = f"{PORTAL_URL}/api/machines/{machine_id}/customer-verify?token={token}&response=ja"
    nee_url = f"{PORTAL_URL}/api/machines/{machine_id}/customer-verify?token={token}&response=nee"
    name    = machine.name or "uw MIXMATE machine"

    body = f"""
    <p>Beste {customer.name or 'klant'},</p>
    <p>Een MIXMATE-medewerker wil instellingen wijzigen op <strong>{name}</strong>.<br>
    Gaat u hiermee akkoord?</p>
    <div style="margin:28px 0;display:flex;gap:12px;">
      <a href="{ja_url}" style="background:#34c759;color:#fff;text-decoration:none;padding:14px 32px;border-radius:12px;font-weight:700;font-size:15px;font-family:sans-serif;">✓ Ja, akkoord</a>
      <a href="{nee_url}" style="background:#ff3b30;color:#fff;text-decoration:none;padding:14px 32px;border-radius:12px;font-weight:700;font-size:15px;font-family:sans-serif;">✗ Nee, niet akkoord</a>
    </div>
    <p style="color:#6e6e73;font-size:13px">Deze link is 24 uur geldig.<br>Heeft u vragen? Mail naar <a href="mailto:info@mixmate.nl">info@mixmate.nl</a>.</p>
    """
    await _resend(
        to=customer.email,
        subject=f"MIXMATE vraagt toestemming — {name}",
        html=_email_html(body),
    )
    return {"ok": True, "to": customer.email}


@app.post("/api/admin/machines/{machine_id}/report-unauthorized-access")
async def admin_report_unauthorized_access(
    machine_id: str,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer()),
    db: Session = Depends(get_session),
):
    """Stuurt een waarschuwingsmail naar MIXMATE-beheerders als iemand zonder klantcontact wijzigingen probeert door te voeren."""
    admin_id = verify_admin_user(credentials)
    admin = db.get(Customer, admin_id)
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    customer = db.exec(select(Customer).where(Customer.id == machine.customer_id)).first() if machine else None

    admin_name  = admin.name or admin.email if admin else "Onbekend"
    machine_str = f"{machine.name} ({machine_id})" if machine else machine_id
    klant_str   = f"{customer.name} <{customer.email}>" if customer else "onbekend"

    body = f"""
    <p>⚠️ <strong>Waarschuwing: ongeautoriseerde toegangspoging</strong></p>
    <p>Een beheerder heeft geprobeerd instellingen te wijzigen van een machine <strong>zonder dat de klant hierom heeft gevraagd</strong>.</p>
    <table style="border-collapse:collapse;font-size:14px;margin-top:12px">
      <tr><td style="padding:4px 12px 4px 0;color:#6e6e73">Beheerder</td><td><strong>{admin_name}</strong></td></tr>
      <tr><td style="padding:4px 12px 4px 0;color:#6e6e73">Machine</td><td><strong>{machine_str}</strong></td></tr>
      <tr><td style="padding:4px 12px 4px 0;color:#6e6e73">Klant</td><td><strong>{klant_str}</strong></td></tr>
      <tr><td style="padding:4px 12px 4px 0;color:#6e6e73">Tijdstip</td><td><strong>{datetime.utcnow().strftime('%d-%m-%Y %H:%M UTC')}</strong></td></tr>
    </table>
    <p style="margin-top:16px;color:#6e6e73;font-size:13px">
      Controleer of dit een vergissing was of neem contact op met de betreffende beheerder.
    </p>
    """
    await _resend(
        to=["r.muller@mixmate.nl", "h.louwrink@mixmate.nl"],
        subject=f"⚠️ Ongeautoriseerde toegangspoging — {machine_str}",
        html=_email_html(body),
    )
    return {"ok": True}


@app.post("/api/admin/machines/{machine_id}/send-contact-verification")
async def admin_send_contact_verification(
    machine_id: str,
    _: int = Depends(verify_admin_user),
    db: Session = Depends(get_session),
):
    """
    Stuurt een contactmelding naar de machine (via WebSocket als online),
    anders per e-mail naar de klant.
    """
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    customer = db.exec(select(Customer).where(Customer.id == machine.customer_id)).first()
    machine_name = machine.name or "uw MIXMATE machine"

    import time as _time
    _verification_state[machine_id] = {"status": "pending", "ts": _time.time()}

    conn = connected_machines.get(machine_id)
    if conn:
        try:
            await conn.send({
                "type": "admin_contact_notification",
                "message": "Een MIXMATE-medewerker wil instellingen wijzigen. Gaat u akkoord?",
                "machine_id": machine_id,
            })
            return {"ok": True, "channel": "websocket"}
        except Exception:
            pass

    if not customer or not customer.email:
        raise HTTPException(status_code=404, detail="Klantgegevens niet gevonden")
    # Fallback: stuur verificatie-mail met JA/NEE
    token = jwt.encode(
        {"purpose": "customer_verify", "machine_id": machine_id, "exp": datetime.utcnow() + timedelta(hours=24)},
        JWT_SECRET, algorithm="HS256",
    )
    ja_url  = f"{PORTAL_URL}/api/machines/{machine_id}/customer-verify?token={token}&response=ja"
    nee_url = f"{PORTAL_URL}/api/machines/{machine_id}/customer-verify?token={token}&response=nee"
    body = f"""
    <p>Beste {customer.name or 'klant'},</p>
    <p>Een MIXMATE-medewerker wil instellingen wijzigen op <strong>{machine_name}</strong>.<br>Gaat u hiermee akkoord?</p>
    <div style="margin:28px 0;display:flex;gap:12px;">
      <a href="{ja_url}" style="background:#34c759;color:#fff;text-decoration:none;padding:14px 32px;border-radius:12px;font-weight:700;font-size:15px;font-family:sans-serif;">✓ Ja, akkoord</a>
      <a href="{nee_url}" style="background:#ff3b30;color:#fff;text-decoration:none;padding:14px 32px;border-radius:12px;font-weight:700;font-size:15px;font-family:sans-serif;">✗ Nee, niet akkoord</a>
    </div>
    <p style="color:#6e6e73;font-size:13px">Link geldig 24 uur.</p>
    """
    await _resend(
        to=customer.email,
        subject=f"MIXMATE vraagt toestemming — {machine_name}",
        html=_email_html(body),
    )
    return {"ok": True, "channel": "email", "to": customer.email}

# ── Onderhoud tokens ─────────────────────────────────────────────────────────

def create_maintenance_token(machine_id: str) -> str:
    payload = {
        "sub": machine_id,
        "type": "maintenance",
        "exp": datetime.utcnow() + timedelta(hours=8),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def verify_maintenance_token(token: str) -> str:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        if payload.get("type") != "maintenance":
            raise ValueError("Ongeldig tokentype")
        return payload["sub"]
    except Exception:
        raise HTTPException(status_code=401, detail="Ongeldige of verlopen onderhoudssessie")

@app.get("/api/admin/machines/{machine_id}/warranty")
def admin_get_warranty(machine_id: str, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    return _warranty_info(machine)


@app.patch("/api/admin/machines/{machine_id}/warranty")
def admin_set_warranty(machine_id: str, body: dict, background_tasks: BackgroundTasks, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    if "installation_date" in body and body["installation_date"]:
        machine.installation_date = date.fromisoformat(body["installation_date"])
    if "warranty_start" in body and body["warranty_start"]:
        machine.warranty_start = date.fromisoformat(body["warranty_start"])
    if "warranty_years" in body:
        years = int(body["warranty_years"])
        if years not in (2, 3, 4, 5):
            raise HTTPException(status_code=400, detail="warranty_years moet 2, 3, 4 of 5 zijn")
        machine.warranty_years = years
        machine.warranty_type = "factory" if years == 2 else "mixcare"
    db.add(machine); db.commit(); db.refresh(machine)

    # Factuur versturen bij MIXCARE-activatie (als background task — niet blocking)
    print(f"[WARRANTY] send_invoice={body.get('send_invoice')} type={machine.warranty_type} customer_id={machine.customer_id}", flush=True)
    if body.get("send_invoice") and machine.warranty_type == "mixcare":
        customer = db.get(Customer, machine.customer_id) if machine.customer_id else None
        print(f"[WARRANTY] customer={customer and customer.email}", flush=True)
        if customer and customer.email:
            price = body.get("invoice_price")
            price_float = float(price) if price else 0.0
            due = date.today() + timedelta(days=14)
            due_str = due.strftime("%d-%m-%Y")
            price_str = f"€ {price},-" if price else "op aanvraag"

            # Genereer factuurnummer: MCR-YYYY-NNNN
            year = date.today().year
            count = db.exec(select(MixcareInvoice).where(
                MixcareInvoice.invoice_number.like(f"MCR-{year}-%")
            )).all()
            seq = len(count) + 1
            invoice_number = f"MCR-{year}-{seq:04d}"

            invoice_record = MixcareInvoice(
                invoice_number=invoice_number,
                customer_id=customer.id,
                machine_id=machine.machine_id,
                machine_name=machine.name or machine.machine_id,
                warranty_years=machine.warranty_years,
                amount=price_float,
                due_date=due,
                status="openstaand",
            )
            db.add(invoice_record)
            db.commit()
            print(f"[WARRANTY] Factuur aangemaakt: {invoice_number} voor {customer.email}", flush=True)

            invoice_body = (
                f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;'>MIXCARE factuur</h2>"
                f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;'>Bedankt voor uw MIXCARE aanvraag!</p>"
                "<table width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;margin-bottom:20px;'>"
                + _email_info_row("Factuurnummer", invoice_number)
                + _email_info_row("Klant", customer.name or customer.email)
                + _email_info_row("Machine", machine.name or machine.machine_id)
                + _email_info_row("MIXCARE dekking", f"{machine.warranty_years} jaar")
                + _email_info_row("Bedrag", price_str)
                + _email_info_row("Betaaltermijn", "14 dagen")
                + _email_info_row("Uiterlijk betalen voor", due_str, last=True)
                + "</table>"
                + f"<div style='background:#f5f3ff;border-radius:14px;padding:18px;margin-bottom:20px;'>"
                + f"<p style='margin:0;font-size:14px;color:#1d1d1f;line-height:1.6;'>"
                + f"Gelieve het bedrag van <strong>{price_str}</strong> over te maken naar:<br>"
                + f"<strong>MIXMATE B.V.</strong><br>IBAN: NL00 BANK 0000 0000 00<br>"
                + f"Vermeld factuurnummer: {invoice_number}</p></div>"
                + _email_button("https://portaal.mixmate.nl", "Bekijk uw account →")
            )
            background_tasks.add_task(
                _resend,
                customer.email,
                f"MIXCARE factuur {invoice_number} – {machine.name or machine.machine_id}",
                _email_html(invoice_body),
                reply_to="info@mixmate.nl",
            )

    return _warranty_info(machine)


@app.get("/api/account/invoices")
def get_account_invoices(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    customer = db.get(Customer, customer_id)
    result = []

    # MixcareInvoices
    for inv in db.exec(select(MixcareInvoice).where(MixcareInvoice.customer_id == customer_id).order_by(MixcareInvoice.created_at.desc())).all():
        result.append({
            "id": inv.id,
            "source": "mixcare",
            "invoice_number": inv.invoice_number,
            "machine_id": inv.machine_id,
            "machine_name": inv.machine_name,
            "subject": f"MIXCARE {inv.warranty_years} jaar",
            "amount": inv.amount,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "status": inv.status,
            "created_at": inv.created_at.isoformat(),
        })

    # ManualInvoices gericht aan dit e-mailadres
    if customer:
        for inv in db.exec(select(ManualInvoice).where(ManualInvoice.customer_email == customer.email).order_by(ManualInvoice.created_at.desc())).all():
            lines = json.loads(inv.lines or "[]")
            total_excl = sum(float(l.get("quantity", 1)) * float(l.get("unit_price_excl", 0)) for l in lines)
            amount_incl = round(total_excl * (1 + inv.btw_rate / 100), 2)
            result.append({
                "id": inv.id,
                "source": "manual",
                "invoice_number": inv.invoice_number,
                "machine_id": inv.machine_id,
                "machine_name": "",
                "subject": inv.subject,
                "amount": amount_incl,
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "status": inv.status,
                "created_at": inv.created_at.isoformat(),
            })

    result.sort(key=lambda x: x["created_at"], reverse=True)
    return result


@app.get("/api/account/invoices/{source}/{invoice_id}/html")
def get_account_invoice_html(source: str, invoice_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    customer = db.get(Customer, customer_id)
    settings = _get_shop_settings(db)
    if source == "manual":
        inv = db.get(ManualInvoice, invoice_id)
        if not inv or (customer and inv.customer_email != customer.email):
            raise HTTPException(403, "Geen toegang")
        return {"html": _build_manual_invoice_html(inv, settings)}
    if source == "glass":
        order = db.get(GlassOrder, invoice_id)
        if not order or (customer and order.customer_email != customer.email):
            raise HTTPException(403, "Geen toegang")
        items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == invoice_id)).all()
        return {"html": _build_invoice_html(order, items, settings)}
    raise HTTPException(404, "Factuurtype niet gevonden")


@app.get("/api/admin/invoices")
def admin_get_invoices(q: str = "", _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    stmt = select(MixcareInvoice).order_by(MixcareInvoice.created_at.desc())
    if q:
        stmt = stmt.where(MixcareInvoice.invoice_number.ilike(f"%{q}%"))
    invoices = db.exec(stmt).all()
    result = []
    for inv in invoices:
        customer = db.get(Customer, inv.customer_id) if inv.customer_id else None
        result.append({
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "customer_name": customer.name if customer else "",
            "customer_email": customer.email if customer else "",
            "machine_id": inv.machine_id,
            "machine_name": inv.machine_name,
            "warranty_years": inv.warranty_years,
            "amount": inv.amount,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "status": inv.status,
            "created_at": inv.created_at.isoformat(),
        })
    return result


@app.patch("/api/admin/invoices/{invoice_id}")
def admin_update_invoice(invoice_id: int, body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    inv = db.get(MixcareInvoice, invoice_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Factuur niet gevonden")
    if "status" in body:
        inv.status = body["status"]
    db.add(inv); db.commit()
    return {"ok": True}


# ── Gecombineerd factuuroverzicht (admin) ─────────────────────────────────────

@app.get("/api/admin/invoices/all")
def admin_get_all_invoices(q: str = "", _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Gecombineerde lijst van MixcareInvoice, GlassOrder (met factuur) en ManualInvoice."""
    settings = _get_shop_settings(db)
    result = []
    ql = q.lower() if q else ""

    # 1. MixcareInvoices
    for inv in db.exec(select(MixcareInvoice).order_by(MixcareInvoice.created_at.desc())).all():
        customer = db.get(Customer, inv.customer_id) if inv.customer_id else None
        cname = customer.name if customer else ""
        cemail = customer.email if customer else ""
        if ql and not any(ql in x.lower() for x in [inv.invoice_number, cname, cemail, inv.machine_id]):
            continue
        result.append({
            "id": inv.id,
            "source": "mixcare",
            "invoice_number": inv.invoice_number,
            "customer_name": cname,
            "customer_email": cemail,
            "machine_id": inv.machine_id,
            "machine_name": inv.machine_name,
            "subject": f"MIXCARE {inv.warranty_years} jaar",
            "amount_incl": inv.amount,
            "status": inv.status,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "created_at": inv.created_at.isoformat(),
        })

    # 2. GlassOrders met invoice_number
    for order in db.exec(select(GlassOrder).where(GlassOrder.invoice_number != "").order_by(GlassOrder.created_at.desc())).all():
        if ql and not any(ql in x.lower() for x in [order.invoice_number, order.customer_name, order.customer_email]):
            continue
        items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == order.id)).all()
        total_excl = sum(i.price_excl * i.quantity for i in items)
        btw = order.btw_rate_snapshot if hasattr(order, "btw_rate_snapshot") else settings.btw_rate
        amount_incl = total_excl * (1 + btw / 100)
        result.append({
            "id": order.id,
            "source": "glass",
            "invoice_number": order.invoice_number,
            "customer_name": order.customer_name,
            "customer_email": order.customer_email,
            "machine_id": "",
            "machine_name": "",
            "subject": "Glazen bestelling",
            "amount_incl": round(amount_incl, 2),
            "status": order.payment_status,
            "due_date": None,
            "created_at": order.created_at.isoformat(),
        })

    # 3. ManualInvoices
    for inv in db.exec(select(ManualInvoice).order_by(ManualInvoice.created_at.desc())).all():
        if ql and not any(ql in x.lower() for x in [inv.invoice_number, inv.customer_name, inv.customer_email, inv.machine_id]):
            continue
        lines = json.loads(inv.lines or "[]")
        total_excl = sum(float(l.get("quantity", 1)) * float(l.get("unit_price_excl", 0)) for l in lines)
        amount_incl = round(total_excl * (1 + inv.btw_rate / 100), 2)
        result.append({
            "id": inv.id,
            "source": "manual",
            "invoice_number": inv.invoice_number,
            "customer_name": inv.customer_name,
            "customer_email": inv.customer_email,
            "machine_id": inv.machine_id,
            "machine_name": "",
            "subject": inv.subject,
            "amount_incl": amount_incl,
            "status": inv.status,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "created_at": inv.created_at.isoformat(),
        })

    # Sorteer op datum descending
    result.sort(key=lambda x: x["created_at"], reverse=True)
    return result


@app.post("/api/admin/invoices/manual")
async def admin_create_manual_invoice(
    body: dict,
    background_tasks: BackgroundTasks,
    _: int = Depends(verify_admin_user),
    db: Session = Depends(get_session),
):
    settings = _get_shop_settings(db)
    year = datetime.utcnow().year
    count = db.exec(
        select(ManualInvoice).where(ManualInvoice.invoice_number.like(f"MAN-{year}-%"))
    ).all()
    num = len(count) + 1
    invoice_number = f"MAN-{year}-{num:04d}"

    due_date = None
    payment_days = int(body.get("payment_days", settings.payment_days))
    due_date = (datetime.utcnow() + timedelta(days=payment_days)).date()

    inv = ManualInvoice(
        invoice_number=invoice_number,
        customer_id=body.get("customer_id") or None,
        customer_name=body.get("customer_name", ""),
        customer_email=body.get("customer_email", ""),
        machine_id=body.get("machine_id", ""),
        subject=body.get("subject", ""),
        lines=json.dumps(body.get("lines", [])),
        btw_rate=float(body.get("btw_rate", settings.btw_rate)),
        due_date=due_date,
        notes=body.get("notes", ""),
    )
    db.add(inv); db.commit(); db.refresh(inv)

    if inv.customer_email:
        html = _build_manual_invoice_html(inv, settings)
        background_tasks.add_task(
            _resend,
            inv.customer_email,
            f"Factuur {invoice_number} — {settings.company_name or 'MIXMATE'}",
            html,
            settings.email or "",
        )

    lines = json.loads(inv.lines)
    total_excl = sum(float(l.get("quantity", 1)) * float(l.get("unit_price_excl", 0)) for l in lines)
    amount_incl = round(total_excl * (1 + inv.btw_rate / 100), 2)
    return {
        "id": inv.id,
        "invoice_number": invoice_number,
        "amount_incl": amount_incl,
        "due_date": inv.due_date.isoformat() if inv.due_date else None,
    }


@app.patch("/api/admin/invoices/manual/{invoice_id}")
def admin_update_manual_invoice(invoice_id: int, body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    inv = db.get(ManualInvoice, invoice_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Factuur niet gevonden")
    if "status" in body:
        inv.status = body["status"]
    db.add(inv); db.commit()
    return {"ok": True}


@app.delete("/api/admin/invoices/manual/{invoice_id}")
def admin_delete_manual_invoice(invoice_id: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    inv = db.get(ManualInvoice, invoice_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Factuur niet gevonden")
    db.delete(inv); db.commit()
    return {"ok": True}

@app.delete("/api/admin/invoices/{invoice_id}")
def admin_delete_mixcare_invoice(invoice_id: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    inv = db.get(MixcareInvoice, invoice_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Factuur niet gevonden")
    db.delete(inv); db.commit()
    return {"ok": True}

def _build_manual_invoice_html(inv: ManualInvoice, settings: ShopSettings) -> str:
    lines = json.loads(inv.lines or "[]")
    total_excl = sum(float(l.get("quantity", 1)) * float(l.get("unit_price_excl", 0)) for l in lines)
    btw_amount = total_excl * inv.btw_rate / 100
    total_incl = total_excl + btw_amount

    rows = ""
    for l in lines:
        qty = float(l.get("quantity", 1))
        price = float(l.get("unit_price_excl", 0))
        subtotal = qty * price
        rows += f"""
        <tr>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0">{l.get('description','')}</td>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0;text-align:center">{qty:g}</td>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0;text-align:right">€ {price:,.2f}</td>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0;text-align:right">€ {subtotal:,.2f}</td>
        </tr>"""

    address_parts = [settings.address_line1]
    if settings.address_line2: address_parts.append(settings.address_line2)
    address_parts += [f"{settings.postal_code} {settings.city}", settings.country]
    company_address = "<br>".join(p for p in address_parts if p.strip())

    invoice_date = inv.created_at.strftime('%d-%m-%Y')
    due_str = inv.due_date.strftime('%d-%m-%Y') if inv.due_date else ""

    return f"""<!DOCTYPE html>
<html lang="nl">
<head><meta charset="UTF-8"><title>Factuur {inv.invoice_number}</title>
<style>
  body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#1d1d1f;margin:0;padding:0;background:#f5f5f7}}
  .page{{max-width:720px;margin:0 auto;background:#fff;padding:48px 56px}}
  h1{{font-size:28px;font-weight:800;margin:0 0 4px;color:#1d1d1f}}
  table{{width:100%;border-collapse:collapse}}
  th{{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#6e6e73;padding:8px 0;border-bottom:2px solid #1d1d1f;text-align:left}}
  th:last-child,th:nth-child(3),th:nth-child(2){{text-align:right}}
  th:nth-child(2){{text-align:center}}
  .total-row td{{padding:8px 0;font-weight:600}}
  .grand-total td{{padding:12px 0;font-size:17px;font-weight:800;border-top:2px solid #1d1d1f}}
  @media print{{body{{background:#fff}}.page{{padding:0}}}}
</style></head>
<body><div class="page">
  <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:48px">
    <div>
      <h1>{settings.company_name or "MIXMATE"}</h1>
      <div style="font-size:13px;color:#6e6e73;margin-top:6px;line-height:1.6">{company_address}</div>
      {f'<div style="font-size:13px;color:#6e6e73">KVK: {settings.kvk}</div>' if settings.kvk else ''}
      {f'<div style="font-size:13px;color:#6e6e73">BTW: {settings.btw_number}</div>' if settings.btw_number else ''}
    </div>
    <div style="text-align:right">
      <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#6e6e73;margin-bottom:4px">Factuur</div>
      <div style="font-size:22px;font-weight:800;color:#1d1d1f">{inv.invoice_number}</div>
      <div style="font-size:13px;color:#6e6e73;margin-top:6px">Datum: {invoice_date}</div>
      {f'<div style="font-size:13px;color:#6e6e73">Vervaldatum: {due_str}</div>' if due_str else ''}
    </div>
  </div>

  <div style="background:#f5f5f7;border-radius:12px;padding:20px 24px;margin-bottom:40px">
    <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#6e6e73;margin-bottom:10px">Factuuradres</div>
    <div style="font-weight:600;color:#1d1d1f">{inv.customer_name}</div>
    <div style="color:#6e6e73;font-size:14px;margin-top:4px">{inv.customer_email}</div>
  </div>

  {f'<div style="margin-bottom:24px;font-size:15px;font-weight:600;color:#1d1d1f">Betreft: {inv.subject}</div>' if inv.subject else ''}

  <table>
    <thead><tr>
      <th>Omschrijving</th><th style="text-align:center">Aantal</th>
      <th style="text-align:right">Prijs excl. BTW</th><th style="text-align:right">Subtotaal</th>
    </tr></thead>
    <tbody>{rows}</tbody>
    <tfoot>
      <tr class="total-row"><td colspan="3" style="text-align:right;padding-top:16px">Subtotaal excl. BTW</td><td style="text-align:right;padding-top:16px">€ {total_excl:,.2f}</td></tr>
      <tr class="total-row"><td colspan="3" style="text-align:right">BTW {inv.btw_rate:.0f}%</td><td style="text-align:right">€ {btw_amount:,.2f}</td></tr>
      <tr class="grand-total"><td colspan="3" style="text-align:right">Totaal incl. BTW</td><td style="text-align:right">€ {total_incl:,.2f}</td></tr>
    </tfoot>
  </table>

  {f'<div style="margin-top:32px;padding:16px 20px;background:#f5f5f7;border-radius:10px;font-size:14px;color:#1d1d1f"><strong>Betalingsinformatie</strong><br>Graag het bedrag van <strong>€ {total_incl:,.2f}</strong> overmaken naar <strong>{settings.iban}</strong> onder vermelding van factuurnummer <strong>{inv.invoice_number}</strong>.</div>' if settings.iban else ''}
  {f'<div style="margin-top:20px;font-size:13px;color:#6e6e73;line-height:1.6">{inv.notes}</div>' if inv.notes else ''}

  <div style="margin-top:48px;padding-top:24px;border-top:1px solid #f0f0f0;font-size:12px;color:#aeaeb2;text-align:center">
    {settings.company_name or "MIXMATE"}{f" · {settings.email}" if settings.email else ""}{f" · {settings.phone}" if settings.phone else ""}{f" · {settings.website}" if settings.website else ""}
  </div>
</div></body></html>"""


@app.get("/api/machines/{machine_id}/warranty-public")
def machine_warranty_public(machine_id: str, db: Session = Depends(get_session)):
    """Publiek garantie-overzicht voor de machine zelf (geen auth — machine_id is voldoende)."""
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    info = _warranty_info(machine)
    # Controleer of er een openstaande MIXCARE-aanvraag is
    pending = db.exec(
        select(SupportTicket)
        .where(SupportTicket.ticket_type == "mixcare")
        .where(SupportTicket.status == "open")
        .where(SupportTicket.description.contains(machine.machine_id))
    ).first()
    if pending:
        import re
        m = re.search(r"MIXCARE (\d+) jaar", pending.description or "")
        info["mixcare_pending"] = True
        info["mixcare_pending_years"] = int(m.group(1)) if m else 3
        info["mixcare_pending_ticket_id"] = pending.id
    else:
        info["mixcare_pending"] = False
        info["mixcare_pending_years"] = None
        info["mixcare_pending_ticket_id"] = None
    return info


@app.post("/api/machines/{machine_id}/request-mixcare")
def machine_request_mixcare(machine_id: str, body: dict, db: Session = Depends(get_session)):
    """Machine vraagt MIXCARE aan — maakt een admin-melding aan, activeert NIET direct."""
    years = int(body.get("years", 3))
    if years not in (3, 4, 5):
        raise HTTPException(status_code=400, detail="MIXCARE is 3, 4 of 5 jaar")
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    if not machine.installation_date:
        raise HTTPException(status_code=400, detail="Installatiedatum niet bekend — neem contact op met MIXMATE")
    days_since = (date.today() - machine.installation_date).days
    if days_since > 30:
        raise HTTPException(status_code=400, detail=f"MIXCARE aanvragen is alleen mogelijk binnen 30 dagen na installatie ({days_since} dagen geleden)")
    customer = db.get(Customer, machine.customer_id) if machine.customer_id else None
    ticket = SupportTicket(
        customer_id   = machine.customer_id or 0,
        ticket_type   = "mixcare",
        status        = "open",
        category      = "MIXCARE aanvraag",
        urgency       = "normaal",
        description   = f"MIXCARE {years} jaar aangevraagd via de machine.\nMachine: {machine.name} ({machine.machine_id})\nKlant: {customer.name if customer else '—'} ({customer.email if customer else '—'})",
    )
    db.add(ticket); db.commit(); db.refresh(ticket)
    return {"ok": True, "pending": True, "ticket_id": ticket.id}


@app.post("/api/machines/{machine_id}/warranty/set-installation-date")
def machine_set_installation_date(machine_id: str, body: dict, db: Session = Depends(get_session)):
    """Aangeroepen door de Pompmodule vanuit de monteurswizard."""
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    raw_install = body.get("installation_date")
    raw_warranty = body.get("warranty_start")
    if raw_install:
        machine.installation_date = date.fromisoformat(str(raw_install))
    if raw_warranty:
        machine.warranty_start = date.fromisoformat(str(raw_warranty))
    elif raw_install and not machine.warranty_start:
        machine.warranty_start = date.fromisoformat(str(raw_install))
    if not machine.warranty_years or machine.warranty_years < 2:
        machine.warranty_years = 2
        machine.warranty_type = "factory"
    db.add(machine); db.commit()
    return {"ok": True}


@app.post("/api/account/warranty/request-mixcare")
def request_mixcare(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Klant vraagt MIXCARE aan via portaal — maakt een admin-melding aan, activeert NIET direct."""
    machine_id = body.get("machine_id", "")
    years = int(body.get("years", 3))
    if years not in (3, 4, 5):
        raise HTTPException(status_code=400, detail="MIXCARE is 3, 4 of 5 jaar")
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id, Machine.customer_id == customer_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    if not machine.installation_date:
        raise HTTPException(status_code=400, detail="Installatiedatum niet bekend — neem contact op met MIXMATE")
    days_since = (date.today() - machine.installation_date).days
    if days_since > 30:
        raise HTTPException(status_code=400, detail=f"MIXCARE aanvragen is alleen mogelijk binnen 30 dagen na installatie ({days_since} dagen geleden)")
    customer = db.get(Customer, customer_id)
    ticket = SupportTicket(
        customer_id   = customer_id,
        ticket_type   = "mixcare",
        status        = "open",
        category      = "MIXCARE aanvraag",
        urgency       = "normaal",
        description   = f"MIXCARE {years} jaar aangevraagd via het klantportaal.\nMachine: {machine.name} ({machine.machine_id})\nKlant: {customer.name if customer else '—'} ({customer.email if customer else '—'})",
    )
    db.add(ticket); db.commit(); db.refresh(ticket)
    return {"ok": True, "pending": True, "ticket_id": ticket.id}


@app.get("/api/account/warranty")
def customer_warranty(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Garantiestatus voor alle machines van de ingelogde klant."""
    machines = db.exec(select(Machine).where(Machine.customer_id == customer_id)).all()
    return [{"machine_id": m.machine_id, "name": m.name, **_warranty_info(m)} for m in machines]


def _warranty_info(machine: "Machine") -> dict:
    today = date.today()
    start = machine.warranty_start
    years = machine.warranty_years or 2
    w_type = machine.warranty_type or "factory"
    if start:
        end = date(start.year + years, start.month, start.day)
        days_left = (end - today).days
        active = days_left >= 0
    else:
        end = None
        days_left = None
        active = False
    install = machine.installation_date
    mixcare_eligible = (
        install is not None and
        (today - install).days <= 30 and
        w_type == "factory"
    )
    pump_count = machine.pump_count or 0
    return {
        "installation_date": install.isoformat() if install else None,
        "warranty_start": start.isoformat() if start else None,
        "warranty_end": end.isoformat() if end else None,
        "warranty_years": years,
        "warranty_type": w_type,
        "days_left": days_left,
        "active": active,
        "mixcare_eligible": mixcare_eligible,
        "mixcare_days_remaining": max(0, 30 - (today - install).days) if install else None,
        "model": machine.model or "",
        "pump_count": pump_count,
    }


@app.post("/api/admin/machines/{machine_id}/maintenance-token")
async def admin_create_maintenance_token(
    machine_id: str,
    _: int = Depends(verify_admin_user),
    db: Session = Depends(get_session),
):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    token = create_maintenance_token(machine_id)
    url = f"{PORTAL_URL}/onderhoud/{token}"
    return {
        "token": token,
        "url": url,
        "expires_hours": 8,
        "machine_name": machine.name or machine_id,
    }

@app.get("/api/maintenance/{token}/status")
async def maintenance_status(token: str, db: Session = Depends(get_session)):
    machine_id = verify_maintenance_token(token)
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    customer = db.get(Customer, machine.customer_id) if machine.customer_id else None
    return {
        "machine_id": machine_id,
        "machine_name": machine.name or machine_id,
        "online": machine_id in connected_machines,
        "customer_name": customer.name if customer else None,
    }

@app.post("/api/maintenance/{token}/proxy")
async def maintenance_proxy(token: str, body: dict):
    machine_id = verify_maintenance_token(token)
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(status_code=503, detail="Machine is offline")
    method = body.get("method", "GET")
    path   = body.get("path", "/")
    data   = body.get("body")
    result = await conn.request({
        "type":   "http_proxy",
        "method": method,
        "path":   path,
        "body":   data,
    }, timeout=20)
    status = result.get("status", 200)
    data_out = result.get("data")
    if status >= 400:
        raise HTTPException(status_code=status, detail=data_out.get("detail", "Fout") if isinstance(data_out, dict) else "Fout")
    return data_out if data_out is not None else {}


@app.post("/api/admin/customers/{customer_id}/reset-password")
async def admin_reset_password(customer_id: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    customer = db.get(Customer, customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Klant niet gevonden")
    temp_password = secrets.token_urlsafe(10)
    customer.password_hash = hash_password(temp_password)
    customer.must_change_password = True
    db.add(customer)
    db.commit()
    body = (
        f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
        f"letter-spacing:-0.5px;'>Tijdelijk wachtwoord</h2>"
        f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;line-height:1.6;'>"
        f"Hallo {customer.name or customer.email}, uw wachtwoord is gereset door MIXMATE. "
        f"Gebruik het onderstaande tijdelijke wachtwoord om in te loggen. "
        f"U wordt daarna direct gevraagd een nieuw wachtwoord in te stellen.</p>"
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
        " style='background:#f5f5f7;border-radius:16px;margin:0 0 20px;'><tr>"
        "<td style='padding:24px;text-align:center;'>"
        "<p style='margin:0 0 8px;font-size:11px;font-weight:700;color:#6e6e73;"
        "text-transform:uppercase;letter-spacing:1.5px;'>Tijdelijk wachtwoord</p>"
        f"<p style='margin:0;font-size:28px;font-weight:700;color:#1d1d1f;"
        f"letter-spacing:2px;font-family:Courier New,Courier,monospace;'>{temp_password}</p>"
        "</td></tr></table>"
        "<p style='margin:0 0 20px;font-size:13px;color:#aeaeb2;line-height:1.6;'>"
        "Heeft u dit niet verwacht? Neem dan contact op met MIXMATE.</p>"
        + _email_button(f"{PORTAL_URL}/login", "Inloggen →")
    )
    await _resend(customer.email, "Uw wachtwoord is gereset — MIXMATE", _email_html(body))
    return {"ok": True}

@app.get("/api/admin/newsletter/subscribers")
def admin_newsletter_subscribers(_: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    subs = db.exec(select(Customer).where(Customer.newsletter_subscribed == True)).all()
    return {"count": len(subs), "subscribers": [{"name": c.name, "email": c.email} for c in subs]}

@app.post("/api/admin/newsletter/send")
async def admin_newsletter_send(body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    subject = (body.get("subject") or "").strip()
    content = (body.get("content") or "").strip()
    if not subject or not content:
        raise HTTPException(status_code=400, detail="Onderwerp en inhoud zijn verplicht")
    subs = db.exec(select(Customer).where(Customer.newsletter_subscribed == True)).all()
    if not subs:
        raise HTTPException(status_code=400, detail="Geen abonnees gevonden")
    content_html = content.replace("\n\n", "</p><p style='margin:0 0 14px;font-size:15px;color:#1d1d1f;line-height:1.7;'>").replace("\n", "<br>")
    unsubscribe_note = (
        "<p style='margin:24px 0 0;font-size:12px;color:#aeaeb2;line-height:1.6;'>"
        "U ontvangt deze e-mail omdat u zich heeft aangemeld voor de MIXMATE nieuwsbrief. "
        "U kunt zich afmelden via het <a href='https://portaal.mixmate.nl/account' "
        "style='color:#aeaeb2;'>MIXMATE portaal</a>.</p>"
    )
    email_body = (
        f"<p style='margin:0 0 14px;font-size:15px;color:#1d1d1f;line-height:1.7;'>{content_html}</p>"
        + unsubscribe_note
    )
    sent = 0
    failed = 0
    for c in subs:
        try:
            await _resend(c.email, subject, _email_html(email_body))
            sent += 1
        except Exception as exc:
            print(f"[NEWSLETTER FAIL] {c.email}: {exc}", flush=True)
            failed += 1
    db.add(NewsletterSend(subject=subject, content=content, sent_count=sent, failed_count=failed))
    db.commit()
    return {"sent": sent, "failed": failed}

@app.get("/api/admin/newsletter/history")
def admin_newsletter_history(_: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    sends = db.exec(select(NewsletterSend).order_by(NewsletterSend.sent_at.desc()).limit(50)).all()
    return [s.model_dump() for s in sends]

@app.get("/api/admin/tickets")
def admin_list_tickets(customer_id: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    tickets = db.exec(select(SupportTicket).order_by(SupportTicket.created_at.desc())).all()
    customers = {c.id: c for c in db.exec(select(Customer)).all()}
    result = []
    for t in tickets:
        d = _ticket_dict(t)
        c = customers.get(t.customer_id)
        d["customer_name"]  = c.name  if c else ""
        d["customer_email"] = c.email if c else ""
        responses = db.exec(select(TicketResponse).where(TicketResponse.ticket_id == t.id)).all()
        d["response_count"] = len(responses)
        result.append(d)
    return result

@app.patch("/api/admin/tickets/{ticket_id}")
async def admin_update_ticket(ticket_id: int, body: dict, customer_id: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket niet gevonden")
    if "status"           in body: ticket.status           = body["status"]
    if "appointment_note" in body: ticket.appointment_note = body["appointment_note"]
    if "appointment_at"   in body:
        ticket.appointment_at = datetime.fromisoformat(body["appointment_at"]) if body["appointment_at"] else None
    db.add(ticket)
    db.commit()

    # Stuur e-mail naar klant als afspraak wordt ingepland
    if "appointment_at" in body and body["appointment_at"]:
        klant = db.get(Customer, ticket.customer_id)
        if klant:
            afspraak_dt  = datetime.fromisoformat(body["appointment_at"])
            _DAGEN   = ['Maandag','Dinsdag','Woensdag','Donderdag','Vrijdag','Zaterdag','Zondag']
            _MAANDEN = ['januari','februari','maart','april','mei','juni','juli','augustus','september','oktober','november','december']
            afspraak_str = f"{_DAGEN[afspraak_dt.weekday()]} {afspraak_dt.day} {_MAANDEN[afspraak_dt.month - 1]} om {afspraak_dt.strftime('%H:%M')}"
            note_html    = (
                f"<p style='margin:12px 0 0;font-size:14px;color:#374151;line-height:1.6;'>"
                f"{body.get('appointment_note','')}</p>"
                if body.get("appointment_note") else ""
            )
            email_body = (
                f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
                f"letter-spacing:-0.5px;'>Afspraak bevestigd</h2>"
                f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;line-height:1.6;'>"
                f"Hallo {klant.name}, er is een afspraak voor u ingepland.</p>"
                "<table width='100%' cellpadding='0' cellspacing='0' role='presentation'"
                " style='background:#f0f6ff;border-radius:16px;margin:0 0 20px;'><tr>"
                "<td style='padding:24px;text-align:center;'>"
                "<p style='margin:0 0 8px;font-size:11px;font-weight:700;color:#007aff;"
                "text-transform:uppercase;letter-spacing:1.5px;'>Afspraakmomment</p>"
                f"<p style='margin:0;font-size:24px;font-weight:700;color:#1d1d1f;"
                f"letter-spacing:-0.5px;'>{afspraak_str}</p>"
                + note_html +
                "</td></tr></table>"
                + _email_button("https://portaal.mixmate.nl/meldingen", "Voortgang bekijken →")
            )
            await _resend(klant.email, "Afspraak bevestigd — MIXMATE", _email_html(email_body))

    return _ticket_dict(ticket)

@app.delete("/api/admin/tickets/{ticket_id}")
def admin_delete_ticket(ticket_id: int, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket niet gevonden")
    db.exec(delete(TicketResponse).where(TicketResponse.ticket_id == ticket_id))
    db.delete(ticket)
    db.commit()
    return {"ok": True}

@app.post("/api/admin/tickets/{ticket_id}/responses")
async def admin_add_response(ticket_id: int, body: dict, customer_id: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket niet gevonden")
    admin = db.get(Customer, customer_id)
    response = TicketResponse(
        ticket_id   = ticket_id,
        author_name = admin.name if admin else "MIXMATE",
        message     = body.get("message", "").strip(),
        is_admin    = True,
    )
    if not response.message:
        raise HTTPException(status_code=400, detail="Bericht mag niet leeg zijn")
    db.add(response)
    db.commit()
    db.refresh(response)

    # E-mail naar klant
    klant = db.get(Customer, ticket.customer_id)
    if klant:
        portal_link = "https://portaal.mixmate.nl/meldingen"
        email_body = (
            f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
            f"letter-spacing:-0.5px;'>Bericht van MIXMATE</h2>"
            f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;line-height:1.6;'>"
            f"Hallo {klant.name}, u heeft een nieuw bericht ontvangen.</p>"
            "<div style='background:#f5f5f7;border-radius:14px;padding:20px;margin-bottom:20px;"
            "border-left:3px solid #1d1d1f;'>"
            f"<p style='margin:0;font-size:15px;color:#1d1d1f;line-height:1.7;"
            f"white-space:pre-wrap;'>{response.message}</p>"
            "</div>"
            + _email_button(portal_link, "Bekijk in portaal →")
        )
        await _resend(klant.email, "Bericht van MIXMATE", _email_html(email_body))

    return {"id": response.id, "author_name": response.author_name, "message": response.message, "is_admin": True, "created_at": response.created_at.isoformat()}


@app.post("/api/offerte")
async def submit_offerte_website(body: dict, db: Session = Depends(get_session)):
    """Publiek endpoint — offerte-aanvragen via de Shopify website (geen auth vereist)."""
    import traceback
    try:
        return await _do_offerte(body, db)
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[OFFERTE ERROR] {exc}\n{traceback.format_exc()}", flush=True)
        raise HTTPException(status_code=500, detail=str(exc))

async def _do_offerte(body: dict, db):
    name  = (body.get("name")  or "").strip()
    email = (body.get("email") or "").strip().lower()
    if not name or not email:
        raise HTTPException(status_code=400, detail="Naam en e-mailadres zijn verplicht")

    # Zoek of maak een klantrecord (zonder wachtwoord — alleen voor tracking)
    customer = db.exec(select(Customer).where(Customer.email == email)).first()
    if not customer:
        customer = Customer(email=email, name=name, password_hash="")
        db.add(customer)
        db.commit()
        db.refresh(customer)

    lines = [
        f"Naam: {name}",
        f"E-mail: {email}",
    ]
    if body.get("company"):   lines.append(f"Bedrijf: {body['company']}")
    if body.get("phone"):     lines.append(f"Telefoon: {body['phone']}")
    if body.get("cocktails"): lines.append(f"Al cocktails: {body['cocktails']}")
    if body.get("model"):     lines.append(f"Machine: {body['model']}")
    if body.get("pumps"):     lines.append(f"Aantal ingrediënten: {body['pumps']}")
    if body.get("message"):   lines.append(f"\nOpmerkingen:\n{body['message']}")

    ticket = SupportTicket(
        customer_id  = customer.id,
        ticket_type  = "offerte",
        machine_name = body.get("model", ""),
        category     = "Offerte aanvraag",
        description  = "\n".join(lines),
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    # Notificatie-e-mail naar info@mixmate.nl
    model_line = f" &mdash; {body['model']}" if body.get("model") else ""
    rows = (
        _email_info_row("Naam",    name)
        + _email_info_row("E-mail",  email)
        + (_email_info_row("Bedrijf", body["company"])  if body.get("company")  else "")
        + (_email_info_row("Telefoon", body["phone"])   if body.get("phone")    else "")
        + (_email_info_row("Machine",  body["model"])   if body.get("model")    else "")
        + (_email_info_row("Ingrediënten", body["pumps"]) if body.get("pumps") else "")
    )
    email_body = (
        f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
        f"letter-spacing:-0.5px;'>Nieuwe offerte-aanvraag #{ticket.id}</h2>"
        f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;'>Via mixmate.nl</p>"
        f"<table width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;"
        f"margin-bottom:20px;'>{rows}</table>"
        + (
            f"<div style='background:#f5f5f7;border-radius:14px;padding:18px;margin-bottom:20px;'>"
            f"<p style='margin:0 0 8px;font-size:11px;font-weight:700;color:#6e6e73;"
            f"text-transform:uppercase;letter-spacing:1px;'>Opmerkingen</p>"
            f"<p style='margin:0;font-size:14px;color:#1d1d1f;line-height:1.6;"
            f"white-space:pre-wrap;'>{body['message']}</p></div>"
            if body.get("message") else ""
        )
        + _email_button("https://portaal.mixmate.nl/admin", "Bekijk in portaal →")
    )
    await _resend(
        "info@mixmate.nl",
        f"Nieuwe offerte-aanvraag #{ticket.id}",
        _email_html(email_body),
        reply_to=email,
    )
    return {"ok": True, "ticket_id": ticket.id}


@app.post("/api/machines/{machine_id}/trigger-update")
async def trigger_update(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(status_code=503, detail="Machine is offline")
    await conn.send({"type": "trigger_update"})
    return {"ok": True}


# ── Spoelroutine ──────────────────────────────────────────────────────────────

@app.post("/api/machines/{machine_id}/flush")
async def flush_machine(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    conn = _get_conn(machine_id, customer_id, db)
    pumps = body.get("pumps", [])   # [{"slot": 1, "duration": 14}, ...]
    if not pumps:
        raise HTTPException(status_code=400, detail="Geen leidingen geselecteerd")
    total_timeout = sum(p.get("duration", 10) for p in pumps) + len(pumps) * 2 + 30
    await conn.request({"type": "flush_pumps", "pumps": pumps}, timeout=total_timeout)
    slots = [p["slot"] for p in pumps]
    durations = {str(p["slot"]): p["duration"] for p in pumps}
    db.add(FlushLog(
        machine_id=machine_id,
        pump_slots=json.dumps(slots),
        durations_json=json.dumps(durations),
        flushed_by=customer_id,
    ))
    db.commit()
    return {"ok": True}

@app.get("/api/machines/{machine_id}/flush-status")
async def get_flush_status(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    conn = connected_machines.get(machine_id)
    if not conn:
        return {"active": False, "offline": True}
    try:
        return await conn.request({"type": "get_flush_status"}, timeout=5)
    except Exception:
        return {"active": False}

@app.get("/api/machines/{machine_id}/cooldown-status")
async def get_cooldown_status(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    conn = connected_machines.get(machine_id)
    if not conn:
        return []
    try:
        return await conn.request({"type": "get_cooldown_status"}, timeout=5)
    except Exception:
        return []

@app.get("/api/machines/{machine_id}/block-status")
async def get_block_status(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    conn = connected_machines.get(machine_id)
    if not conn:
        return {"blocked": False, "offline": True}
    try:
        return await conn.request({"type": "get_block_status"}, timeout=5)
    except Exception:
        return {"blocked": False}

@app.post("/api/machines/{machine_id}/block")
async def block_machine(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404)
    machine.blocked = True
    machine.blocked_by = "customer"
    machine.blocked_reason = ""
    db.add(machine); db.commit()
    conn = _get_conn(machine_id, customer_id, db)
    return await conn.request({"type": "block_machine", "blocked_by": "customer"}, timeout=5)

@app.post("/api/machines/{machine_id}/unblock")
async def unblock_machine(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404)
    if machine.blocked and machine.blocked_by == "admin":
        raise HTTPException(status_code=403, detail="Machine is geblokkeerd door MIXMATE en kan niet worden ontgrendeld via het portaal.")
    machine.blocked = False
    machine.blocked_by = ""
    machine.blocked_reason = ""
    db.add(machine); db.commit()
    conn = _get_conn(machine_id, customer_id, db)
    return await conn.request({"type": "unblock_machine"}, timeout=5)

@app.get("/api/machines/{machine_id}/demo-status")
async def get_demo_status(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    conn = _get_conn(machine_id, customer_id, db)
    return await conn.request({"type": "get_demo_status"}, timeout=5)

@app.post("/api/machines/{machine_id}/demo/exit-slideshow")
async def exit_demo_slideshow(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    conn = _get_conn(machine_id, customer_id, db)
    return await conn.request({"type": "exit_demo_slideshow"}, timeout=5)

@app.post("/api/machines/{machine_id}/demo/activate")
async def activate_demo(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    conn = _get_conn(machine_id, customer_id, db)
    return await conn.request({"type": "activate_demo"}, timeout=30)

@app.post("/api/machines/{machine_id}/demo/deactivate")
async def deactivate_demo(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    conn = _get_conn(machine_id, customer_id, db)
    return await conn.request({"type": "deactivate_demo"}, timeout=15)

@app.get("/api/admin/machines/{machine_id}/demo-status")
async def admin_get_demo_status(machine_id: str, _: int = Depends(verify_admin_user)):
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(status_code=503, detail="Machine is offline")
    return await conn.request({"type": "get_demo_status"}, timeout=5)

@app.post("/api/admin/machines/{machine_id}/demo/activate")
async def admin_activate_demo(machine_id: str, _: int = Depends(verify_admin_user)):
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(status_code=503, detail="Machine is offline")
    return await conn.request({"type": "activate_demo"}, timeout=30)

@app.post("/api/admin/machines/{machine_id}/demo/deactivate")
async def admin_deactivate_demo(machine_id: str, _: int = Depends(verify_admin_user)):
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(status_code=503, detail="Machine is offline")
    return await conn.request({"type": "deactivate_demo"}, timeout=15)

@app.get("/api/machines/{machine_id}/flush-log")
def get_flush_log(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    logs = db.exec(
        select(FlushLog).where(FlushLog.machine_id == machine_id)
        .order_by(FlushLog.flushed_at.desc()).limit(25)
    ).all()
    return [{"id": l.id, "flushed_at": l.flushed_at.isoformat(),
             "pump_slots": json.loads(l.pump_slots or "[]"),
             "durations": json.loads(l.durations_json or "{}")} for l in logs]

@app.get("/api/machines/{machine_id}/pours")
async def get_machine_pours(machine_id: str, date: str = None, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    conn = _get_conn(machine_id, customer_id, db)
    msg = {"type": "get_pours"}
    if date:
        msg["date"] = date
    result = await conn.request(msg, timeout=8)
    return result.get("pours", [])

@app.get("/api/machines/{machine_id}/pour-stats")
async def get_machine_pour_stats(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    conn = _get_conn(machine_id, customer_id, db)
    result = await conn.request({"type": "get_pour_stats"}, timeout=8)
    return result

@app.get("/api/machines/{machine_id}/flush-schedule")
def get_flush_schedule(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    schedule = db.exec(select(FlushSchedule).where(FlushSchedule.machine_id == machine_id)).first()
    info = _flush_info(machine_id, db)
    if not schedule:
        return {"enabled": False, "day_of_week": 0, **info}
    return {"enabled": schedule.enabled, "day_of_week": schedule.day_of_week, **info}

@app.patch("/api/machines/{machine_id}/flush-schedule")
def update_flush_schedule(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    schedule = db.exec(select(FlushSchedule).where(FlushSchedule.machine_id == machine_id)).first()
    if not schedule:
        schedule = FlushSchedule(machine_id=machine_id)
        db.add(schedule)
    if "enabled" in body:
        schedule.enabled = bool(body["enabled"])
    if "day_of_week" in body:
        schedule.day_of_week = int(body["day_of_week"])
    db.commit()
    return {"enabled": schedule.enabled, "day_of_week": schedule.day_of_week}

# ── Team beheer ───────────────────────────────────────────────────────────────

@app.get("/api/machines/{machine_id}/members")
def get_members(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db, owner_only=True)
    members = db.exec(select(MachineMember).where(MachineMember.machine_id == machine_id)).all()
    result = []
    for m in members:
        c = db.get(Customer, m.customer_id)
        result.append({"id": m.id, "name": c.name if c else "?", "email": c.email if c else "?",
                       "role": m.role, "added_at": m.added_at.isoformat()})
    return result

@app.post("/api/machines/{machine_id}/members")
def add_member(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db, owner_only=True)
    email = (body.get("email") or "").strip().lower()
    role  = body.get("role", "staff")
    new_customer = db.exec(select(Customer).where(Customer.email == email)).first()
    if not new_customer:
        raise HTTPException(status_code=404, detail="Geen account gevonden met dit e-mailadres")
    if new_customer.id == customer_id:
        raise HTTPException(status_code=400, detail="Je kunt jezelf niet toevoegen")
    if db.exec(select(MachineMember).where(MachineMember.machine_id == machine_id, MachineMember.customer_id == new_customer.id)).first():
        raise HTTPException(status_code=409, detail="Deze persoon heeft al toegang")
    member = MachineMember(machine_id=machine_id, customer_id=new_customer.id, role=role)
    db.add(member)
    db.commit()
    db.refresh(member)
    return {"id": member.id, "name": new_customer.name, "email": new_customer.email,
            "role": member.role, "added_at": member.added_at.isoformat()}

@app.patch("/api/machines/{machine_id}/members/{member_id}")
def update_member_role(machine_id: str, member_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db, owner_only=True)
    member = db.exec(select(MachineMember).where(MachineMember.id == member_id, MachineMember.machine_id == machine_id)).first()
    if not member:
        raise HTTPException(status_code=404)
    member.role = body.get("role", member.role)
    db.add(member)
    db.commit()
    return {"ok": True}

@app.delete("/api/machines/{machine_id}/members/{member_id}")
def remove_member(machine_id: str, member_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db, owner_only=True)
    member = db.exec(select(MachineMember).where(MachineMember.id == member_id, MachineMember.machine_id == machine_id)).first()
    if not member:
        raise HTTPException(status_code=404)
    db.delete(member)
    db.commit()
    return {"ok": True}

# ── Receptvergrendeling ───────────────────────────────────────────────────────

@app.get("/api/machines/{machine_id}/locks")
def get_locks(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db)
    locks = db.exec(select(RecipeLock).where(RecipeLock.machine_id == machine_id)).all()
    return [l.recipe_id for l in locks]

@app.post("/api/machines/{machine_id}/recipes/{recipe_id}/lock")
def lock_recipe(machine_id: str, recipe_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db, owner_only=True)
    if not db.exec(select(RecipeLock).where(RecipeLock.machine_id == machine_id, RecipeLock.recipe_id == recipe_id)).first():
        db.add(RecipeLock(machine_id=machine_id, recipe_id=recipe_id))
        db.commit()
    return {"locked": True}

@app.delete("/api/machines/{machine_id}/recipes/{recipe_id}/lock")
def unlock_recipe(machine_id: str, recipe_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _check_machine_access(machine_id, customer_id, db, owner_only=True)
    lock = db.exec(select(RecipeLock).where(RecipeLock.machine_id == machine_id, RecipeLock.recipe_id == recipe_id)).first()
    if lock:
        db.delete(lock)
        db.commit()
    return {"locked": False}

# ── Admin (alleen voor jou, wachtwoord-gebaseerd) ────────────────────────────

@app.get("/api/internal/customers")
def admin_list_customers(_=Depends(verify_admin), db: Session = Depends(get_session)):
    customers = db.exec(select(Customer)).all()
    return [{"id": c.id, "email": c.email, "name": c.name, "created_at": c.created_at} for c in customers]

@app.post("/api/internal/customers")
def admin_create_customer(body: dict, _=Depends(verify_admin), db: Session = Depends(get_session)):
    email    = (body.get("email") or "").strip().lower()
    name     = body.get("name") or ""
    password = body.get("password") or secrets.token_urlsafe(12)

    if db.exec(select(Customer).where(Customer.email == email)).first():
        raise HTTPException(status_code=409, detail="E-mailadres al in gebruik")

    customer = Customer(email=email, name=name, password_hash=hash_password(password), email_verified=True)
    db.add(customer)
    db.commit()
    db.refresh(customer)
    return {"id": customer.id, "email": customer.email, "name": customer.name, "password": password}

@app.delete("/api/internal/customers/{customer_id}")
def admin_delete_customer(customer_id: int, _=Depends(verify_admin), db: Session = Depends(get_session)):
    customer = db.get(Customer, customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    db.delete(customer)
    db.commit()
    return {"ok": True}

# ── Machines API ──────────────────────────────────────────────────────────────

@app.get("/api/machines")
def list_machines(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    owned = db.exec(select(Machine).where(Machine.customer_id == customer_id)).all()
    memberships = db.exec(select(MachineMember).where(MachineMember.customer_id == customer_id)).all()
    member_ids = [m.machine_id for m in memberships]
    shared = db.exec(select(Machine).where(Machine.machine_id.in_(member_ids))).all() if member_ids else []
    all_machines = {m.machine_id: m for m in owned + shared}
    return [{**_machine_dict(m), "online": m.machine_id in connected_machines, **_flush_info(m.machine_id, db)} for m in all_machines.values()]

@app.post("/api/machines/pair")
async def pair_machine(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    code    = str(body.get("code", "")).strip()
    machine = db.exec(select(Machine).where(Machine.pair_code == code)).first()

    if not machine:
        raise HTTPException(status_code=404, detail="Koppelcode niet gevonden")
    if machine.paired and machine.customer_id != customer_id:
        raise HTTPException(status_code=409, detail="Machine al gekoppeld aan een ander account")
    if datetime.utcnow() > machine.pair_code_expires:
        raise HTTPException(status_code=410, detail="Koppelcode verlopen — herstart de machine")

    machine.paired      = True
    machine.customer_id = customer_id
    machine.pair_code   = str(secrets.randbelow(900000) + 100000)
    machine.pair_code_expires = datetime.utcnow() + timedelta(hours=24)
    db.add(machine)
    db.commit()
    db.refresh(machine)

    conn = connected_machines.get(machine.machine_id)
    if conn:
        customer = db.get(Customer, customer_id)
        asyncio.create_task(conn.send({
            "type":          "paired",
            "customer_id":   customer_id,
            "account_name":  customer.name  if customer else "",
            "account_email": customer.email if customer else "",
        }))

    return _machine_dict(machine)

@app.patch("/api/machines/{machine_id}")
def rename_machine(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id, Machine.customer_id == customer_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    if "name" in body:
        machine.name = body["name"]
    if "serial_number" in body:
        if machine.serial_number_confirmed:
            raise HTTPException(status_code=409, detail="Serienummer is bevestigd door de machine en kan niet meer worden gewijzigd")
        machine.serial_number = body["serial_number"]
    db.add(machine)
    db.commit()
    return _machine_dict(machine)

@app.delete("/api/machines/{machine_id}")
def delete_machine(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id, Machine.customer_id == customer_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    # Verbreek actieve WebSocket-verbinding als de machine online is
    conn = connected_machines.pop(machine_id, None)
    if conn:
        try:
            asyncio.create_task(conn.ws.close())
        except Exception:
            pass
    db.delete(machine)
    db.commit()
    return {"ok": True}

@app.post("/api/machines/{machine_id}/unpair")
def machine_self_unpair(machine_id: str, db: Session = Depends(get_session)):
    """Machine kan zichzelf ontkoppelen zonder klant-token."""
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    machine.paired      = False
    machine.customer_id = None
    machine.name        = "Mijn Machine"
    db.add(machine)
    # Verwijder ook alle leden-koppelingen zodat medewerkers de machine niet meer zien
    members = db.exec(select(MachineMember).where(MachineMember.machine_id == machine_id)).all()
    for m in members:
        db.delete(m)
    db.commit()
    return {"ok": True}


@app.post("/api/machines/{machine_id}/factory-reset")
def machine_factory_reset(machine_id: str, db: Session = Depends(get_session)):
    """
    Volledige fabrieksreset vanuit de machine zelf.
    - Ontkoppelt van klant
    - Verwijdert alle leden-koppelingen
    - Verwijdert flush-logs, recipe-locks, flush-schedule
    - Genereert nieuwe koppelcode
    Machine blijft geregistreerd (hardware verandert niet).
    """
    import secrets, string
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Niet gevonden")

    # Ontkoppel van klant
    machine.paired      = False
    machine.customer_id = None
    machine.name        = "Mijn Machine"
    # Nieuwe koppelcode genereren
    machine.pair_code         = "".join(secrets.choice(string.digits) for _ in range(6))
    machine.pair_code_expires = datetime.utcnow().replace(year=datetime.utcnow().year + 10)
    db.add(machine)

    # Verwijder alle leden-koppelingen
    members = db.exec(select(MachineMember).where(MachineMember.machine_id == machine_id)).all()
    for m in members:
        db.delete(m)

    # Verwijder flush-logs
    flush_logs = db.exec(select(FlushLog).where(FlushLog.machine_id == machine_id)).all()
    for fl in flush_logs:
        db.delete(fl)

    # Verwijder recipe-locks
    locks = db.exec(select(RecipeLock).where(RecipeLock.machine_id == machine_id)).all()
    for l in locks:
        db.delete(l)

    # Verwijder flush-schedule
    schedule = db.exec(select(FlushSchedule).where(FlushSchedule.machine_id == machine_id)).first()
    if schedule:
        db.delete(schedule)

    db.commit()
    return {"ok": True, "new_pair_code": machine.pair_code}

# ── Doorstuur-API (portaal → machine) ────────────────────────────────────────

def _check_machine_access(machine_id: str, customer_id: int, db: Session, owner_only: bool = False) -> Machine:
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    if not machine:
        raise HTTPException(status_code=404, detail="Machine niet gevonden")
    is_owner = machine.customer_id == customer_id
    if owner_only and not is_owner:
        raise HTTPException(status_code=403, detail="Alleen de eigenaar kan dit uitvoeren")
    if not is_owner:
        member = db.exec(select(MachineMember).where(
            MachineMember.machine_id == machine_id,
            MachineMember.customer_id == customer_id,
        )).first()
        if not member:
            raise HTTPException(status_code=404, detail="Machine niet gevonden")
    return machine

def _get_conn(machine_id: str, customer_id: int, db: Session) -> MachineConnection:
    _check_machine_access(machine_id, customer_id, db)
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(status_code=503, detail="Machine is offline")
    return conn

@app.get("/api/machines/{machine_id}/status")
def machine_status(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    machine = _check_machine_access(machine_id, customer_id, db)
    return {**_machine_dict(machine), "online": machine_id in connected_machines}

@app.get("/api/machines/{machine_id}/recipes")
async def get_recipes(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_recipes"})

@app.get("/api/machines/{machine_id}/pumps")
async def get_pumps(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_pumps"})

@app.get("/api/machines/{machine_id}/settings")
async def get_settings(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_settings"})

@app.post("/api/machines/{machine_id}/settings")
async def update_settings(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "update_settings", "data": body})

@app.get("/api/machines/{machine_id}/info")
async def get_machine_info(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_info"})

# ── Recepten relay ────────────────────────────────────────────────────────────

@app.post("/api/machines/{machine_id}/recipes")
async def create_recipe(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "create_recipe", "data": body})

@app.patch("/api/machines/{machine_id}/recipes/{recipe_id}")
async def update_recipe(machine_id: str, recipe_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    if db.exec(select(RecipeLock).where(RecipeLock.machine_id == machine_id, RecipeLock.recipe_id == recipe_id)).first():
        raise HTTPException(status_code=423, detail="Dit recept is vergrendeld door de eigenaar")
    return await _get_conn(machine_id, customer_id, db).request({"type": "update_recipe", "id": recipe_id, "data": body})

@app.delete("/api/machines/{machine_id}/recipes/{recipe_id}")
async def delete_recipe(machine_id: str, recipe_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    if db.exec(select(RecipeLock).where(RecipeLock.machine_id == machine_id, RecipeLock.recipe_id == recipe_id)).first():
        raise HTTPException(status_code=423, detail="Dit recept is vergrendeld door de eigenaar")
    return await _get_conn(machine_id, customer_id, db).request({"type": "delete_recipe", "id": recipe_id})

# ── Ingrediënten relay ────────────────────────────────────────────────────────

@app.get("/api/machines/{machine_id}/ingredients")
async def get_ingredients(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_ingredients"})

@app.post("/api/machines/{machine_id}/ingredients")
async def create_ingredient(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "create_ingredient", "data": body})

@app.patch("/api/machines/{machine_id}/ingredients/{ingredient_id}")
async def update_ingredient(machine_id: str, ingredient_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "update_ingredient", "id": ingredient_id, "data": body})

@app.delete("/api/machines/{machine_id}/ingredients/{ingredient_id}")
async def delete_ingredient(machine_id: str, ingredient_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "delete_ingredient", "id": ingredient_id})

@app.post("/api/machines/{machine_id}/ingredients/{ingredient_id}/image")
async def upload_ingredient_image(machine_id: str, ingredient_id: int, file: UploadFile = File(...), customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    import base64
    data = await file.read()
    image_b64 = base64.b64encode(data).decode()
    return await _get_conn(machine_id, customer_id, db).request(
        {"type": "upload_ingredient_image", "id": ingredient_id, "image_b64": image_b64},
        timeout=30,
    )

@app.get("/api/machines/{machine_id}/ingredient-categories")
async def get_ingredient_categories(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_ingredient_categories"})

@app.post("/api/machines/{machine_id}/ingredient-categories")
async def create_ingredient_category(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "create_ingredient_category", "data": body})

@app.patch("/api/machines/{machine_id}/ingredient-categories/{cat_id}")
async def update_ingredient_category(machine_id: str, cat_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "update_ingredient_category", "id": cat_id, "data": body})

@app.delete("/api/machines/{machine_id}/ingredient-categories/{cat_id}")
async def delete_ingredient_category(machine_id: str, cat_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "delete_ingredient_category", "id": cat_id})

# ── Glazen relay ──────────────────────────────────────────────────────────────

@app.get("/api/machines/{machine_id}/glasses")
async def get_glasses(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_glasses"})

@app.post("/api/machines/{machine_id}/glasses")
async def create_glass(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "create_glass", "data": body})

@app.patch("/api/machines/{machine_id}/glasses/{glass_id}")
async def update_glass(machine_id: str, glass_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "update_glass", "id": glass_id, "data": body})

@app.delete("/api/machines/{machine_id}/glasses/{glass_id}")
async def delete_glass(machine_id: str, glass_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "delete_glass", "id": glass_id})

# ── Categorieën relay ─────────────────────────────────────────────────────────

@app.get("/api/machines/{machine_id}/categories")
async def get_categories(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_categories"})

@app.post("/api/machines/{machine_id}/categories")
async def create_category(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "create_category", "data": body})

@app.patch("/api/machines/{machine_id}/categories/{cat_id}")
async def update_category(machine_id: str, cat_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "update_category", "id": cat_id, "data": body})

@app.delete("/api/machines/{machine_id}/categories/{cat_id}")
async def delete_category(machine_id: str, cat_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "delete_category", "id": cat_id})

# ── Machine-backup (recepten/ingrediënten/glazen/categorieën) ─────────────────
# Recepten/ingrediënten/etc. staan lokaal op de machine (via websocket-relay hierboven),
# niet in de cloud-database. Een backup haalt dus een live snapshot op en bewaart die
# hier, zodat 'm ook nog bestaat als de oude machine allang is uitgeschakeld/verkocht.

@app.post("/api/machines/{machine_id}/backup")
async def create_machine_backup(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    machine = _check_machine_access(machine_id, customer_id, db)
    conn = _get_conn(machine_id, customer_id, db)

    data = {
        "ingredient_categories": (await conn.request({"type": "get_ingredient_categories"})).get("items", []),
        "ingredients":           (await conn.request({"type": "get_ingredients"})).get("items", []),
        "glasses":               (await conn.request({"type": "get_glasses"})).get("items", []),
        "categories":            (await conn.request({"type": "get_categories"})).get("items", []),
        "recipes":               (await conn.request({"type": "get_recipes"})).get("items", []),
    }

    backup = MachineBackup(
        customer_id=customer_id,
        source_machine_id=machine_id,
        source_machine_name=machine.name,
        data_json=json.dumps(data),
    )
    db.add(backup)
    db.commit()
    db.refresh(backup)

    return {
        "id": backup.id,
        "source_machine_id": backup.source_machine_id,
        "source_machine_name": backup.source_machine_name,
        "created_at": backup.created_at.isoformat(),
        "counts": {k: len(v) for k, v in data.items()},
    }

@app.get("/api/backups")
def list_machine_backups(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    backups = db.exec(
        select(MachineBackup)
        .where(MachineBackup.customer_id == customer_id)
        .order_by(MachineBackup.created_at.desc())
    ).all()
    result = []
    for b in backups:
        data = json.loads(b.data_json)
        result.append({
            "id": b.id,
            "source_machine_id": b.source_machine_id,
            "source_machine_name": b.source_machine_name,
            "created_at": b.created_at.isoformat(),
            "counts": {k: len(v) for k, v in data.items()},
        })
    return result

@app.delete("/api/backups/{backup_id}")
def delete_machine_backup(backup_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    backup = db.get(MachineBackup, backup_id)
    if not backup or backup.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="Backup niet gevonden")
    db.delete(backup)
    db.commit()
    return {"ok": True}

@app.post("/api/machines/{machine_id}/restore")
async def restore_machine_backup(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    backup = db.get(MachineBackup, body.get("backup_id"))
    if not backup or backup.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="Backup niet gevonden")

    _check_machine_access(machine_id, customer_id, db)
    conn = _get_conn(machine_id, customer_id, db)
    data = json.loads(backup.data_json)

    counts = {"ingredient_categories": 0, "ingredients": 0, "glasses": 0, "categories": 0, "recipes": 0}

    # Volgorde is belangrijk: recepten verwijzen naar ingrediënten/glazen/categorieën,
    # en ingrediënten verwijzen naar ingrediëntcategorieën. IDs verschillen altijd tussen
    # machines, dus we mappen oude → nieuwe id's terwijl we ze opnieuw aanmaken.

    ing_cat_map = {}
    for c in data.get("ingredient_categories", []):
        created = await conn.request({"type": "create_ingredient_category", "data": {
            "name": c["name"], "sort_order": c.get("sort_order", 0),
        }})
        ing_cat_map[c["id"]] = created.get("id")
        counts["ingredient_categories"] += 1

    ingredient_map = {}
    for i in data.get("ingredients", []):
        new_cat_id = ing_cat_map.get(i["ingredient_category_id"]) if i.get("ingredient_category_id") else None
        created = await conn.request({"type": "create_ingredient", "data": {
            "name": i["name"],
            "is_carbonated": i.get("is_carbonated", False),
            "image_url": i.get("image_url", ""),
            "ingredient_category_id": new_cat_id,
        }})
        ingredient_map[i["id"]] = created.get("id")
        counts["ingredients"] += 1

    glass_map = {}
    for g in data.get("glasses", []):
        created = await conn.request({"type": "create_glass", "data": {
            "name": g["name"], "volume_ml": g["volume_ml"], "sort_order": g.get("sort_order", 0),
        }})
        glass_map[g["id"]] = created.get("id")
        counts["glasses"] += 1

    cat_map = {}
    for c in data.get("categories", []):
        created = await conn.request({"type": "create_category", "data": {
            "name": c["name"], "sort_order": c.get("sort_order", 0),
        }})
        cat_map[c["id"]] = created.get("id")
        counts["categories"] += 1

    for r in data.get("recipes", []):
        new_ingredients = []
        for ri in r.get("ingredients", []):
            new_ing_id = ingredient_map.get(ri["ingredient_id"])
            if new_ing_id is None:
                continue
            new_ingredients.append({
                "ingredient_id": new_ing_id, "amount_ml": ri["amount_ml"], "order": ri.get("order", 0),
            })
        await conn.request({"type": "create_recipe", "data": {
            "name": r["name"],
            "description": r.get("description", ""),
            "category_id": cat_map.get(r["category_id"]) if r.get("category_id") else None,
            "glass_id": glass_map.get(r["glass_id"]) if r.get("glass_id") else None,
            "image_url": r.get("image_url", ""),
            "ingredients": new_ingredients,
        }})
        counts["recipes"] += 1

    return {"ok": True, "counts": counts}

# ── Personeelsfeest-tickets ───────────────────────────────────────────────────
# Website claimt een ticket (mail met QR); de portaal-app scant en valideert.
# QR-inhoud: MM1.<ticket-id>.<hmac16> — geen persoonsgegevens in de code zelf.

TICKET_SECRET          = os.getenv("TICKET_SECRET", "")
TICKET_ALLOWED_DOMAINS = {d.strip().lower() for d in os.getenv("TICKET_ALLOWED_DOMAINS", "*").split(",") if d.strip()}
TICKET_MAX_PER_EMAIL   = int(os.getenv("TICKET_MAX_PER_EMAIL", "5"))
PARTY_NAME             = os.getenv("PARTY_NAME", "Personeelsfeest")
PARTY_DATE             = os.getenv("PARTY_DATE", "")       # bijv. "vrijdag 12 december 2026, 19:00"
PARTY_LOCATION         = os.getenv("PARTY_LOCATION", "")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ticket_hits: dict[str, list[float]] = {}

def _rate_limited(key: str, limit: int, window: int = 3600) -> bool:
    now = time.time()
    hits = [t for t in _ticket_hits.get(key, []) if now - t < window]
    if len(hits) >= limit:
        _ticket_hits[key] = hits
        return True
    hits.append(now)
    _ticket_hits[key] = hits
    return False

def _ticket_sig(ticket_id: str) -> str:
    mac = hmac.new(TICKET_SECRET.encode(), f"MM1.{ticket_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")[:16]

def _ticket_code(ticket_id: str) -> str:
    return f"MM1.{ticket_id}.{_ticket_sig(ticket_id)}"

def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"

def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")

async def _send_ticket_mail(email: str, ticket_ids: list[str]) -> bool:
    import segno, io
    attachments, imgs = [], ""
    for i, tid in enumerate(ticket_ids, 1):
        buf = io.BytesIO()
        segno.make(_ticket_code(tid), error="m").save(buf, kind="png", scale=8, border=2)
        cid = f"ticket-qr-{i}"
        attachments.append({"filename": f"ticket-{i}.png", "content": base64.b64encode(buf.getvalue()).decode(), "content_id": cid})
        label = f"<p style='margin:16px 0 4px;font-size:13px;font-weight:600;color:#1d1d1f;'>Ticket {i} van {len(ticket_ids)}</p>" if len(ticket_ids) > 1 else ""
        imgs += f"{label}<img src='cid:{cid}' width='240' height='240' alt='Ticket QR-code' style='display:block;margin:8px 0 16px;'/>"
    details = "".join(f"<p style='margin:0 0 4px;font-size:14px;color:#1d1d1f;'><b>{l}:</b> {v}</p>"
                      for l, v in (("Wanneer", PARTY_DATE), ("Waar", PARTY_LOCATION)) if v)
    plural = len(ticket_ids) > 1
    html = (
        f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;'>Je {'tickets' if plural else 'ticket'} voor het {PARTY_NAME}</h2>"
        f"<p style='margin:0 0 16px;font-size:14px;color:#6e6e73;line-height:1.6;'>Laat de QR-code bij de ingang scannen. Elk ticket werkt één keer.</p>"
        f"{details}{imgs}"
    )
    return await _resend(email, f"Je {'tickets' if plural else 'ticket'} voor het {PARTY_NAME}", html, attachments=attachments)

@app.post("/api/tickets/claim")
async def claim_ticket(body: dict, request: Request, db: Session = Depends(get_session)):
    if not TICKET_SECRET:
        raise HTTPException(status_code=500, detail="Tickets niet geconfigureerd")
    if _rate_limited(f"ip:{_client_ip(request)}", 20):
        raise HTTPException(status_code=429, detail="Probeer het later opnieuw")
    email = (body.get("email") or "").strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Ongeldig e-mailadres")
    if _rate_limited(f"mail:{email}", 5):
        raise HTTPException(status_code=429, detail="Probeer het later opnieuw")
    if "*" not in TICKET_ALLOWED_DOMAINS and email.rpartition("@")[2] not in TICKET_ALLOWED_DOMAINS:
        raise HTTPException(status_code=403, detail="Gebruik je werkadres")

    import uuid
    try:
        raw = next((body[k] for k in ("count", "quantity", "aantal", "tickets", "amount", "qty") if body.get(k)), 1)
        wanted = max(1, min(int(raw), TICKET_MAX_PER_EMAIL))
    except (TypeError, ValueError):
        wanted = 1
    existing = len(db.exec(select(PartyTicket).where(PartyTicket.email == email)).all())
    if existing + wanted > TICKET_MAX_PER_EMAIL:
        raise HTTPException(status_code=409, detail="Er zijn al tickets gestuurd")
    tickets = [PartyTicket(id=str(uuid.uuid4()), email=email) for _ in range(wanted)]
    for t in tickets:
        db.add(t)
    db.commit()
    if not await _send_ticket_mail(email, [t.id for t in tickets]):
        for t in tickets:          # mail mislukt: geen "verbrande" tickets achterlaten
            db.delete(t)
        db.commit()
        raise HTTPException(status_code=502, detail="Mail kon niet worden verstuurd")
    return {"ok": True}

def _can_scan_tickets(customer_id: int, db: Session) -> bool:
    customer = db.get(Customer, customer_id)
    if not customer:
        return False
    if customer.email in ADMIN_EMAILS:
        return True
    emp = db.exec(select(Employee).where(
        (Employee.customer_id == customer_id) | (Employee.email == customer.email)
    )).first()
    return bool(emp and emp.active)

@app.get("/api/tickets/scanner-access")
def ticket_scanner_access(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return {"allowed": _can_scan_tickets(customer_id, db)}

@app.post("/api/tickets/validate")
def validate_ticket(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    if not TICKET_SECRET or not _can_scan_tickets(customer_id, db):
        raise HTTPException(status_code=403, detail="Geen scannerrechten")
    code = (body.get("code") or "").strip()
    scanner = (body.get("scanner") or "").strip()[:80] or "onbekend"
    parts = code.split(".")
    if len(parts) != 3 or parts[0] != "MM1" or not hmac.compare_digest(parts[2], _ticket_sig(parts[1])):
        return {"result": "invalid"}
    ticket = db.get(PartyTicket, parts[1])
    if not ticket:
        return {"result": "invalid"}
    # Atomair: alleen de eerste scanner kan issued → used zetten
    res = db.execute(text(
        "UPDATE partyticket SET status='used', used_at=:now, scanned_by=:by WHERE id=:id AND status='issued'"
    ).bindparams(now=datetime.utcnow(), by=scanner, id=ticket.id))
    db.commit()
    if res.rowcount == 1:
        return {"result": "valid", "usedAt": datetime.utcnow().isoformat() + "Z", "holder": _mask_email(ticket.email)}
    db.refresh(ticket)
    return {"result": "already_used", "usedAt": (ticket.used_at.isoformat() + "Z") if ticket.used_at else None,
            "scannedBy": ticket.scanned_by, "holder": _mask_email(ticket.email)}

@app.post("/api/admin/tickets/resend")
async def admin_resend_ticket(body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    email = (body.get("email") or "").strip().lower()
    open_tickets = db.exec(select(PartyTicket).where(PartyTicket.email == email, PartyTicket.status == "issued")).all()
    if not open_tickets:
        raise HTTPException(status_code=404, detail="Geen ongebruikte tickets voor dit adres")
    if not await _send_ticket_mail(email, [t.id for t in open_tickets]):
        raise HTTPException(status_code=502, detail="Mail kon niet worden verstuurd")
    return {"ok": True}

@app.post("/api/admin/tickets/grant")
async def admin_grant_tickets(body: dict, _: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Maakt extra tickets aan voor een adres (negeert limiet en rate limit) en mailt alleen de nieuwe."""
    if not TICKET_SECRET:
        raise HTTPException(status_code=500, detail="Tickets niet geconfigureerd")
    import uuid
    email = (body.get("email") or "").strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Ongeldig e-mailadres")
    count = max(1, min(int(body.get("count") or 1), 20))
    tickets = [PartyTicket(id=str(uuid.uuid4()), email=email) for _ in range(count)]
    for t in tickets:
        db.add(t)
    db.commit()
    if not await _send_ticket_mail(email, [t.id for t in tickets]):
        for t in tickets:
            db.delete(t)
        db.commit()
        raise HTTPException(status_code=502, detail="Mail kon niet worden verstuurd")
    return {"ok": True, "created": count}

@app.delete("/api/admin/tickets")
def admin_purge_tickets(_: int = Depends(verify_admin_user), db: Session = Depends(get_session)):
    """Bewaartermijn: verwijdert alle ticketgegevens (e-mailadressen) na het feest."""
    n = len(db.exec(select(PartyTicket)).all())
    db.exec(delete(PartyTicket))
    db.commit()
    return {"deleted": n}

# ── Financieel: inbreng & BTW van de vennoten ─────────────────────────────────
# Alleen zichtbaar voor de twee vennoten (FINANCE_EMAILS). Toegang wordt hier op de server afgedwongen.

FINANCE_EMAILS = [e.strip().lower() for e in os.getenv("FINANCE_EMAILS", "r.muller@mixmate.nl,h.louwrink@mixmate.nl").split(",") if e.strip()]
FINANCE_TYPES = {"investering", "prive"}
FINANCE_VAT_RATES = {0.0, 9.0, 21.0}
FINANCE_MAX_FILE = 10 * 1024 * 1024

# ── Academy (e-learning voor medewerkers) ─────────────────────────────────────

ACADEMY_EMAILS = {e.strip().lower() for e in os.getenv("ACADEMY_EMAILS", "").split(",") if e.strip()}

def _is_staff(c: Customer) -> bool:
    email = (c.email or "").lower()
    return bool(c.email_verified) and c.employee_status != "removed" and (
        c.employee_status == "active" or email.endswith("@mixmate.nl") or email in ACADEMY_EMAILS)

# Eigen adres van de Academy (bijv. https://academy.mixmate.nl). Leeg = de Academy staat in het portaal.
ACADEMY_URL = os.getenv("ACADEMY_URL", "").rstrip("/")

def _academy_link() -> str:
    return ACADEMY_URL or f"{PORTAL_URL}/academy"

def _password_fingerprint(c: Customer) -> str:
    return hashlib.sha256(c.password_hash.encode()).hexdigest()[:16]

def _invite_link(c: Customer) -> str:
    # Geen "sub" in het token, dus niet bruikbaar als sessie. Vervalt zodra het wachtwoord is gekozen.
    token = jwt.encode({"inv": c.id, "ph": _password_fingerprint(c), "exp": datetime.utcnow() + timedelta(days=7)},
                       JWT_SECRET, algorithm="HS256")
    return f"{_academy_link()}?invite={token}"

def _academy_user(customer_id: int, db: Session) -> Customer:
    c = db.get(Customer, customer_id)
    if not c or not _is_staff(c):
        raise HTTPException(status_code=403, detail="De Academy is alleen voor medewerkers van MIXMATE")
    return c

def _academy_manager(customer_id: int, db: Session) -> Customer:
    c = _academy_user(customer_id, db)
    if c.email.lower() not in ADMIN_EMAILS:
        raise HTTPException(status_code=403, detail="Geen beheerderstoegang")
    return c

def _academy_module(module_id: str) -> dict:
    for m in ACADEMY_MODULES:
        if m["id"] == module_id:
            return m
    raise HTTPException(status_code=404, detail="Module niet gevonden")

def _academy_progress(customer_id: int, db: Session) -> dict:
    results = db.exec(select(AcademyResult).where(AcademyResult.customer_id == customer_id)).all()
    signs = db.exec(select(AcademySignoff).where(AcademySignoff.customer_id == customer_id)).all()
    out = {m["id"]: {"score": None, "total": len(m["questions"]), "passed": False, "signed_by": None} for m in ACADEMY_MODULES}
    for r in results:
        if r.module_id in out:
            out[r.module_id].update(score=r.score, passed=r.passed)
    for sig in signs:
        if sig.module_id in out:
            out[sig.module_id]["signed_by"] = sig.signed_by
    return out

def _academy_pilot_lesson(db: Session) -> list:
    """De actieve pilotaanbieding komt rechtstreeks uit het portaal, zodat de les niet veroudert."""
    offer = db.exec(select(PilotOffer).where(PilotOffer.is_active == True)).first()
    if not offer:
        points = ["Er is op dit moment geen actieve pilotaanbieding. Beloof een klant geen prijs of voorwaarden."]
    else:
        points = [f"{offer.title}: € {offer.price:.2f}".replace(".", ",")]
        points += json.loads(offer.conditions) if offer.conditions else []
        if offer.extra_info:
            points.append(offer.extra_info)
    return [{"title": "De huidige aanbieding", "points": list(dict.fromkeys(points))}]

def _academy_public(m: dict, db: Session) -> dict:
    """Module zoals de browser hem krijgt: oefenvragen mét antwoord, eindtoets zonder."""
    lessons = m.get("lessons", []) + (_academy_pilot_lesson(db) if m["id"] == "pilot" else [])
    parts = m.get("parts") or [
        {"title": l["title"], "blocks": [{"t": "list", "items": l["points"]}], "questions": []} for l in lessons]
    return {
        **{k: m[k] for k in ("id", "title", "minutes", "summary", "practical")},
        "intro": m.get("intro") or {"text": m["summary"], "goals": [p["title"] for p in parts]},
        "parts": parts,
        "recap": m.get("recap") or [],
        "questions": [{"q": q["q"], "options": q["options"]} for q in m["questions"]],
    }

def _mail_h(text: str) -> str:
    return f"<h3 style='margin:28px 0 8px;font-size:16px;font-weight:700;color:#1d1d1f;'>{text}</h3>"

def _mail_p(text: str) -> str:
    return f"<p style='margin:0 0 14px;font-size:14px;color:#48484a;line-height:1.7;'>{text}</p>"

def _mail_list(items: list, ordered: bool = False) -> str:
    tag = "ol" if ordered else "ul"
    lis = "".join(f"<li style='margin-bottom:8px;'>{i}</li>" for i in items)
    return f"<{tag} style='margin:0 0 14px;padding-left:20px;font-size:14px;color:#48484a;line-height:1.7;'>{lis}</{tag}>"

def _mail_title(text: str) -> str:
    return f"<h2 style='margin:0 0 16px;font-size:24px;font-weight:700;color:#1d1d1f;letter-spacing:-0.5px;'>{text}</h2>"

async def _send_academy_mails(customer: Customer, db: Session) -> bool:
    name = html_lib.escape((customer.name or "").split(" ")[0] or "collega")
    email = html_lib.escape(customer.email)
    new = not customer.email_verified
    action = _email_button(_invite_link(customer), "Account aanmaken →") if new else _email_button(_academy_link(), "Naar de Academy →")

    account_steps = [
        "Installeer eerst een authenticator-app op je telefoon. Wij raden <b>Microsoft Authenticator</b> aan; die vind je gratis in de App Store (iPhone) of Google Play (Android).",
        (f"Klik op de knop onderaan deze mail en kies een eigen wachtwoord van minimaal 8 tekens. Je logt in met <b>{email}</b>. Deze link is 7 dagen geldig." if new
         else f"Je hebt al een account. Log in met <b>{email}</b> en je eigen wachtwoord."),
        "Kies <b>Instellen met authenticator-app</b>. Op het scherm verschijnt een QR-code.",
        "Open Microsoft Authenticator, tik op <b>+</b>, kies <b>Ander account</b> en scan de QR-code.",
        "Vul de 6-cijferige code uit de app in. Vanaf nu vraagt MIXMATE bij het inloggen om zo'n code.",
    ]
    welcome = (
        _mail_title("Welkom bij Team MIXMATE!")
        + _mail_p(f"Beste {name},")
        + _mail_p("Van harte welkom. We zijn blij dat je ons team komt versterken. In deze mail lees je wie we zijn, "
                  "hoe je je account aanmaakt en wat je de eerste tijd kunt verwachten. Neem even de tijd om hem rustig door te lezen.")
        + _mail_h("Waar we voor staan")
        + _mail_p("MIXMATE maakt cocktailmachines die achter de bar staan en door de bartender worden bediend. "
                  "Horeca is een vak met veel druk. Waar we kunnen, maken we die druk kleiner: onze machines bieden gemak en rust.")
        + _mail_p("We vinden het belangrijk onze klanten goed te helpen, met alles. We denken mee en zorgen dat ze altijd op weg kunnen met de machine. "
                  "Dat verwachten we ook van elkaar: een vraag stellen is nooit een probleem.")
        + _mail_h("Je account aanmaken")
        + _mail_list(account_steps, ordered=True)
        + _mail_h("Een authenticator-app is verplicht")
        + _mail_p("Binnen MIXMATE is inloggen met een authenticator-app verplicht. Je krijgt toegang tot gegevens van klanten en tot je eigen personeelsdossier, "
                  "en die willen we goed beschermen. Een wachtwoord alleen is daarvoor niet genoeg.")
        + _mail_list(["Deel je wachtwoord en je codes nooit, ook niet met een collega.",
                      "Krijg je een onbekend verzoek om in te loggen of een code door te geven? Meld het bij je leidinggevende.",
                      "Nieuwe telefoon of app kwijt? Vraag je leidinggevende om je tweestapsverificatie te laten herstellen."])
        + _mail_h("Je contract en documenten")
        + _mail_p("In de Academy vind je onder <b>Mijn dossier</b> je documenten. Staat je contract klaar, dan krijg je daarvan een aparte mail. "
                  "Lees het rustig door en stel gerust vragen voordat je ondertekent. Ondertekenen doe je online, met je handtekening en een code uit je authenticator-app.")
        + _mail_h("Je aanspreekpunt")
        + _mail_p("Je aanspreekpunt is je directe leidinggevende: Henk, Robin of Benjamin. Bij hen kun je terecht met al je vragen.")
        + action
        + _mail_p("We wensen je een heel goede start.<br><br>Met hartelijke groet,<br>Team MIXMATE")
    )
    course = (
        _mail_title("Er staat een academycursus voor je klaar")
        + _mail_p(f"Beste {name},")
        + _mail_p("In de MIXMATE Academy staat je persoonlijke onboardingsprogramma klaar. Je leert er onze machines, onze werkwijze en het verkoopvak bij MIXMATE kennen.")
        + _mail_h("Je programma")
        + _mail_list(["<b>Fase 1, je eerste dag:</b> welkom bij MIXMATE en spoelen en hygiëne.",
                      "<b>Fase 2, onze machines:</b> een cursus per model, van de MATE 1 tot de MATE 2 PRO.",
                      "<b>Fase 3, verkopen:</b> verkoopmethodes, salesinstructies, bijverkoop, het pilotprogramma en de cijfers waarop we sturen."])
        + _mail_h("Zo werkt een cursus")
        + _mail_list(["Je begint met een introductie: wat ga je leren.",
                      "Daarna volg je de onderdelen, met uitleg, tekeningen en oefeningen. Na een onderdeel beantwoord je een paar vragen.",
                      "Je sluit af met een samenvatting en een toets over alles. Niet gehaald? Lees het terug en probeer het opnieuw.",
                      "Bij de machines hoort ook praktijk. Een beheerder tekent af dat je de handelingen zelf kunt uitvoeren.",
                      "Je hoeft niet alles in één keer te doen. Je kunt stoppen en later verdergaan."])
        + _mail_h("Onze tips")
        + _mail_list(["Begin met spoelen en hygiëne. Die moet je foutloos halen.",
                      "Volg een machinecursus met de machine in de buurt, zodat je meteen kunt kijken en proberen.",
                      "Schrijf je vragen op en bespreek ze met je leidinggevende."])
        + _mail_p("Inloggen doe je met je wachtwoord en een code uit je authenticator-app.")
        + _email_button(_academy_link(), "Start je onboarding →")
        + _mail_p("Veel plezier en succes!<br><br>Team MIXMATE")
    )
    ok1 = await _resend(customer.email, "Welkom bij Team MIXMATE!", _email_html(welcome))
    ok2 = await _resend(customer.email, "Er staat een academycursus voor je klaar", _email_html(course))
    if ok1 and ok2:
        customer.academy_welcomed_at = datetime.utcnow()
        db.add(customer)
        db.commit()
    return ok1 and ok2

@app.get("/api/academy")
def academy_overview(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    c = _academy_user(customer_id, db)
    return {"me": c.id, "modules": [_academy_public(m, db) for m in ACADEMY_MODULES],
            "progress": _academy_progress(c.id, db), "is_manager": c.email.lower() in ADMIN_EMAILS, "is_hr": _is_hr(c)}

@app.get("/api/academy/access")
def academy_access(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    c = db.get(Customer, customer_id)
    return {"staff": bool(c and _is_staff(c)), "url": ACADEMY_URL}

async def _mail_employee(person: Customer, db: Session) -> None:
    if _rate_limited(f"academy-mail:{person.id}", 3):
        raise HTTPException(status_code=429, detail="Deze persoon is net al gemaild, probeer het later opnieuw")
    if not await _send_academy_mails(person, db):
        raise HTTPException(status_code=502, detail="Toegevoegd, maar de mail versturen is niet gelukt. Probeer 'Opnieuw mailen'.")

@app.post("/api/academy/employees")
async def academy_add_employee(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Medewerker toevoegen en uitnodigen; bestaat er nog geen account, dan wordt dat aangemaakt."""
    _academy_manager(customer_id, db)
    email = (body.get("email") or "").strip().lower()
    name  = (body.get("name") or "").strip()[:80]
    if not name or not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[a-z]{2,}", email):
        raise HTTPException(status_code=400, detail="Vul een naam en een geldig e-mailadres in")
    person = db.exec(select(Customer).where(Customer.email == email)).first()
    if not person:
        person = Customer(email=email, name=name, password_hash=hash_password(secrets.token_urlsafe(24)), email_verified=False)
    person.employee_status = "active"
    db.add(person)
    db.commit()
    db.refresh(person)
    await _mail_employee(person, db)
    return {"ok": True}

@app.delete("/api/academy/employees/{person_id}")
def academy_remove_employee(person_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Trekt alleen de toegang tot de Academy in; het account zelf blijft bestaan."""
    manager = _academy_manager(customer_id, db)
    person = db.get(Customer, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Medewerker niet gevonden")
    if person.id == manager.id or person.email.lower() in ADMIN_EMAILS:
        raise HTTPException(status_code=400, detail="Een beheerder kun je niet verwijderen")
    person.employee_status = "removed"
    db.add(person)
    db.commit()
    return {"ok": True}

@app.post("/api/academy/invite")
async def academy_invite(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _academy_manager(customer_id, db)
    person = db.get(Customer, body.get("customer_id") or 0)
    if not person or not (_is_staff(person) or person.employee_status == "active"):
        raise HTTPException(status_code=404, detail="Medewerker niet gevonden")
    await _mail_employee(person, db)
    return {"ok": True}

@app.post("/api/auth/accept-invite")
async def accept_invite(body: dict, db: Session = Depends(get_session)):
    expired = HTTPException(status_code=400, detail="Deze uitnodiging is verlopen of al gebruikt. Vraag een nieuwe aan of kies 'Wachtwoord vergeten'.")
    try:
        data = jwt.decode(body.get("token") or "", JWT_SECRET, algorithms=["HS256"])
        person = db.get(Customer, data["inv"])
    except Exception:
        raise expired
    if not person or data.get("ph") != _password_fingerprint(person) or person.employee_status != "active":
        raise expired
    password = body.get("password") or ""
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Wachtwoord moet minimaal 8 tekens zijn")
    person.password_hash = hash_password(password)
    person.email_verified = True      # de link kwam per mail aan
    db.add(person)
    db.commit()
    return await _auth_gate(person, db)

@app.post("/api/academy/{module_id}/quiz")
def academy_quiz(module_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    c = _academy_user(customer_id, db)
    m = _academy_module(module_id)
    if not m["questions"]:
        raise HTTPException(status_code=400, detail="Deze module heeft nog geen quiz")
    answers = body.get("answers")
    if not isinstance(answers, list) or len(answers) != len(m["questions"]) or any(type(a) is not int for a in answers):
        raise HTTPException(status_code=400, detail="Beantwoord alle vragen")
    feedback = [{"correct": a == q["answer"], "explain": q["explain"]} for a, q in zip(answers, m["questions"])]
    score, total = sum(f["correct"] for f in feedback), len(m["questions"])
    passed = score / total >= m["pass_ratio"]
    row = db.exec(select(AcademyResult).where(AcademyResult.customer_id == c.id, AcademyResult.module_id == module_id)).first()
    if not row:
        row = AcademyResult(customer_id=c.id, module_id=module_id)
    if row.total == 0 or score >= row.score:
        row.score, row.total, row.updated_at = score, total, datetime.utcnow()
    row.passed = row.passed or passed      # een behaalde module blijft behaald
    db.add(row)
    db.commit()
    # Uitleg bij een fout antwoord pas na slagen, anders is de quiz over te typen
    if not passed:
        feedback = [{"correct": f["correct"], "explain": f["explain"] if f["correct"] else None} for f in feedback]
    return {"score": score, "total": total, "passed": passed, "feedback": feedback}

@app.get("/api/academy/team")
def academy_team(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _academy_manager(customer_id, db)
    people = [c for c in db.exec(select(Customer).order_by(Customer.name)).all() if _is_staff(c) or c.employee_status == "active"]
    return [{"id": c.id, "name": c.name, "email": c.email, "welcomed_at": c.academy_welcomed_at, "invited": not c.email_verified, "progress": _academy_progress(c.id, db)} for c in people]

@app.post("/api/academy/signoff")
def academy_signoff(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    manager = _academy_manager(customer_id, db)
    m = _academy_module(body.get("module_id") or "")
    person = db.get(Customer, body.get("customer_id") or 0)
    if not person or not _is_staff(person):
        raise HTTPException(status_code=404, detail="Medewerker niet gevonden")
    if person.id == manager.id:
        raise HTTPException(status_code=400, detail="Je kunt jezelf niet aftekenen")
    rows = db.exec(select(AcademySignoff).where(AcademySignoff.customer_id == person.id, AcademySignoff.module_id == m["id"])).all()
    if body.get("signed"):
        if not rows:
            db.add(AcademySignoff(customer_id=person.id, module_id=m["id"], signed_by=manager.name or manager.email))
    else:
        for r in rows:
            db.delete(r)
    db.commit()
    return {"ok": True}

# ── Personeelsdossier: documenten en contract ondertekenen ────────────────────

# Wie contracten mag uploaden en van iedereen mag inzien. Bewust krapper dan ADMIN_EMAILS (geen gedeelde mailbox).
HR_EMAILS = {e.strip().lower() for e in os.getenv("HR_EMAILS", "r.muller@mixmate.nl,h.louwrink@mixmate.nl").split(",") if e.strip()}
DOC_MAX_BYTES = 10 * 1024 * 1024

def _amsterdam(d: datetime) -> str:
    local = d.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Europe/Amsterdam"))
    return local.strftime("%d-%m-%Y om %H:%M")

def _is_hr(c: Customer) -> bool:
    return _is_staff(c) and c.email.lower() in HR_EMAILS

def _hr_user(customer_id: int, db: Session) -> Customer:
    c = _academy_user(customer_id, db)
    if not _is_hr(c):
        raise HTTPException(status_code=403, detail="Geen toegang tot personeelsdossiers")
    return c

def _doc_for(doc_id: int, user: Customer, db: Session) -> EmployeeDocument:
    doc = db.get(EmployeeDocument, doc_id)
    if not doc or (doc.customer_id != user.id and not _is_hr(user)):
        raise HTTPException(status_code=404, detail="Document niet gevonden")
    return doc

def _doc_dict(d: EmployeeDocument) -> dict:
    return {**{k: getattr(d, k) for k in ("id", "title", "filename", "needs_signature", "uploaded_by", "uploaded_at",
                                           "viewed_at", "signed_at", "signed_name", "sha256")},
            "sections": json.loads(d.contract)["sections"] if d.contract else None,
            "missing": _missing_details(d)}

def _missing_details(d: EmployeeDocument) -> list:
    c = json.loads(d.contract) if d.contract else {}
    return missing(c["fields"]) if "fields" in c else []

def _documents_of(person_id: int, db: Session) -> list:
    rows = db.exec(select(EmployeeDocument).where(EmployeeDocument.customer_id == person_id)
                   .order_by(EmployeeDocument.uploaded_at.desc())).all()
    return [_doc_dict(d) for d in rows]

@app.get("/api/academy/documents")
def my_documents(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return _documents_of(_academy_user(customer_id, db).id, db)

@app.get("/api/academy/team/{person_id}/documents")
def team_documents(person_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _hr_user(customer_id, db)
    return _documents_of(person_id, db)

@app.post("/api/academy/team/{person_id}/documents")
async def upload_document(person_id: int, file: UploadFile = File(...), title: str = "", sign: bool = True,
                          customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    hr = _hr_user(customer_id, db)
    person = db.get(Customer, person_id)
    if not person or not (_is_staff(person) or person.employee_status == "active"):
        raise HTTPException(status_code=404, detail="Medewerker niet gevonden")
    data = await file.read(DOC_MAX_BYTES + 1)
    if len(data) > DOC_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Het bestand is groter dan 10 MB")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Upload een PDF-bestand")
    filename = re.sub(r"[^\w. -]", "_", Path(file.filename or "document.pdf").name)[:120]
    return await _store_document(db, hr, person, (title.strip() or filename)[:120], filename, data, sign)

async def _store_document(db: Session, hr: Customer, person: Customer, title: str, filename: str,
                          data: bytes, sign: bool, contract: str = "") -> dict:
    doc = EmployeeDocument(customer_id=person.id, title=title, filename=filename, contract=contract,
                           sha256=hashlib.sha256(data).hexdigest(), needs_signature=sign, uploaded_by=hr.name or hr.email)
    db.add(doc)
    db.commit()
    db.refresh(doc)
    db.add(EmployeeDocumentData(document_id=doc.id, data=data))
    db.commit()
    first = html_lib.escape((person.name or "").split(" ")[0] or "collega")
    body = (_mail_title("Er staat een document voor je klaar")
            + _mail_p(f"Beste {first},")
            + _mail_p(f"In je personeelsdossier staat een nieuw document: <b>{html_lib.escape(doc.title)}</b>.")
            + (_mail_p("Dit document vraagt om je handtekening.") + _mail_list([
                   "Log in op de Academy en open <b>Mijn dossier</b>.",
                   "Open het document en lees het helemaal door. Heb je vragen, stel ze eerst aan je leidinggevende.",
                   "Houd je ID-kaart, paspoort of rijbewijs en je telefoon bij de hand: je doet een korte controle van je ID en gezicht. De beelden blijven op je eigen apparaat.",
                   "Ben je akkoord? Zet je handtekening en bevestig met een code uit je authenticator-app."], ordered=True)
               if sign else _mail_p("Je kunt het inzien onder <b>Mijn dossier</b>. Ondertekenen is niet nodig."))
            + _mail_p("Om je privacy te beschermen sturen we het document zelf niet mee in deze mail.")
            + _email_button(_academy_link(), "Naar mijn dossier →")
            + _mail_p("Met vriendelijke groet,<br>Team MIXMATE"))
    mailed = await _resend(person.email, "Er staat een document voor je klaar — MIXMATE", _email_html(body))
    return {**_doc_dict(doc), "mailed": mailed}

class ContractIn(SQLModel):
    title: str = "Arbeidsovereenkomst"
    preview: bool = False
    fields: dict

@app.post("/api/academy/team/{person_id}/contract")
async def create_contract(person_id: int, body: ContractIn, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    hr = _hr_user(customer_id, db)
    person = db.get(Customer, person_id)
    if not person or not (_is_staff(person) or person.employee_status == "active"):
        raise HTTPException(status_code=404, detail="Medewerker niet gevonden")
    try:
        sections = build_sections(body.fields)
    except ContractError as e:
        raise HTTPException(status_code=400, detail=str(e))
    title = body.title.strip()[:120] or "Arbeidsovereenkomst"
    offered = f"Aangeboden namens de werkgever door {hr.name or hr.email} op {_amsterdam(datetime.utcnow())}."
    data = render_pdf(title, sections, offered)
    if body.preview:
        return Response(data, media_type="application/pdf", headers={"Cache-Control": "private, no-store"})
    return await _store_document(db, hr, person, title, "arbeidsovereenkomst.pdf", data, True,
                                 json.dumps({"sections": sections, "offered": offered, "fields": body.fields}, ensure_ascii=False))

@app.get("/api/academy/documents/{doc_id}/file")
def document_file(doc_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    user = _academy_user(customer_id, db)
    doc = _doc_for(doc_id, user, db)
    row = db.get(EmployeeDocumentData, doc.id)
    if not row:
        raise HTTPException(status_code=404, detail="Bestand niet gevonden")
    if doc.customer_id == user.id and not doc.viewed_at:
        doc.viewed_at = datetime.utcnow()
        db.add(doc)
        db.commit()
    data = row.data
    if doc.signed_at and doc.contract:      # getekend contract: met handtekening en bewijs erin
        c = json.loads(doc.contract)
        data = render_pdf(doc.title, c["sections"], c["offered"], {
            "name": doc.signed_name, "email": doc.signed_email, "when": _amsterdam(doc.signed_at), "signature": doc.signature_png,
            "lines": ["Identiteit gecontroleerd (identiteitsbewijs en gezicht), bevestigd met een code uit de authenticator-app.",
                      f"IP-adres: {doc.signed_ip}", f"Vingerafdruk van de aangeboden versie (SHA-256): {doc.sha256}", f"Zegel: {doc.seal}"]})
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})

# Zelfde drempels als bij de artiestencontracten van BASSLINE
FACE_MATCH_MAX_DISTANCE = 0.55
SIGN_MIN_SECONDS, SIGN_MAX_SECONDS = 15, 45 * 60

def _sign_ticket(doc: EmployeeDocument, started: int) -> str:
    mac = hmac.new(JWT_SECRET.encode(), f"sign:{doc.id}.{doc.sha256}.{started}".encode(), hashlib.sha256).hexdigest()
    return f"{started}.{mac}"

def _ticket_age(ticket, doc: EmployeeDocument) -> Optional[float]:
    try:
        started = int(str(ticket).split(".")[0])
    except ValueError:
        return None
    return time.time() - started if hmac.compare_digest(str(ticket), _sign_ticket(doc, started)) else None

def _seal(doc: EmployeeDocument) -> str:
    body = json.dumps([doc.id, doc.sha256, doc.signed_name, doc.signed_email, doc.signed_at.isoformat(), doc.signed_ip,
                       hashlib.sha256(doc.signature_png.encode()).hexdigest(), doc.verification, doc.contract], ensure_ascii=False)
    return hmac.new(JWT_SECRET.encode(), b"seal:" + body.encode(), hashlib.sha256).hexdigest()

def _own_open_document(doc_id: int, user: Customer, db: Session) -> EmployeeDocument:
    doc = db.get(EmployeeDocument, doc_id)
    if not doc or doc.customer_id != user.id:        # alleen de medewerker zelf tekent, ook HR niet namens
        raise HTTPException(status_code=404, detail="Document niet gevonden")
    if not doc.needs_signature or doc.signed_at:
        raise HTTPException(status_code=400, detail="Dit document hoeft niet (meer) ondertekend te worden")
    if not doc.viewed_at and not doc.contract:
        raise HTTPException(status_code=400, detail="Open en lees eerst het document")
    return doc

@app.post("/api/academy/documents/{doc_id}/details")
def fill_details(doc_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """De medewerker vult de opengelaten persoonsgegevens in; alleen die, de arbeidsvoorwaarden staan vast."""
    doc = _own_open_document(doc_id, _academy_user(customer_id, db), db)
    todo = _missing_details(doc)
    if not todo:
        raise HTTPException(status_code=400, detail="Er is niets meer in te vullen")
    c = json.loads(doc.contract)
    try:
        c["fields"].update({k: check_personal(k, body.get(k)) for k in todo})
        c["sections"] = build_sections(c["fields"])
    except ContractError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = render_pdf(doc.title, c["sections"], c["offered"])
    row = db.get(EmployeeDocumentData, doc.id)
    row.data = data
    doc.contract, doc.sha256 = json.dumps(c, ensure_ascii=False), hashlib.sha256(data).hexdigest()
    db.add(row)
    db.add(doc)
    db.commit()
    return _doc_dict(doc)

@app.post("/api/academy/documents/{doc_id}/start")
def start_signing(doc_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    doc = _own_open_document(doc_id, _academy_user(customer_id, db), db)
    if _missing_details(doc):
        raise HTTPException(status_code=400, detail="Vul eerst je gegevens in")
    if not doc.viewed_at:
        doc.viewed_at = datetime.utcnow()
        db.add(doc)
        db.commit()
    return {"ticket": _sign_ticket(doc, int(time.time()))}

@app.post("/api/academy/documents/{doc_id}/sign")
async def sign_document(doc_id: int, body: dict, request: Request,
                        customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    user = _academy_user(customer_id, db)
    doc = _own_open_document(doc_id, user, db)
    if _missing_details(doc):
        raise HTTPException(status_code=400, detail="Vul eerst je gegevens in")
    age = _ticket_age(body.get("ticket"), doc)
    if age is None or not SIGN_MIN_SECONDS <= age <= SIGN_MAX_SECONDS:
        raise HTTPException(status_code=400, detail="De identiteitscontrole is verlopen. Begin opnieuw.")
    # Alleen de uitkomst van de controle; foto's van ID en gezicht verlaten het apparaat nooit.
    v = body.get("verification") or {}
    try:
        distance, flash, frames = float(v["distance"]), float(v["flashScore"]), int(v["frames"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Doe eerst de identiteitscontrole")
    if not (0 <= distance <= FACE_MATCH_MAX_DISTANCE and 0.75 <= flash <= 1 and frames >= 3):
        raise HTTPException(status_code=400, detail="De identiteitscontrole is niet geslaagd")
    name = (body.get("name") or "").strip()[:120]
    signature = body.get("signature") or ""
    if len(name.split()) < 2 or body.get("agree") is not True:
        raise HTTPException(status_code=400, detail="Vul je volledige naam in en bevestig dat je akkoord bent")
    if not signature.startswith("data:image/png;base64,") or not 500 < len(signature) < 300_000:
        raise HTTPException(status_code=400, detail="Zet je handtekening in het vak")
    if user.twofa_method != "totp" or not user.twofa_secret:
        raise HTTPException(status_code=400, detail="Stel eerst je authenticator-app in (Account → Tweestapsverificatie)")
    _twofa_try_limit(user.id)
    step = _totp_match(user.twofa_secret, body.get("code"), user.twofa_last_step)
    if step is None:
        raise HTTPException(status_code=400, detail="De code uit je authenticator-app klopt niet of is al gebruikt. Wacht op de volgende code.")
    user.twofa_last_step = step
    doc.signed_at, doc.signed_name, doc.signed_email = datetime.utcnow(), name, user.email
    doc.signature_png, doc.signed_ip = signature, _client_ip(request)
    doc.signed_agent = (request.headers.get("user-agent") or "")[:300]
    doc.verification = json.dumps({"method": "id-document+face", "distance": round(distance, 4), "flashScore": flash, "frames": frames})
    doc.seal = _seal(doc)
    db.add(user)
    db.add(doc)
    db.commit()
    note = (_mail_title("Document ondertekend")
            + _mail_p(f"<b>{html_lib.escape(name)}</b> heeft <b>{html_lib.escape(doc.title)}</b> ondertekend.")
            + _email_button(_academy_link(), "Bekijken →"))
    await _resend(sorted(HR_EMAILS), f"Ondertekend: {doc.title}", _email_html(note))
    copy = (_mail_title("Ondertekend, dank je wel")
            + _mail_p(f"Je hebt <b>{html_lib.escape(doc.title)}</b> ondertekend. Het getekende document blijft voor je beschikbaar onder <b>Mijn dossier</b>; je kunt het daar downloaden en bewaren.")
            + _mail_p("Heb je dit niet zelf gedaan? Meld het direct bij je leidinggevende.")
            + _email_button(_academy_link(), "Naar mijn dossier →"))
    await _resend(user.email, f"Getekend: {doc.title}", _email_html(copy))
    return _doc_dict(doc)

@app.get("/api/academy/documents/{doc_id}/proof")
def document_proof(doc_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    doc = _doc_for(doc_id, _academy_user(customer_id, db), db)
    if not doc.signed_at:
        raise HTTPException(status_code=400, detail="Nog niet ondertekend")
    return {**_doc_dict(doc), "signed_email": doc.signed_email, "signature": doc.signature_png,
            "signed_ip": doc.signed_ip, "signed_agent": doc.signed_agent,
            "similarity": round((1 - json.loads(doc.verification)["distance"]) * 100) if doc.verification else None,
            "seal": doc.seal, "seal_ok": hmac.compare_digest(doc.seal, _seal(doc)) if doc.seal else None}

@app.delete("/api/academy/documents/{doc_id}")
def delete_document(doc_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _hr_user(customer_id, db)
    doc = db.get(EmployeeDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document niet gevonden")
    if doc.signed_at:
        raise HTTPException(status_code=400, detail="Een ondertekend document kan niet worden verwijderd")
    row = db.get(EmployeeDocumentData, doc.id)
    if row:
        db.delete(row)
        db.commit()
    db.delete(doc)
    db.commit()
    return {"ok": True}

def _finance_user(customer_id: int, db: Session) -> Customer:
    c = db.get(Customer, customer_id)
    if not c or c.email.lower() not in FINANCE_EMAILS or not c.email_verified:
        raise HTTPException(status_code=403, detail="Geen toegang")
    return c

def _cents(value, field: str) -> int:
    try:
        raw = str(value).strip()
        if "," in raw:                       # NL-notatie: 1.234,56
            raw = raw.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):   # 1.210 of 12.500.000 = duizendtallen, geen decimalen
            raw = raw.replace(".", "")
        d = Decimal(raw)
    except (InvalidOperation, AttributeError):
        raise HTTPException(status_code=400, detail=f"{field}: ongeldig bedrag")
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def _paid_date(v) -> Optional[date]:
    """Datum waarop de BTW is teruggegeven. Leeg = nog niet. Niet in de toekomst (1 dag marge: NL loopt voor op UTC)."""
    if not v:
        return None
    try:
        d = date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail="Ongeldige datum voor uitbetaling")
    if d > datetime.utcnow().date() + timedelta(days=1):
        raise HTTPException(status_code=400, detail="De datum van teruggave kan niet in de toekomst liggen")
    return d

def _finance_fields(body: dict, partial: bool = False) -> dict:
    """Valideert en normaliseert de invoer. Bij partial=True alleen de meegestuurde velden."""
    out: dict = {}
    def has(k): return k in body
    if not partial or has("entry_type"):
        t = str(body.get("entry_type", "")).strip()
        if t not in FINANCE_TYPES:
            raise HTTPException(status_code=400, detail="Soort moet 'investering' of 'prive' zijn")
        out["entry_type"] = t
    if not partial or has("person_email"):
        p = str(body.get("person_email", "")).strip().lower()
        if p not in FINANCE_EMAILS:
            raise HTTPException(status_code=400, detail="Onbekende persoon")
        out["person_email"] = p
    if not partial or has("entry_date"):
        try:
            out["entry_date"] = date.fromisoformat(str(body.get("entry_date", ""))[:10])
        except ValueError:
            raise HTTPException(status_code=400, detail="Ongeldige datum")
    if not partial or has("description"):
        d = str(body.get("description", "")).strip()
        if not d:
            raise HTTPException(status_code=400, detail="Omschrijving is verplicht")
        out["description"] = d[:200]
    for k, n in (("supplier", 120), ("notes", 1000)):
        if has(k): out[k] = str(body.get(k) or "").strip()[:n]
    for k in ("in_tax_return", "vat_to_person"):
        if has(k): out[k] = bool(body[k])
    if has("vat_paid_at"):
        out["vat_paid_at"] = _paid_date(body.get("vat_paid_at"))
    # bedrag + BTW horen bij elkaar: bij wijziging van een van beide beide opnieuw bepalen
    if not partial or has("amount") or has("vat_rate") or has("vat_amount"):
        return out | {"_money": True}
    return out

def _apply_money(fields: dict, body: dict, current: Optional[FinanceEntry]) -> dict:
    if not fields.pop("_money", False):
        return fields
    amount = _cents(body["amount"], "Bedrag") if "amount" in body else (current.amount_cents if current else None)
    if amount is None or amount <= 0 or amount > 1_000_000_00:
        raise HTTPException(status_code=400, detail="Bedrag (incl. BTW) moet groter dan 0 zijn")
    try:
        rate = float(body["vat_rate"]) if "vat_rate" in body else (current.vat_rate if current else 21.0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Ongeldig BTW-tarief")
    if rate not in FINANCE_VAT_RATES:
        raise HTTPException(status_code=400, detail="BTW-tarief moet 0, 9 of 21 zijn")
    if body.get("vat_amount") not in (None, ""):
        vat = _cents(body["vat_amount"], "BTW-bedrag")
    else:
        vat = int((Decimal(amount) * Decimal(str(rate)) / (Decimal(100) + Decimal(str(rate)))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if vat < 0 or vat > amount:
        raise HTTPException(status_code=400, detail="BTW-bedrag klopt niet bij het totaalbedrag")
    fields.update(amount_cents=amount, vat_cents=vat, vat_rate=rate)
    return fields

def _finance_dict(e: FinanceEntry) -> dict:
    return {
        "id": e.id, "entry_type": e.entry_type, "person_email": e.person_email,
        "entry_date": e.entry_date.isoformat(), "description": e.description, "supplier": e.supplier,
        "amount_cents": e.amount_cents, "vat_cents": e.vat_cents, "excl_cents": e.amount_cents - e.vat_cents,
        "vat_rate": e.vat_rate, "in_tax_return": e.in_tax_return, "vat_to_person": e.vat_to_person,
        "vat_paid_at": e.vat_paid_at.isoformat() if e.vat_paid_at else None, "notes": e.notes,
        "attachment_name": e.attachment_name, "attachment_mime": e.attachment_mime, "has_attachment": bool(e.attachment_name),
        "created_by": e.created_by, "created_at": e.created_at.isoformat() + "Z",
    }

def _finance_summary(entries: list) -> dict:
    """Totalen per persoon. Inbreng = alleen 'investering'; privé telt nooit mee als inbreng."""
    out = {}
    for email in FINANCE_EMAILS:
        mine = [e for e in entries if e.person_email == email]
        inv = [e for e in mine if e.entry_type == "investering"]
        prv = [e for e in mine if e.entry_type == "prive"]
        refund = [e for e in mine if e.vat_to_person]
        out[email] = {
            "inbreng_incl_cents": sum(e.amount_cents for e in inv),
            "inbreng_excl_cents": sum(e.amount_cents - e.vat_cents for e in inv),
            "inbreng_vat_cents": sum(e.vat_cents for e in inv),
            "prive_incl_cents": sum(e.amount_cents for e in prv),
            "prive_vat_cents": sum(e.vat_cents for e in prv),
            "prive_in_aangifte_incl_cents": sum(e.amount_cents for e in prv if e.in_tax_return),
            "vat_refund_total_cents": sum(e.vat_cents for e in refund),
            "vat_refund_paid_cents": sum(e.vat_cents for e in refund if e.vat_paid_at),
            "vat_refund_open_cents": sum(e.vat_cents for e in refund if not e.vat_paid_at),
            "aangifte_vat_cents": sum(e.vat_cents for e in mine if e.in_tax_return),
            "count": len(mine),
        }
    return out

def _finance_query(db: Session, year: Optional[int], person: str, kind: str):
    q = select(FinanceEntry)
    if year:
        q = q.where(FinanceEntry.entry_date >= date(year, 1, 1), FinanceEntry.entry_date <= date(year, 12, 31))
    if person in FINANCE_EMAILS:
        q = q.where(FinanceEntry.person_email == person)
    if kind in FINANCE_TYPES:
        q = q.where(FinanceEntry.entry_type == kind)
    return db.exec(q.order_by(FinanceEntry.entry_date.desc(), FinanceEntry.id.desc())).all()

# ── BTW-aangifte voorbereiden (rubrieken uit Mijn Belastingdienst Zakelijk) ───
# Het portaal dient niets in: het zet de bedragen klaar. Voorbelasting (5b) komt uit de rekeningen hier;
# omzet e.d. vult de gebruiker zelf in (het portaal kent niet alle verkoop en inkoop).

VAT_DRAFT_KEYS = ("r1a_base", "r1b_base", "r1c_base", "r1c_vat", "r1d_base", "r1d_vat", "r1e_base", "other_vat", "r5b_adjust")
VAT_DRAFT_SIGNED = {"r5b_adjust", "other_vat"}

def _vat_period(year: int, kind: str, n: int) -> dict:
    if not (2000 <= year <= 2100):
        raise HTTPException(status_code=400, detail="Ongeldig jaar")
    if kind == "kwartaal" and 1 <= n <= 4:
        m1, m2 = 3 * (n - 1) + 1, 3 * n
        key, label_n = f"{year}-Q{n}", f"Kwartaal {n} {year}"
    elif kind == "maand" and 1 <= n <= 12:
        m1 = m2 = n
        key, label_n = f"{year}-M{n:02d}", f"{['januari','februari','maart','april','mei','juni','juli','augustus','september','oktober','november','december'][n-1]} {year}"
    else:
        raise HTTPException(status_code=400, detail="Ongeldige periode")
    start = date(year, m1, 1)
    end = (date(year + (m2 == 12), (m2 % 12) + 1, 1) - timedelta(days=1))
    return {"key": key, "label": f"{label_n}", "start": start, "end": end}

@app.get("/api/finance/vat-return")
def finance_vat_return(year: int, kind: str = "kwartaal", n: int = 1,
                       customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    per = _vat_period(year, kind, n)
    in_period = db.exec(select(FinanceEntry).where(
        FinanceEntry.entry_date >= per["start"], FinanceEntry.entry_date <= per["end"]
    ).order_by(FinanceEntry.entry_date, FinanceEntry.id)).all()
    included = [e for e in in_period if e.in_tax_return]
    draft = db.get(FinanceVatDraft, per["key"])
    return {
        "period": {"key": per["key"], "label": per["label"], "start": per["start"].isoformat(), "end": per["end"].isoformat()},
        "voorbelasting": {
            "total_cents": sum(e.vat_cents for e in included),
            "investering_cents": sum(e.vat_cents for e in included if e.entry_type == "investering"),
            "prive_cents": sum(e.vat_cents for e in included if e.entry_type == "prive"),
            "count": len(included),
        },
        "entries": [_finance_dict(e) for e in included],
        "excluded_count": len(in_period) - len(included),
        "draft": json.loads(draft.data_json) if draft else {},
        "draft_updated_at": (draft.updated_at.isoformat() + "Z") if draft else None,
    }

@app.put("/api/finance/vat-return/draft")
def finance_vat_draft(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    user = _finance_user(customer_id, db)
    key = str(body.get("period_key", ""))
    m = re.fullmatch(r"(\d{4})-(?:Q([1-4])|M(0[1-9]|1[0-2]))", key)
    if not m:
        raise HTTPException(status_code=400, detail="Ongeldige periode")
    data = body.get("data")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Ongeldige invoer")
    clean = {}
    for k, v in data.items():
        if k not in VAT_DRAFT_KEYS:
            raise HTTPException(status_code=400, detail=f"Onbekend veld: {k}")
        if v in (None, ""):
            continue
        cents = _cents(v, k)
        if abs(cents) > 1_000_000_000_00 or (cents < 0 and k not in VAT_DRAFT_SIGNED):
            raise HTTPException(status_code=400, detail=f"{k}: bedrag niet toegestaan")
        clean[k] = cents
    row = db.get(FinanceVatDraft, key) or FinanceVatDraft(period_key=key)
    row.data_json, row.updated_by, row.updated_at = json.dumps(clean), user.email, datetime.utcnow()
    db.add(row); db.commit()
    return {"ok": True, "draft": clean}

@app.get("/api/finance/access")
def finance_access(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    c = db.get(Customer, customer_id)
    return {"allowed": bool(c and c.email.lower() in FINANCE_EMAILS and c.email_verified)}

@app.get("/api/finance/overview")
def finance_overview(year: Optional[int] = None, person: str = "", kind: str = "",
                     customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    entries = _finance_query(db, year, person.lower(), kind)
    all_entries = db.exec(select(FinanceEntry)).all()
    people = []
    for email in FINANCE_EMAILS:
        c = db.exec(select(Customer).where(Customer.email == email)).first()
        people.append({"email": email, "name": (c.name if c and c.name else email.split("@")[0])})
    return {
        "people": people,
        "years": sorted({e.entry_date.year for e in all_entries}, reverse=True),
        "entries": [_finance_dict(e) for e in entries],
        "summary": _finance_summary(entries),
    }

@app.post("/api/finance/entries")
def finance_create(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    user = _finance_user(customer_id, db)
    fields = _apply_money(_finance_fields(body), body, None)
    if "vat_to_person" not in fields:
        fields["vat_to_person"] = fields["entry_type"] == "investering"
    e = FinanceEntry(**fields, created_by=user.email)
    db.add(e); db.commit(); db.refresh(e)
    return _finance_dict(e)

@app.patch("/api/finance/entries/{entry_id}")
def finance_update(entry_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    e = db.get(FinanceEntry, entry_id)
    if not e:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    fields = _apply_money(_finance_fields(body, partial=True), body, e)
    # Is de BTW al als ontvangen gemarkeerd en verandert het BTW-bedrag? Dan klopt de uitbetaling niet meer:
    # zet 'm terug naar "te ontvangen", tenzij de aanvrager de uitbetaaldatum zelf meestuurt.
    if e.vat_paid_at and "vat_paid_at" not in fields and fields.get("vat_cents", e.vat_cents) != e.vat_cents:
        fields["vat_paid_at"] = None
    for k, v in fields.items():
        setattr(e, k, v)
    db.add(e); db.commit(); db.refresh(e)
    return _finance_dict(e)

@app.post("/api/finance/vat-payout")
def finance_vat_payout(body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    """Registreert in één keer dat de BTW van meerdere rekeningen is teruggegeven. Alles of niets."""
    _finance_user(customer_id, db)
    ids = body.get("entry_ids")
    if not isinstance(ids, list) or not ids or len(ids) > 500 or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise HTTPException(status_code=400, detail="Kies minstens één rekening")
    paid_at = _paid_date(body.get("paid_at"))
    if not paid_at:
        raise HTTPException(status_code=400, detail="Kies de datum van teruggave")
    ids = list(dict.fromkeys(ids))
    entries = db.exec(select(FinanceEntry).where(FinanceEntry.id.in_(ids))).all()
    if len(entries) != len(ids):
        raise HTTPException(status_code=404, detail="Een of meer rekeningen bestaan niet meer. Ververs de pagina.")
    if any(not e.vat_to_person for e in entries):
        raise HTTPException(status_code=400, detail="Bij een of meer rekeningen gaat de BTW niet terug naar de persoon")
    if any(e.vat_paid_at for e in entries):
        raise HTTPException(status_code=409, detail="Bij een of meer rekeningen is de BTW al als teruggegeven geregistreerd. Ververs de pagina.")
    for e in entries:
        e.vat_paid_at = paid_at
        db.add(e)
    db.commit()
    return {"updated": len(entries), "total_cents": sum(e.vat_cents for e in entries), "paid_at": paid_at.isoformat()}

@app.delete("/api/finance/entries/{entry_id}")
def finance_delete(entry_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    e = db.get(FinanceEntry, entry_id)
    if not e:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    att = db.get(FinanceAttachment, entry_id)
    if att: db.delete(att)
    db.delete(e); db.commit()
    return {"ok": True}

def _sniff_file(data: bytes) -> Optional[tuple]:
    if data[:5] == b"%PDF-": return ("application/pdf", "pdf")
    if data[:3] == b"\xff\xd8\xff": return ("image/jpeg", "jpg")
    if data[:8] == b"\x89PNG\r\n\x1a\n": return ("image/png", "png")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP": return ("image/webp", "webp")
    return None

@app.post("/api/finance/entries/{entry_id}/attachment")
async def finance_upload(entry_id: int, file: UploadFile = File(...), customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    e = db.get(FinanceEntry, entry_id)
    if not e:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    data = await file.read(FINANCE_MAX_FILE + 1)
    if len(data) > FINANCE_MAX_FILE:
        raise HTTPException(status_code=413, detail="Bestand is te groot (max 10 MB)")
    kind = _sniff_file(data)
    if not kind:
        raise HTTPException(status_code=415, detail="Alleen PDF, JPG, PNG of WEBP")
    mime, ext = kind
    raw_name = (file.filename or "rekening").replace("\\", "/").rsplit("/", 1)[-1]          # alleen de bestandsnaam, geen pad
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name.rsplit(".", 1)[0]).strip("._-")[:60] or "rekening"
    att = db.get(FinanceAttachment, entry_id)
    if att: att.data = data
    else: db.add(FinanceAttachment(entry_id=entry_id, data=data))
    e.attachment_name, e.attachment_mime = f"{base}.{ext}", mime
    db.add(e); db.commit()
    return _finance_dict(e)

@app.get("/api/finance/entries/{entry_id}/attachment")
def finance_download(entry_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    e, att = db.get(FinanceEntry, entry_id), db.get(FinanceAttachment, entry_id)
    if not e or not att:
        raise HTTPException(status_code=404, detail="Geen bijlage")
    return Response(content=att.data, media_type=e.attachment_mime or "application/octet-stream", headers={
        "Content-Disposition": f'inline; filename="{e.attachment_name or "rekening"}"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })

@app.delete("/api/finance/entries/{entry_id}/attachment")
def finance_remove_attachment(entry_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    e = db.get(FinanceEntry, entry_id)
    if not e:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    att = db.get(FinanceAttachment, entry_id)
    if att: db.delete(att)
    e.attachment_name = e.attachment_mime = ""
    db.add(e); db.commit()
    return _finance_dict(e)

def _csv_text(v: str) -> str:
    v = str(v or "")
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v   # voorkomt formule-injectie in Excel

def _eur(cents: int) -> str:
    return f"{cents / 100:.2f}".replace(".", ",")

@app.get("/api/finance/export")
def finance_export(year: Optional[int] = None, person: str = "", kind: str = "",
                   customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _finance_user(customer_id, db)
    names = {}
    for email in FINANCE_EMAILS:
        c = db.exec(select(Customer).where(Customer.email == email)).first()
        names[email] = c.name if c and c.name else email
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Datum", "Soort", "Persoon", "Omschrijving", "Leverancier", "Bedrag incl. BTW", "BTW-tarief %",
                "BTW-bedrag", "Bedrag excl. BTW", "In aangifte", "BTW terug naar persoon", "BTW uitbetaald op", "Notities"])
    for e in reversed(_finance_query(db, year, person.lower(), kind)):
        w.writerow([e.entry_date.isoformat(), "Investering (inbreng)" if e.entry_type == "investering" else "Privé uitgave",
                    _csv_text(names.get(e.person_email, e.person_email)), _csv_text(e.description), _csv_text(e.supplier),
                    _eur(e.amount_cents), f"{e.vat_rate:g}", _eur(e.vat_cents), _eur(e.amount_cents - e.vat_cents),
                    "ja" if e.in_tax_return else "nee", "ja" if e.vat_to_person else "nee",
                    e.vat_paid_at.isoformat() if e.vat_paid_at else "", _csv_text(e.notes)])
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="inbreng-btw-{year or "alle-jaren"}.csv"', "Cache-Control": "private, no-store",
    })

# ── Bartender PIN relay ───────────────────────────────────────────────────────

@app.get("/api/machines/{machine_id}/bartender-pin")
async def get_bartender_pin(machine_id: str, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "get_bartender_pin"})

@app.post("/api/machines/{machine_id}/bartender-pin")
async def set_bartender_pin(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({
        "type":      "set_bartender_pin",
        "admin_pin": body.get("admin_pin"),
        "new_pin":   body.get("new_pin"),
    })

# ── Pompen relay ──────────────────────────────────────────────────────────────

# Functies die nieuwe machinecode nodig hebben, met de minimale machine-versie. Een oudere machine kent het
# berichttype niet en zou 30 seconden niet reageren; we geven liever meteen een duidelijke melding.
# Voeg hier een regel toe bij elke nieuwe functie die ook in de machine-software (mixmate-repo) zit.
FEATURE_MIN_VERSION = {
    "restart_app": "6.2.27",
    "create_pump": "6.2.30",
    "delete_pump": "6.2.30",
    "get_pumps_full": "6.2.31",
}

def _version_tuple(v: str) -> tuple:
    try:
        return tuple(int(x) for x in (v or "").strip().lstrip("v").split(".")[:3])
    except ValueError:
        return ()

def _machine_features(version: str) -> dict:
    """Welke gated functies deze machine-versie kent. Onbekende versie = alles toestaan (geen valse blokkades)."""
    have = _version_tuple(version)
    return {f: (not have or have >= _version_tuple(v)) for f, v in FEATURE_MIN_VERSION.items()}

def _require_machine_feature(machine_id: str, feature: str, db: Session):
    needed = FEATURE_MIN_VERSION.get(feature)
    machine = db.exec(select(Machine).where(Machine.machine_id == machine_id)).first()
    have = _version_tuple(machine.version if machine else "")
    if needed and have and have < _version_tuple(needed):
        raise HTTPException(
            status_code=426,
            detail=f"Deze functie vereist machine-versie {needed}. Deze machine draait {machine.version}. Werk de machine eerst bij (Instellingen → Update nu).",
        )

# Pompen aanmaken/verwijderen is bewust beperkt tot beheerders (ADMIN_EMAILS) en accounts uit
# PUMP_ADMIN_EMAILS: een pomp heeft een gpio_pin en stuurt echte hardware aan.
PUMP_ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("PUMP_ADMIN_EMAILS", "").split(",") if e.strip()}

def _require_pump_admin(customer_id: int, db: Session):
    """Toegestaan: beheerders (ADMIN_EMAILS), PUMP_ADMIN_EMAILS, of een uitgenodigde, actieve medewerker
    met een @mixmate.nl-adres. Registratie verifieert e-mailadressen niet, dus alleen het domein
    controleren zou onveilig zijn: het account moet aan een Employee-record gekoppeld zijn."""
    customer = db.get(Customer, customer_id)
    email = (customer.email if customer else "").lower()
    if email in ADMIN_EMAILS or email in PUMP_ADMIN_EMAILS:
        return
    if email.endswith("@mixmate.nl"):
        emp = db.exec(select(Employee).where(Employee.customer_id == customer_id)).first()
        if emp and emp.active:
            return
    raise HTTPException(status_code=403, detail="Alleen beheerders en medewerkers mogen pompen aanmaken of verwijderen")

@app.post("/api/machines/{machine_id}/pumps")
async def create_pump(machine_id: str, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _require_pump_admin(customer_id, db)
    _require_machine_feature(machine_id, "create_pump", db)
    try:
        data = {
            "slot": int(body["slot"]),
            "gpio_pin": int(body["gpio_pin"]),
            "pump_type": str(body.get("pump_type", "peristaltic")),
            "ml_per_second": float(body.get("ml_per_second", 1.0)),
            "enabled": bool(body.get("enabled", True)),
            "ingredient_id": body.get("ingredient_id"),
        }
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="slot en gpio_pin zijn verplicht (getallen)")
    return await _get_conn(machine_id, customer_id, db).request({"type": "create_pump", "data": data})

@app.delete("/api/machines/{machine_id}/pumps/{pump_id}")
async def delete_pump(machine_id: str, pump_id: int, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    _require_pump_admin(customer_id, db)
    _require_machine_feature(machine_id, "delete_pump", db)
    return await _get_conn(machine_id, customer_id, db).request({"type": "delete_pump", "id": pump_id})

@app.patch("/api/machines/{machine_id}/pumps/{pump_id}")
async def update_pump(machine_id: str, pump_id: int, body: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    return await _get_conn(machine_id, customer_id, db).request({"type": "update_pump", "id": pump_id, "data": body})

# ── Helpers ───────────────────────────────────────────────────────────────────

def _flush_info(machine_id: str, db: Session) -> dict:
    last = db.exec(select(FlushLog).where(FlushLog.machine_id == machine_id).order_by(FlushLog.flushed_at.desc()).limit(1)).first()
    schedule = db.exec(select(FlushSchedule).where(FlushSchedule.machine_id == machine_id)).first()
    days_since = (datetime.utcnow() - last.flushed_at).days if last else None
    overdue = (schedule.enabled and (days_since is None or days_since >= 7)) if schedule else False
    return {"days_since_flush": days_since, "flush_overdue": overdue}

def _machine_dict(m: Machine) -> dict:
    return {
        "machine_id":               m.machine_id,
        "name":                     m.name,
        "model":                    m.model,
        "version":                  m.version,
        "serial_number":            m.serial_number,
        "serial_number_confirmed":  m.serial_number_confirmed,
        "paired":                   m.paired,
        "last_seen":                m.last_seen.isoformat() if m.last_seen else None,
        "blocked":                  m.blocked,
        "blocked_by":               m.blocked_by,
        "blocked_reason":           m.blocked_reason,
        "features":                 _machine_features(m.version),
    }

# ── Webshop ───────────────────────────────────────────────────────────────────

def _get_shop_settings(db: Session) -> ShopSettings:
    s = db.exec(select(ShopSettings)).first()
    if not s:
        s = ShopSettings()
        db.add(s)
        db.commit()
        db.refresh(s)
    return s

# ── Series ───────────────────────────────────────────────────────────────────

@app.get("/api/shop/series")
def get_series(db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    return db.exec(select(GlassSeries).order_by(GlassSeries.sort_order)).all()

@app.get("/api/shop/series/public")
def get_series_public(db: Session = Depends(get_session)):
    return db.exec(select(GlassSeries).order_by(GlassSeries.sort_order)).all()

@app.post("/api/shop/series")
def create_series(data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    s = GlassSeries(name=data.get("name",""), description=data.get("description",""), sort_order=data.get("sort_order",0))
    db.add(s); db.commit(); db.refresh(s)
    return s

@app.patch("/api/shop/series/{series_id}")
def update_series(series_id: int, data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    s = db.get(GlassSeries, series_id)
    if not s: raise HTTPException(404)
    for k in ("name","description","sort_order"):
        if k in data: setattr(s, k, data[k])
    db.add(s); db.commit(); db.refresh(s)
    return s

@app.delete("/api/shop/series/{series_id}")
def delete_series(series_id: int, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    s = db.get(GlassSeries, series_id)
    if not s: raise HTTPException(404)
    # ontkoppel producten
    for p in db.exec(select(GlassProduct).where(GlassProduct.series_id == series_id)).all():
        p.series_id = None; db.add(p)
    db.delete(s); db.commit()
    return {"ok": True}

# ── Shop settings ─────────────────────────────────────────────────────────────

@app.get("/api/shop/settings")
def get_shop_settings(db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    return _get_shop_settings(db)

@app.post("/api/shop/settings")
def save_shop_settings(data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    s = _get_shop_settings(db)
    allowed = {"company_name","address_line1","address_line2","postal_code","city","country",
               "kvk","btw_number","iban","email","phone","website","btw_rate",
               "invoice_prefix","payment_days","invoice_note"}
    for k, v in data.items():
        if k in allowed:
            setattr(s, k, v)
    db.add(s); db.commit(); db.refresh(s)
    return s

@app.get("/api/shop/products/public")
def get_products_public(db: Session = Depends(get_session)):
    products = db.exec(select(GlassProduct).where(GlassProduct.active == True).order_by(GlassProduct.series_id.nulls_last(), GlassProduct.id)).all()
    # Strip inkoopprijs uit publieke response
    return [{"id": p.id, "name": p.name, "description": p.description, "volume_ml": p.volume_ml, "price_excl": p.price_excl, "unit": p.unit, "min_order": p.min_order, "active": p.active, "image_url": p.image_url, "series_id": p.series_id} for p in products]

@app.get("/api/glass-catalog")
def get_glass_catalog(db: Session = Depends(get_session)):
    """Publiek endpoint voor Pi-machines: geeft actieve glazen met volume en afbeelding."""
    products = db.exec(select(GlassProduct).where(GlassProduct.active == True).order_by(GlassProduct.series_id.nulls_last(), GlassProduct.id)).all()
    return [{"id": p.id, "name": p.name, "volume_ml": p.volume_ml, "image_url": p.image_url} for p in products]

@app.get("/api/shop/products")
def get_products(db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    return db.exec(select(GlassProduct).order_by(GlassProduct.id)).all()

@app.post("/api/shop/products")
def create_product(data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    p = GlassProduct(
        name=data.get("name",""),
        description=data.get("description",""),
        volume_ml=float(data.get("volume_ml", 0)),
        price_excl=float(data.get("price_excl", 0)),
        purchase_price=float(data.get("purchase_price", 0)),
        unit=data.get("unit","stuk"),
        min_order=int(data.get("min_order", 1)),
        image_url=data.get("image_url",""),
        active=data.get("active", True),
        series_id=data.get("series_id") or None,
    )
    db.add(p); db.commit(); db.refresh(p)
    return p

@app.patch("/api/shop/products/{product_id}")
def update_product(product_id: int, data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    p = db.get(GlassProduct, product_id)
    if not p: raise HTTPException(404, "Product niet gevonden")
    for k in ("name","description","volume_ml","price_excl","purchase_price","unit","min_order","image_url","active","series_id"):
        if k in data:
            setattr(p, k, data[k])
    db.add(p); db.commit(); db.refresh(p)
    return p

@app.delete("/api/shop/products/{product_id}")
def delete_product(product_id: int, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    p = db.get(GlassProduct, product_id)
    if not p: raise HTTPException(404, "Product niet gevonden")
    db.delete(p); db.commit()
    return {"ok": True}

@app.post("/api/shop/faire-import")
async def faire_import(data: dict, _=Depends(verify_admin_user)):
    """Haal productdata op van een Faire-productpagina."""
    import re, json as _json, random, string
    url = (data.get("url") or "").strip()
    if not url or "faire.com" not in url:
        raise HTTPException(400, "Geef een geldige Faire-product-URL op")

    # Normaliseer URL naar faire.com/product/p_xxx
    m = re.search(r'(p_[a-z0-9]+)', url)
    if not m:
        raise HTTPException(400, "Kon geen product-ID vinden in de URL.")
    product_token = m.group(1)
    fetch_url = f"https://www.faire.com/product/{product_token}"

    try:
        import cloudscraper
        scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "darwin", "mobile": False})
        resp = await asyncio.get_event_loop().run_in_executor(
            None, lambda: scraper.get(fetch_url, timeout=20)
        )
    except Exception as e:
        raise HTTPException(502, f"Kan Faire niet bereiken: {e}")

    if resp.status_code == 403:
        raise HTTPException(403, "Faire blokkeert de automatische ophaalpoging.")
    if resp.status_code != 200:
        raise HTTPException(502, f"Faire gaf status {resp.status_code}")

    html = resp.text

    # Parse __NEXT_DATA__ — Faire/Next.js stopt hier alle productdata in
    nd_match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    product = {}

    if nd_match:
        try:
            nd = _json.loads(nd_match.group(1))

            def _find_product(obj, token, depth=0):
                """Zoek recursief naar het product-object met de juiste token."""
                if depth > 8 or not isinstance(obj, (dict, list)):
                    return None
                if isinstance(obj, list):
                    for item in obj:
                        r = _find_product(item, token, depth + 1)
                        if r: return r
                if isinstance(obj, dict):
                    if obj.get("token") == token and obj.get("name"):
                        return obj
                    for v in obj.values():
                        r = _find_product(v, token, depth + 1)
                        if r: return r
                return None

            p = _find_product(nd, product_token) or {}

            if p:
                # Prijs (Faire slaat op in centen)
                price_cents = (
                    p.get("retailWholesalePrice") or
                    p.get("wholesalePrice") or
                    p.get("priceMin") or
                    p.get("price") or 0
                )
                price_excl = round(price_cents / 100, 2) if price_cents else 0

                # Afbeelding
                imgs = p.get("images") or p.get("photos") or []
                img_url = ""
                if imgs:
                    first = imgs[0]
                    img_url = (first.get("url") or first.get("src") or "") if isinstance(first, dict) else str(first)

                # Omschrijving — strip HTML-tags
                raw_desc = p.get("description") or p.get("shortDescription") or ""
                clean_desc = re.sub(r'<[^>]+>', '', raw_desc).strip()

                product = {
                    "name": p.get("name") or "",
                    "description": clean_desc,
                    "price_excl": price_excl,
                    "image_url": img_url,
                    "min_order": int(p.get("minimumOrderQuantity") or p.get("moq") or 1),
                    "unit": "stuk",
                }
        except Exception:
            pass

    # Fallback: JSON-LD structured data
    if not product.get("name"):
        ld_match = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        if ld_match:
            try:
                ld = _json.loads(ld_match.group(1))
                if isinstance(ld, list): ld = ld[0]
                price_str = (ld.get("offers") or {}).get("price") or "0"
                product = {
                    "name": ld.get("name") or "",
                    "description": re.sub(r'<[^>]+>', '', ld.get("description") or "").strip(),
                    "price_excl": float(price_str) if price_str else 0,
                    "image_url": ld.get("image") or "",
                    "min_order": 1,
                    "unit": "stuk",
                }
            except Exception:
                pass

    # Fallback: Open Graph meta-tags
    if not product.get("name"):
        og = lambda prop: (re.search(rf'<meta property="{prop}" content="([^"]+)"', html) or [None, ""])[1]
        product = {
            "name": og("og:title"),
            "description": og("og:description"),
            "price_excl": 0,
            "image_url": og("og:image"),
            "min_order": 1,
            "unit": "stuk",
        }

    if not product.get("name"):
        raise HTTPException(422, "Kon geen productdata vinden. Zorg dat je een directe productlink gebruikt (faire.com/product/p_xxx).")

    return product

@app.post("/api/shop/ai-description")
async def ai_description(data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    """Genereer een professionele productbeschrijving via Claude."""
    import anthropic as _anthropic
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise HTTPException(503, "ANTHROPIC_API_KEY niet ingesteld")

    name        = data.get("name", "")
    description = data.get("description", "")
    price_excl  = data.get("price_excl", 0)
    unit        = data.get("unit", "stuk")
    min_order   = data.get("min_order", 1)

    prompt = f"""Je bent copywriter voor MIXMATE. MIXMATE levert barartikelen — voornamelijk glazen — aan horecabedrijven in Nederland. De glazen worden gebruikt in de MIXMATE cocktailmachine: klanten koppelen een glas aan hun machine in het MIXMATE-portaal, waarna de machine automatisch de juiste hoeveelheid cocktail inschenkt.

Geef een JSON-object terug met twee velden: "name" en "description".

Product (ruwe naam van leverancier): {name}
Minimale afname: {min_order} {unit}

Instructies voor "name":
- Formaat: [Type] [getal] cl – [Merknaam/Serie]
- EXACT deze schrijfwijze: "cl" altijd in kleine letters, nooit "CL" of "Cl"
- Het streepje is altijd een em-dash "–" (niet "-")
- Alleen het eerste woord van het type begint met een hoofdletter, de rest lowercase
- Voorbeelden: "Waterglas 24 cl – Melodia", "Longdrinkglas 36 cl – Archipelago", "Champagneglas 15 cl – Enoteca"
- Type in het Nederlands (waterglas, longdrinkglas, wijnglas, champagneglas, etc.)
- Inhoud in cl alleen als bekend uit de naam
- Na de streep: alleen de serie- of merknaam, geen extra woorden
- Als er geen inhoud of merknaam bekend is, laat dat deel dan weg

Instructies voor "description":
- Professioneel, direct en zelfverzekerd — zoals mixmate.nl
- Spreek de horeca-inkoper aan (jij-vorm)
- Max 2 zinnen, gewone lopende tekst
- Vermeld dat het glas eenvoudig toe te voegen is aan de MIXMATE cocktailmachine
- Benadruk kwaliteit en geschiktheid voor professioneel gebruik
- Geen prijsinformatie, geen "Faire", geen leveranciersnamen
- Geen markdown of vetgedrukte tekst

Geef ALLEEN het JSON-object terug, niets anders."""

    client = _anthropic.AsyncAnthropic(api_key=api_key)
    msg = await client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=400,
        messages=[{"role": "user", "content": prompt}],
    )
    def _normalize_product_name(raw: str) -> str:
        """Zet naam om naar 'Waterglas 24 cl – Melodia' formaat."""
        import re as _re
        def _fix_type(s: str) -> str:
            words = s.strip().split()
            result = []
            for i, w in enumerate(words):
                if w.upper() == 'CL':
                    result.append('cl')
                elif i == 0:
                    result.append(w.capitalize())
                else:
                    result.append(w.lower())
            return ' '.join(result)
        def _fix_brand(s: str) -> str:
            return s.strip().title()

        # Eerst proberen: split op em-dash of en-dash
        dash_parts = _re.split(r'\s*[–—]\s*', raw, maxsplit=1)
        if len(dash_parts) == 2:
            return f"{_fix_type(dash_parts[0])} – {_fix_brand(dash_parts[1])}"

        # Tweede poging: patroon "TYPE [GETAL] CL MERK" zonder streepje
        # bijv. "SHOTGLAS 8 CL TIMELESS" of "Longdrinkglas 36 cl Melodia"
        m = _re.match(r'^(.+?)\s+(\d+)\s+cl\s+(.+)$', raw.strip(), _re.IGNORECASE)
        if m:
            type_part = _fix_type(m.group(1))
            vol = m.group(2)
            brand = _fix_brand(m.group(3))
            return f"{type_part} {vol} cl – {brand}"

        # Fallback: alleen casing fixen
        return _fix_type(raw)

    def _find_or_create_series(normalized_name: str) -> Optional[int]:
        """Extraheer serie-naam uit 'Type cl – Serie' en zoek/maak serie aan."""
        import re as _re2
        m = _re2.search(r'–\s*(.+)$', normalized_name)
        if not m:
            return None
        serie_name = m.group(1).strip()
        if not serie_name:
            return None
        all_series = db.exec(select(GlassSeries)).all()
        for s in all_series:
            if s.name.lower() == serie_name.lower():
                return s.id
        new_series = GlassSeries(name=serie_name)
        db.add(new_series)
        db.commit()
        db.refresh(new_series)
        return new_series.id

    import json as _json2
    try:
        result = _json2.loads(msg.content[0].text.strip())
        raw_name = result.get("name", name)
        norm_name = _normalize_product_name(raw_name)
        series_id = _find_or_create_series(norm_name)
        return {"name": norm_name, "description": result.get("description", ""), "series_id": series_id}
    except Exception:
        norm_name = _normalize_product_name(name)
        series_id = _find_or_create_series(norm_name)
        return {"name": norm_name, "description": msg.content[0].text.strip(), "series_id": series_id}

@app.post("/api/shop/orders")
async def place_order(data: dict, customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    settings = _get_shop_settings(db)
    items_data = data.get("items", [])
    if not items_data:
        raise HTTPException(400, "Geen producten geselecteerd")

    customer = db.get(Customer, customer_id)
    order = GlassOrder(
        customer_name=customer.name,
        customer_email=customer.email,
        customer_company=data.get("customer_company") or customer.company or "",
        customer_phone=data.get("customer_phone") or customer.phone or "",
        address_line1=data.get("address_line1") or customer.address_line1 or "",
        postal_code=data.get("postal_code") or customer.postal_code or "",
        city=data.get("city") or customer.city or "",
        country=data.get("country") or customer.country or "Nederland",
        notes=data.get("notes",""),
        btw_rate_snapshot=settings.btw_rate,
    )
    db.add(order); db.commit(); db.refresh(order)

    for item in items_data:
        product = db.get(GlassProduct, int(item["product_id"]))
        if not product or not product.active:
            continue
        qty = max(1, int(item.get("quantity", 1)))
        oi = GlassOrderItem(
            order_id=order.id,
            product_id=product.id,
            product_name=product.name,
            price_excl=product.price_excl,
            quantity=qty,
        )
        db.add(oi)
    db.commit()

    # Bevestigingsmail naar klant + notificatie naar admin
    order_items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == order.id)).all()
    asyncio.create_task(_send_order_confirmation(order, order_items))

    return {"ok": True, "order_id": order.id}

@app.get("/api/shop/orders")
def get_orders(db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    orders = db.exec(select(GlassOrder).order_by(GlassOrder.created_at.desc())).all()
    result = []
    for o in orders:
        items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == o.id)).all()
        total_excl = sum(i.price_excl * i.quantity for i in items)
        result.append({**o.model_dump(), "items": [i.model_dump() for i in items], "total_excl": total_excl})
    return result

@app.get("/api/shop/orders/{order_id}")
def get_order(order_id: int, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    o = db.get(GlassOrder, order_id)
    if not o: raise HTTPException(404, "Bestelling niet gevonden")
    items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == order_id)).all()
    return {**o.model_dump(), "items": [i.model_dump() for i in items]}

@app.patch("/api/shop/orders/{order_id}/status")
async def update_order_status(order_id: int, data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    o = db.get(GlassOrder, order_id)
    if not o: raise HTTPException(404, "Bestelling niet gevonden")
    old_status = o.status
    new_status = data.get("status", o.status)
    o.status = new_status
    db.add(o); db.commit(); db.refresh(o)

    if new_status != old_status and o.customer_email:
        asyncio.create_task(_send_status_email(o, new_status))

    return {"ok": True}

_STATUS_EMAIL_SUBJECTS = {
    "bevestigd":   "Uw bestelling is bevestigd — MIXMATE",
    "verzonden":   "Uw bestelling is verzonden — MIXMATE",
    "afgeleverd":  "Uw bestelling is afgeleverd — MIXMATE",
    "geannuleerd": "Uw bestelling is geannuleerd — MIXMATE",
}

_STATUS_EMAIL_BODY = {
    "bevestigd": (
        "Goed nieuws! Wij hebben uw bestelling beoordeeld en goedgekeurd.",
        "Wij bereiden uw bestelling voor en nemen contact met u op zodra deze verzonden is."
    ),
    "verzonden": (
        "Uw bestelling is onderweg!",
        "Uw bestelling is zojuist verzonden. U ontvangt deze binnen de afgesproken levertijd."
    ),
    "afgeleverd": (
        "Uw bestelling is afgeleverd.",
        "Wij hopen dat u tevreden bent met uw bestelling. Neem contact met ons op als er vragen zijn."
    ),
    "geannuleerd": (
        "Uw bestelling is geannuleerd.",
        "Uw bestelling is helaas geannuleerd. Neem contact met ons op als u vragen heeft."
    ),
}

def _email_base(content: str) -> str:
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f5f5f7;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f5f5f7;padding:40px 0">
  <tr><td align="center">
    <table width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;margin:0 auto">

      <!-- Header -->
      <tr><td style="background:#1d1d1f;border-radius:16px 16px 0 0;padding:28px 36px">
        <table cellpadding="0" cellspacing="0"><tr>
          <td style="color:#ffffff;font-size:20px;font-weight:800;letter-spacing:-0.5px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif">MIXMATE</td>
          <td style="padding-left:14px;color:#6e6e73;font-size:13px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif">Glazenwinkel</td>
        </tr></table>
      </td></tr>

      <!-- Body -->
      <tr><td style="background:#ffffff;padding:36px 36px 28px">
        {content}
      </td></tr>

      <!-- Footer -->
      <tr><td style="background:#f5f5f7;border-radius:0 0 16px 16px;padding:20px 36px;text-align:center">
        <p style="margin:0;font-size:12px;color:#aeaeb2;line-height:1.6">
          MIXMATE &bull; Nijenkerckestraat 14, 7482 ZZ Haaksbergen<br>
          <a href="https://mixmate.nl" style="color:#aeaeb2;text-decoration:none">mixmate.nl</a>
        </p>
      </td></tr>

    </table>
  </td></tr>
</table>
</body></html>"""

async def _send_status_email(order: GlassOrder, status: str):
    subject = _STATUS_EMAIL_SUBJECTS.get(status)
    body = _STATUS_EMAIL_BODY.get(status)
    if not subject or not body:
        return
    heading, detail = body

    icons = {
        "bevestigd":   ("✓", "#34c759", "#edfaf1"),
        "verzonden":   ("→", "#007aff", "#edf4ff"),
        "afgeleverd":  ("✓", "#34c759", "#edfaf1"),
        "geannuleerd": ("✕", "#ff3b30", "#fff1f0"),
    }
    icon, color, bg = icons.get(status, ("·", "#6e6e73", "#f5f5f7"))

    content = f"""
      <div style="width:48px;height:48px;border-radius:50%;background:{bg};display:flex;align-items:center;justify-content:center;margin:0 0 20px">
        <span style="font-size:22px;color:{color};font-weight:700">{icon}</span>
      </div>
      <h1 style="margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;letter-spacing:-0.3px">{heading}</h1>
      <p style="margin:0 0 24px;font-size:14px;color:#6e6e73">MIXMATE Glazenwinkel</p>
      <p style="margin:0 0 12px;font-size:15px;color:#1d1d1f">Beste {order.customer_name},</p>
      <p style="margin:0 0 24px;font-size:15px;color:#3a3a3c;line-height:1.6">{detail}</p>
      {"<div style='background:#f5f5f7;border-radius:10px;padding:14px 18px;font-size:14px;color:#6e6e73;margin-bottom:24px'>Factuurnummer: <strong style=color:#1d1d1f>" + order.invoice_number + "</strong></div>" if order.invoice_number else ""}
      <hr style="border:none;border-top:1px solid #f2f2f7;margin:24px 0">
      <p style="margin:0;font-size:14px;color:#6e6e73;line-height:1.6">Met vriendelijke groet,<br>
      <strong style="color:#1d1d1f">Het MIXMATE team</strong></p>
    """
    await _resend(to=order.customer_email, subject=subject, html=_email_base(content))

@app.patch("/api/shop/orders/{order_id}/payment")
async def update_payment_status(order_id: int, data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    o = db.get(GlassOrder, order_id)
    if not o: raise HTTPException(404, "Bestelling niet gevonden")
    old_ps = o.payment_status
    ps = data.get("payment_status", o.payment_status)
    o.payment_status = ps
    o.paid_at = datetime.utcnow() if ps == "betaald" and not o.paid_at else (None if ps != "betaald" else o.paid_at)
    db.add(o); db.commit(); db.refresh(o)
    if ps == "betaald" and old_ps != "betaald" and o.customer_email:
        asyncio.create_task(_send_payment_confirmation(o))
    return {"ok": True, "payment_status": o.payment_status, "paid_at": o.paid_at}

async def _send_payment_confirmation(order: GlassOrder):
    paid_date = order.paid_at.strftime("%-d %B %Y") if order.paid_at else ""
    content = f"""
      <div style="width:48px;height:48px;border-radius:50%;background:#edfaf1;text-align:center;line-height:48px;margin:0 0 20px;font-size:22px">✓</div>
      <h1 style="margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;letter-spacing:-0.3px">Betaling ontvangen</h1>
      <p style="margin:0 0 28px;font-size:14px;color:#6e6e73">MIXMATE Glazenwinkel</p>

      <p style="margin:0 0 12px;font-size:15px;color:#1d1d1f">Beste {order.customer_name},</p>
      <p style="margin:0 0 24px;font-size:15px;color:#3a3a3c;line-height:1.6">
        Wij hebben uw betaling succesvol ontvangen en verwerkt. Hartelijk dank!
      </p>

      <div style="background:#edfaf1;border-radius:10px;padding:18px 20px;margin:0 0 28px">
        <table width="100%" cellpadding="0" cellspacing="0">
          {"<tr><td style='font-size:13px;color:#6e6e73;padding:3px 0'>Factuurnummer</td><td style='font-size:14px;font-weight:600;color:#1d1d1f;text-align:right'>" + order.invoice_number + "</td></tr>" if order.invoice_number else ""}
          <tr><td style="font-size:13px;color:#6e6e73;padding:3px 0">Betaaldatum</td><td style="font-size:14px;font-weight:600;color:#1d1d1f;text-align:right">{paid_date}</td></tr>
          <tr><td style="font-size:13px;color:#6e6e73;padding:3px 0">Status</td><td style="font-size:14px;font-weight:600;color:#34c759;text-align:right">Betaald</td></tr>
        </table>
      </div>

      <hr style="border:none;border-top:1px solid #f2f2f7;margin:24px 0">
      <p style="margin:0;font-size:14px;color:#6e6e73;line-height:1.6">Met vriendelijke groet,<br>
      <strong style="color:#1d1d1f">Het MIXMATE team</strong></p>
    """
    await _resend(
        to=order.customer_email,
        subject="Betaling ontvangen — MIXMATE",
        html=_email_base(content),
    )

@app.get("/api/shop/my-orders")
def get_my_orders(customer_id: int = Depends(verify_token), db: Session = Depends(get_session)):
    orders = db.exec(select(GlassOrder).where(GlassOrder.customer_email ==
        db.get(Customer, customer_id).email).order_by(GlassOrder.created_at.desc())).all()
    result = []
    for o in orders:
        items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == o.id)).all()
        total_excl = sum(i.price_excl * i.quantity for i in items)
        result.append({**o.model_dump(), "items": [i.model_dump() for i in items], "total_excl": total_excl})
    return result

@app.delete("/api/shop/orders/{order_id}")
def delete_order(order_id: int, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    o = db.get(GlassOrder, order_id)
    if not o: raise HTTPException(404, "Bestelling niet gevonden")
    for item in db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == order_id)).all():
        db.delete(item)
    db.flush()
    db.delete(o)
    db.commit()
    return {"ok": True}

@app.post("/api/shop/orders/{order_id}/refund")
def set_refund(order_id: int, data: dict, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    o = db.get(GlassOrder, order_id)
    if not o: raise HTTPException(404, "Bestelling niet gevonden")
    o.refund_amount = float(data.get("refund_amount", 0))
    o.refund_reason = data.get("refund_reason", "")
    o.refund_at = datetime.utcnow() if o.refund_amount > 0 else None
    db.add(o); db.commit(); db.refresh(o)
    return {"ok": True}

@app.get("/api/shop/report")
def get_shop_report(year: int, month: int, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    from calendar import monthrange
    _, last_day = monthrange(year, month)
    start = datetime(year, month, 1)
    end   = datetime(year, month, last_day, 23, 59, 59)

    orders = db.exec(
        select(GlassOrder)
        .where(GlassOrder.created_at >= start)
        .where(GlassOrder.created_at <= end)
        .where(GlassOrder.status != "geannuleerd")
        .order_by(GlassOrder.created_at)
    ).all()

    rows = []
    for o in orders:
        items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == o.id)).all()
        total_excl = sum(i.price_excl * i.quantity for i in items)
        btw_amount = total_excl * o.btw_rate_snapshot / 100
        total_incl = total_excl + btw_amount
        refund = o.refund_amount or 0.0
        rows.append({
            "id": o.id,
            "date": o.created_at.strftime("%Y-%m-%d"),
            "invoice_number": o.invoice_number,
            "customer": o.customer_company or o.customer_name,
            "status": o.status,
            "total_excl": round(total_excl, 2),
            "btw_rate": o.btw_rate_snapshot,
            "btw_amount": round(btw_amount, 2),
            "total_incl": round(total_incl, 2),
            "refund_amount": round(refund, 2),
            "refund_reason": o.refund_reason or "",
            "net_incl": round(total_incl - refund, 2),
        })

    total_excl   = round(sum(r["total_excl"] for r in rows), 2)
    total_btw    = round(sum(r["btw_amount"] for r in rows), 2)
    total_incl   = round(sum(r["total_incl"] for r in rows), 2)
    total_refund = round(sum(r["refund_amount"] for r in rows), 2)
    net_incl     = round(total_incl - total_refund, 2)
    net_excl     = round(total_excl - round(sum(r["refund_amount"] / (1 + r["btw_rate"] / 100) for r in rows), 2), 2)
    net_btw      = round(net_incl - net_excl, 2)

    return {
        "year": year, "month": month,
        "orders": rows,
        "totals": {
            "total_excl": total_excl,
            "total_btw": total_btw,
            "total_incl": total_incl,
            "total_refund": total_refund,
            "net_incl": net_incl,
            "net_excl": net_excl,
            "net_btw": net_btw,
        }
    }

@app.post("/api/shop/orders/{order_id}/invoice")
async def send_invoice(order_id: int, db: Session = Depends(get_session), _=Depends(verify_admin_user)):
    o = db.get(GlassOrder, order_id)
    if not o: raise HTTPException(404, "Bestelling niet gevonden")
    items = db.exec(select(GlassOrderItem).where(GlassOrderItem.order_id == order_id)).all()
    settings = _get_shop_settings(db)

    if not o.invoice_number:
        year = datetime.utcnow().year
        num = settings.next_invoice_number
        o.invoice_number = f"{settings.invoice_prefix}-{year}-{num:04d}"
        settings.next_invoice_number = num + 1
        db.add(settings)

    o.invoice_sent_at = datetime.utcnow()
    db.add(o); db.commit(); db.refresh(o)

    html = _build_invoice_html(o, items, settings)
    await _send_invoice_email(o, html, settings)

    return {"ok": True, "invoice_number": o.invoice_number, "html": html}

def _build_invoice_html(order: GlassOrder, items: list, settings: ShopSettings) -> str:
    total_excl = sum(i.price_excl * i.quantity for i in items)
    btw_amount = total_excl * settings.btw_rate / 100
    total_incl = total_excl + btw_amount
    due_date = (order.invoice_sent_at or datetime.utcnow()) + timedelta(days=settings.payment_days)

    rows = ""
    for item in items:
        subtotal = item.price_excl * item.quantity
        rows += f"""
        <tr>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0">{item.product_name}</td>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0;text-align:center">{item.quantity}</td>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0;text-align:right">€ {item.price_excl:,.2f}</td>
          <td style="padding:10px 0;border-bottom:1px solid #f0f0f0;text-align:right">€ {subtotal:,.2f}</td>
        </tr>"""

    address_parts = [settings.address_line1]
    if settings.address_line2: address_parts.append(settings.address_line2)
    address_parts += [f"{settings.postal_code} {settings.city}", settings.country]
    company_address = "<br>".join(p for p in address_parts if p.strip())

    customer_address = settings.address_line1
    customer_city = f"{order.postal_code} {order.city}".strip()

    return f"""<!DOCTYPE html>
<html lang="nl">
<head><meta charset="UTF-8"><title>Factuur {order.invoice_number}</title>
<style>
  body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#1d1d1f;margin:0;padding:0;background:#f5f5f7}}
  .page{{max-width:720px;margin:0 auto;background:#fff;padding:48px 56px}}
  h1{{font-size:28px;font-weight:800;margin:0 0 4px;color:#1d1d1f}}
  table{{width:100%;border-collapse:collapse}}
  th{{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#6e6e73;padding:8px 0;border-bottom:2px solid #1d1d1f;text-align:left}}
  th:last-child,th:nth-child(3),th:nth-child(2){{text-align:right}}
  th:nth-child(2){{text-align:center}}
  .total-row td{{padding:8px 0;font-weight:600}}
  .grand-total td{{padding:12px 0;font-size:17px;font-weight:800;border-top:2px solid #1d1d1f}}
  @media print{{body{{background:#fff}}.page{{padding:0}}}}
</style></head>
<body><div class="page">
  <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:48px">
    <div>
      <h1>{settings.company_name or "MIXMATE"}</h1>
      <div style="font-size:13px;color:#6e6e73;margin-top:6px;line-height:1.6">{company_address}</div>
      {f'<div style="font-size:13px;color:#6e6e73">KVK: {settings.kvk}</div>' if settings.kvk else ''}
      {f'<div style="font-size:13px;color:#6e6e73">BTW: {settings.btw_number}</div>' if settings.btw_number else ''}
    </div>
    <div style="text-align:right">
      <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#6e6e73;margin-bottom:4px">Factuur</div>
      <div style="font-size:22px;font-weight:800;color:#1d1d1f">{order.invoice_number}</div>
      <div style="font-size:13px;color:#6e6e73;margin-top:6px">Datum: {(order.invoice_sent_at or datetime.utcnow()).strftime('%d-%m-%Y')}</div>
      <div style="font-size:13px;color:#6e6e73">Vervaldatum: {due_date.strftime('%d-%m-%Y')}</div>
    </div>
  </div>

  <div style="background:#f5f5f7;border-radius:12px;padding:20px 24px;margin-bottom:40px">
    <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#6e6e73;margin-bottom:10px">Factuuradres</div>
    <div style="font-weight:600;color:#1d1d1f">{order.customer_company or order.customer_name}</div>
    {f'<div style="color:#1d1d1f">{order.customer_name}</div>' if order.customer_company else ''}
    {f'<div style="color:#6e6e73;font-size:14px">{order.address_line1}</div>' if order.address_line1 else ''}
    {f'<div style="color:#6e6e73;font-size:14px">{customer_city}</div>' if customer_city.strip() else ''}
    <div style="color:#6e6e73;font-size:14px">{order.country}</div>
    <div style="color:#6e6e73;font-size:14px;margin-top:4px">{order.customer_email}</div>
  </div>

  <table>
    <thead><tr>
      <th>Omschrijving</th><th style="text-align:center">Aantal</th>
      <th style="text-align:right">Prijs excl. BTW</th><th style="text-align:right">Subtotaal</th>
    </tr></thead>
    <tbody>{rows}</tbody>
    <tfoot>
      <tr class="total-row"><td colspan="3" style="text-align:right;padding-top:16px">Subtotaal excl. BTW</td><td style="text-align:right;padding-top:16px">€ {total_excl:,.2f}</td></tr>
      <tr class="total-row"><td colspan="3" style="text-align:right">BTW {settings.btw_rate:.0f}%</td><td style="text-align:right">€ {btw_amount:,.2f}</td></tr>
      <tr class="grand-total"><td colspan="3" style="text-align:right">Totaal incl. BTW</td><td style="text-align:right">€ {total_incl:,.2f}</td></tr>
    </tfoot>
  </table>

  {f'<div style="margin-top:32px;padding:16px 20px;background:#f5f5f7;border-radius:10px;font-size:14px;color:#1d1d1f"><strong>Betalingsinformatie</strong><br>Graag het bedrag van <strong>€ {total_incl:,.2f}</strong> binnen {settings.payment_days} dagen overmaken naar <strong>{settings.iban}</strong> onder vermelding van factuurnummer <strong>{order.invoice_number}</strong>.</div>' if settings.iban else ''}
  {f'<div style="margin-top:20px;font-size:13px;color:#6e6e73;line-height:1.6">{settings.invoice_note}</div>' if settings.invoice_note else ''}

  <div style="margin-top:48px;padding-top:24px;border-top:1px solid #f0f0f0;font-size:12px;color:#aeaeb2;text-align:center">
    {settings.company_name or "MIXMATE"}{f" · {settings.email}" if settings.email else ""}{f" · {settings.phone}" if settings.phone else ""}{f" · {settings.website}" if settings.website else ""}
  </div>
</div></body></html>"""

async def _send_invoice_email(order: GlassOrder, html: str, settings: ShopSettings):
    await _resend(
        to=order.customer_email,
        subject=f"Factuur {order.invoice_number} — {settings.company_name or 'MIXMATE'}",
        html=html,
        reply_to=settings.email or "",
    )

async def _send_order_confirmation(order: GlassOrder, items: list):
    total_excl = sum(i.price_excl * i.quantity for i in items)

    rows = "".join(f"""
      <tr>
        <td style="padding:12px 0;border-bottom:1px solid #f2f2f7;font-size:14px;color:#1d1d1f">{i.product_name}</td>
        <td style="padding:12px 0;border-bottom:1px solid #f2f2f7;font-size:14px;color:#6e6e73;text-align:center">{i.quantity}×</td>
        <td style="padding:12px 0;border-bottom:1px solid #f2f2f7;font-size:14px;color:#1d1d1f;text-align:right;font-weight:600">€ {(i.price_excl * i.quantity):,.2f}</td>
      </tr>""" for i in items)

    klant_content = f"""
      <h1 style="margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;letter-spacing:-0.3px">Bestelling ontvangen</h1>
      <p style="margin:0 0 28px;font-size:14px;color:#6e6e73">MIXMATE Glazenwinkel</p>

      <p style="margin:0 0 8px;font-size:15px;color:#1d1d1f">Beste {order.customer_name},</p>
      <p style="margin:0 0 24px;font-size:15px;color:#3a3a3c;line-height:1.6">
        Bedankt voor uw bestelling. Wij hebben uw aanvraag ontvangen en zullen deze zo spoedig mogelijk beoordelen.
      </p>

      <div style="background:#fff8ee;border-radius:10px;padding:16px 18px;margin:0 0 28px;font-size:14px;line-height:1.6">
        <strong style="color:#ff9500">Let op &mdash;</strong>
        <span style="color:#6e6e73"> Bestellingen worden door ons handmatig goedgekeurd. U ontvangt een bevestiging zodra uw bestelling is verwerkt. Dit kan enkele werkdagen duren.</span>
      </div>

      <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin-bottom:24px">
        <tr>
          <th style="padding:0 0 10px;font-size:12px;font-weight:600;color:#aeaeb2;text-transform:uppercase;letter-spacing:0.5px;text-align:left;border-bottom:2px solid #f2f2f7">Product</th>
          <th style="padding:0 0 10px;font-size:12px;font-weight:600;color:#aeaeb2;text-transform:uppercase;letter-spacing:0.5px;text-align:center;border-bottom:2px solid #f2f2f7">Aantal</th>
          <th style="padding:0 0 10px;font-size:12px;font-weight:600;color:#aeaeb2;text-transform:uppercase;letter-spacing:0.5px;text-align:right;border-bottom:2px solid #f2f2f7">Bedrag</th>
        </tr>
        {rows}
        <tr>
          <td colspan="2" style="padding:14px 0 0;font-size:14px;font-weight:600;color:#6e6e73">Totaal excl. BTW</td>
          <td style="padding:14px 0 0;font-size:16px;font-weight:700;color:#1d1d1f;text-align:right">€ {total_excl:,.2f}</td>
        </tr>
      </table>

      <hr style="border:none;border-top:1px solid #f2f2f7;margin:24px 0">
      <p style="margin:0;font-size:14px;color:#6e6e73;line-height:1.6">Met vriendelijke groet,<br>
      <strong style="color:#1d1d1f">Het MIXMATE team</strong></p>
    """

    admin_content = f"""
      <h1 style="margin:0 0 20px;font-size:20px;font-weight:700;color:#1d1d1f">🆕 Nieuwe bestelling</h1>

      <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:24px">
        {"<tr><td style='padding:6px 0;font-size:13px;color:#aeaeb2;width:110px'>Klant</td><td style='padding:6px 0;font-size:14px;color:#1d1d1f;font-weight:600'>" + order.customer_name + "</td></tr>"}
        {"<tr><td style='padding:6px 0;font-size:13px;color:#aeaeb2'>Bedrijf</td><td style='padding:6px 0;font-size:14px;color:#1d1d1f'>" + order.customer_company + "</td></tr>" if order.customer_company else ""}
        {"<tr><td style='padding:6px 0;font-size:13px;color:#aeaeb2'>E-mail</td><td style='padding:6px 0;font-size:14px;color:#007aff'><a href='mailto:" + order.customer_email + "' style='color:#007aff;text-decoration:none'>" + order.customer_email + "</a></td></tr>"}
        {"<tr><td style='padding:6px 0;font-size:13px;color:#aeaeb2'>Telefoon</td><td style='padding:6px 0;font-size:14px;color:#1d1d1f'>" + order.customer_phone + "</td></tr>" if order.customer_phone else ""}
        {"<tr><td style='padding:6px 0;font-size:13px;color:#aeaeb2'>Adres</td><td style='padding:6px 0;font-size:14px;color:#1d1d1f'>" + order.address_line1 + ", " + order.postal_code + " " + order.city + "</td></tr>" if order.address_line1 else ""}
        {"<tr><td style='padding:6px 0;font-size:13px;color:#aeaeb2'>Opmerking</td><td style='padding:6px 0;font-size:14px;color:#6e6e73;font-style:italic'>" + order.notes + "</td></tr>" if order.notes else ""}
      </table>

      <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin-bottom:24px">
        <tr>
          <th style="padding:0 0 10px;font-size:12px;color:#aeaeb2;text-align:left;border-bottom:2px solid #f2f2f7">Product</th>
          <th style="padding:0 0 10px;font-size:12px;color:#aeaeb2;text-align:center;border-bottom:2px solid #f2f2f7">Aantal</th>
          <th style="padding:0 0 10px;font-size:12px;color:#aeaeb2;text-align:right;border-bottom:2px solid #f2f2f7">Bedrag</th>
        </tr>
        {"".join(f'<tr><td style="padding:10px 0;border-bottom:1px solid #f2f2f7;font-size:14px">{i.product_name}</td><td style="padding:10px 0;border-bottom:1px solid #f2f2f7;font-size:14px;text-align:center">{i.quantity}×</td><td style="padding:10px 0;border-bottom:1px solid #f2f2f7;font-size:14px;text-align:right;font-weight:600">€ {(i.price_excl * i.quantity):,.2f}</td></tr>' for i in items)}
        <tr>
          <td colspan="2" style="padding:14px 0 0;font-size:14px;font-weight:600;color:#6e6e73">Totaal excl. BTW</td>
          <td style="padding:14px 0 0;font-size:16px;font-weight:700;color:#1d1d1f;text-align:right">€ {total_excl:,.2f}</td>
        </tr>
      </table>

      <a href="https://portaal.mixmate.nl/webshop" style="display:inline-block;background:#1d1d1f;color:#fff;text-decoration:none;font-size:14px;font-weight:600;padding:12px 24px;border-radius:10px">
        Bekijken in portaal →
      </a>
    """

    admin_email = os.getenv("ADMIN_EMAIL", "info@mixmate.nl")
    await _resend(to=order.customer_email, subject="Uw bestelling is ontvangen — MIXMATE", html=_email_base(klant_content))
    await _resend(to=admin_email, subject=f"Nieuwe bestelling: {order.customer_name}", html=_email_base(admin_content))

# ── Statische frontend serveren ───────────────────────────────────────────────

# ── App downloads (admin only) ────────────────────────────────────────────────

DOWNLOADS_DIR = Path(__file__).parent / "downloads"
DOWNLOADS_DIR.mkdir(exist_ok=True)

APP_METADATA = {
    "mixmate-portaal.apk": {
        "name": "MIXMATE Portaal",
        "description": "Toegang tot het cloud portaal als native app",
        "version": "1.0.0",
    },
    "mixmate-machine.apk": {
        "name": "MIXMATE Machine",
        "description": "Verbinding met de MIXMATE machine op lokaal netwerk",
        "version": "1.0.0",
    },
}

@app.get("/api/admin/apps")
def list_apps(_: int = Depends(verify_admin_user)):
    result = []
    for filename, meta in APP_METADATA.items():
        path = DOWNLOADS_DIR / filename
        result.append({
            "filename": filename,
            "available": path.exists(),
            "size": path.stat().st_size if path.exists() else None,
            **meta,
        })
    return result

@app.get("/api/admin/apps/{filename}")
def download_app(filename: str, token: str = None, credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer(auto_error=False)), db: Session = Depends(get_session)):
    # Accepteer token via Bearer header OF via ?token= query param (voor directe links op Android)
    raw = token or (credentials.credentials if credentials else None)
    if not raw:
        raise HTTPException(401, "Niet ingelogd")
    try:
        payload = jwt.decode(raw, JWT_SECRET, algorithms=["HS256"])
        customer_id = payload.get("sub")
        customer = db.get(Customer, int(customer_id))
        if not customer or not customer.is_admin:
            raise HTTPException(403, "Geen toegang")
    except Exception:
        raise HTTPException(401, "Ongeldige token")

    if filename not in APP_METADATA:
        raise HTTPException(404, "App niet gevonden")
    path = DOWNLOADS_DIR / filename
    if not path.exists():
        raise HTTPException(404, "APK nog niet beschikbaar")
    return FileResponse(
        path=str(path),
        media_type="application/vnd.android.package-archive",
        filename=filename,
    )

@app.get("/api/machineapp/machines")
def machineapp_machines(db: Session = Depends(get_session)):
    result = []
    for mid, conn in connected_machines.items():
        if not conn.local_ip:
            continue
        machine = db.exec(select(Machine).where(Machine.machine_id == mid)).first()
        scheme = "https" if conn.ssl else "http"
        result.append({
            "machine_id": mid,
            "name": (machine.model or "MIXMATE Machine") if machine else "MIXMATE Machine",
            "url": f"{scheme}://{conn.local_ip}:{conn.local_port}",
            "local_ip": conn.local_ip,
            "local_port": conn.local_port,
            "ssl": conn.ssl,
        })
    return result


@app.get("/api/machineapp/discover")
def machineapp_discover(db: Session = Depends(get_session)):
    """Geeft online machines terug voor de pairing UI."""
    result = []
    for mid, conn in connected_machines.items():
        machine = db.exec(select(Machine).where(Machine.machine_id == mid)).first()
        result.append({
            "machine_id": mid,
            "name": (machine.model or "MIXMATE Machine") if machine else "MIXMATE Machine",
            "pairing_mode": conn.pairing_mode,
        })
    return result


@app.post("/api/machineapp/{machine_id}/rpc")
async def machineapp_rpc(machine_id: str, body: dict):
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(503, "Machine niet online")
    result = await conn.request(body, timeout=25.0)
    return result


@app.api_route("/api/machineapp/{machine_id}/proxy/{path:path}", methods=["GET", "POST", "DELETE", "PATCH", "PUT"])
async def machineapp_proxy(machine_id: str, path: str, request: Request):
    """Stuurt HTTP-aanroepen door naar de Pi via de WS-tunnel."""
    conn = connected_machines.get(machine_id)
    if not conn:
        raise HTTPException(503, "Machine niet online")
    body = None
    if request.method in ("POST", "PATCH", "PUT"):
        try:
            body = await request.json()
        except Exception:
            body = None
    result = await conn.request({
        "type": "http_proxy",
        "method": request.method,
        "path": f"/api/{path}",
        "body": body,
        "params": dict(request.query_params),
    }, timeout=20.0)
    status = result.get("status", 200)
    data   = result.get("data")
    if status >= 400:
        raise HTTPException(status, detail=data)
    return data


@app.websocket("/ws/machineapp/{machine_id}/pour")
async def machineapp_pour_ws(machine_id: str, websocket: WebSocket):
    """Brug: browser ↔ cloud ↔ Pi pour-WebSocket."""
    await websocket.accept()
    conn = connected_machines.get(machine_id)
    if not conn:
        await websocket.send_json({"type": "error", "message": "Machine niet online"})
        return

    try:
        start_msg = await asyncio.wait_for(websocket.receive_json(), timeout=10)
    except Exception:
        return

    recipe_id = start_msg.get("recipe_id")
    scale     = start_msg.get("scale", 1.0)

    conn.pour_queue = asyncio.Queue()
    try:
        await conn.request({"type": "start_pour", "recipe_id": recipe_id, "scale": scale}, timeout=5.0)
    except Exception:
        await websocket.send_json({"type": "error", "message": "Kon gieten niet starten"})
        conn.pour_queue = None
        return

    try:
        while True:
            msg = await asyncio.wait_for(conn.pour_queue.get(), timeout=90)
            msg_type = msg.get("type", "")
            # Verwijder "pour_" prefix voor de frontend
            clean_type = msg_type.replace("pour_", "", 1) if msg_type.startswith("pour_") else msg_type
            await websocket.send_json({**msg, "type": clean_type})
            if clean_type in ("done", "error", "cancelled"):
                break
    except asyncio.TimeoutError:
        await websocket.send_json({"type": "error", "message": "Timeout"})
    except WebSocketDisconnect:
        try:
            await conn.request({"type": "cancel_pour"}, timeout=3.0)
        except Exception:
            pass
    finally:
        conn.pour_queue = None


# ── Pilot: actieve aanbieding (publiek) ────────────────────────────────────────

@app.get("/api/pilot/active")
async def pilot_active_offer(db: Session = Depends(get_session)):
    """Publiek endpoint — website haalt actieve pilot-aanbieding op."""
    offer = db.exec(select(PilotOffer).where(PilotOffer.is_active == True)).first()
    if not offer:
        raise HTTPException(404, "Geen actieve pilot-aanbieding")
    return {
        "id": offer.id, "title": offer.title, "price": offer.price,
        "conditions": json.loads(offer.conditions) if offer.conditions else [],
        "extra_info": offer.extra_info,
    }

# ── Pilot: aanbiedingen beheer (admin) ────────────────────────────────────────

@app.get("/api/pilot/offers")
async def pilot_offers_list(admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    offers = db.exec(select(PilotOffer).order_by(PilotOffer.created_at.desc())).all()
    return [
        {
            "id": o.id, "title": o.title, "price": o.price,
            "conditions": json.loads(o.conditions) if o.conditions else [],
            "extra_info": o.extra_info, "is_active": o.is_active,
            "created_at": o.created_at.isoformat() if o.created_at else "",
        }
        for o in offers
    ]

@app.post("/api/pilot/offers")
async def pilot_offer_create(body: dict, admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    offer = PilotOffer(
        title=body.get("title", "Pilot aanbieding"),
        price=float(body.get("price", 949.0)),
        conditions=json.dumps(body.get("conditions", []), ensure_ascii=False),
        extra_info=body.get("extra_info", ""),
        is_active=False,
    )
    db.add(offer)
    db.commit()
    db.refresh(offer)
    return {"ok": True, "id": offer.id}

@app.put("/api/pilot/offers/{offer_id}")
async def pilot_offer_update(offer_id: int, body: dict, admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    offer = db.get(PilotOffer, offer_id)
    if not offer:
        raise HTTPException(404)
    if "title" in body:       offer.title = body["title"]
    if "price" in body:       offer.price = float(body["price"])
    if "conditions" in body:  offer.conditions = json.dumps(body["conditions"], ensure_ascii=False)
    if "extra_info" in body:  offer.extra_info = body["extra_info"]
    db.commit()
    return {"ok": True}

@app.put("/api/pilot/offers/{offer_id}/activate")
async def pilot_offer_activate(offer_id: int, admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    offers = db.exec(select(PilotOffer)).all()
    for o in offers:
        o.is_active = (o.id == offer_id)
    db.commit()
    return {"ok": True}

@app.delete("/api/pilot/offers/{offer_id}")
async def pilot_offer_delete(offer_id: int, admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    offer = db.get(PilotOffer, offer_id)
    if not offer:
        raise HTTPException(404)
    db.delete(offer)
    db.commit()
    return {"ok": True}

# ── Pilot: aanvragen ──────────────────────────────────────────────────────────

@app.post("/api/pilot/apply")
async def pilot_apply(body: dict, db: Session = Depends(get_session)):
    name  = (body.get("name")  or "").strip()
    email = (body.get("email") or "").strip().lower()
    if not name or not email:
        raise HTTPException(400, "Naam en e-mailadres zijn verplicht")

    # Koppel aan actieve pilot-aanbieding
    active = db.exec(select(PilotOffer).where(PilotOffer.is_active == True)).first()

    app_obj = PilotApplication(
        pilot_offer_id=active.id if active else None,
        name=name,
        company=body.get("company", ""),
        email=email,
        phone=body.get("phone", ""),
        location=body.get("location", ""),
        message=body.get("message", ""),
    )
    db.add(app_obj)
    db.commit()
    db.refresh(app_obj)

    # Notificatie-e-mail
    rows = (
        _email_info_row("Naam", name)
        + _email_info_row("E-mail", email)
        + (_email_info_row("Bedrijf", body["company"]) if body.get("company") else "")
        + (_email_info_row("Telefoon", body["phone"])  if body.get("phone")   else "")
        + (_email_info_row("Locatie",  body["location"]) if body.get("location") else "")
        + (_email_info_row("Pilot aanbieding", active.title if active else "—"))
    )
    email_body = (
        f"<h2 style='margin:0 0 6px;font-size:22px;font-weight:700;color:#1d1d1f;"
        f"letter-spacing:-0.5px;'>Nieuwe pilot-aanvraag #{app_obj.id}</h2>"
        f"<p style='margin:0 0 24px;font-size:14px;color:#6e6e73;'>Via mixmate.nl</p>"
        f"<table width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;"
        f"margin-bottom:20px;'>{rows}</table>"
        + (
            f"<div style='background:#f5f5f7;border-radius:14px;padding:18px;margin-bottom:20px;'>"
            f"<p style='margin:0 0 8px;font-size:11px;font-weight:700;color:#6e6e73;"
            f"text-transform:uppercase;letter-spacing:1px;'>Bericht</p>"
            f"<p style='margin:0;font-size:14px;color:#1d1d1f;line-height:1.6;"
            f"white-space:pre-wrap;'>{body['message']}</p></div>"
            if body.get("message") else ""
        )
        + _email_button("https://portaal.mixmate.nl/admin?t=pilot", "Bekijk aanvraag →")
    )
    try:
        await _resend("info@mixmate.nl", f"Nieuwe pilot-aanvraag #{app_obj.id}",
                      _email_html(email_body), reply_to=email)
    except Exception as exc:
        print(f"[PILOT MAIL ERR] {exc}", flush=True)

    return {"ok": True, "id": app_obj.id}

@app.get("/api/pilot/applications")
async def pilot_list(admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    apps = db.exec(select(PilotApplication).order_by(PilotApplication.applied_at.desc())).all()
    return [
        {
            "id": a.id, "name": a.name, "company": a.company, "email": a.email,
            "phone": a.phone, "location": a.location, "message": a.message,
            "status": a.status, "notes": a.notes,
            "pilot_offer_id": a.pilot_offer_id,
            "applied_at": a.applied_at.isoformat() if a.applied_at else "",
        }
        for a in apps
    ]

@app.put("/api/pilot/applications/{app_id}")
async def pilot_update(app_id: int, body: dict, admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    a = db.get(PilotApplication, app_id)
    if not a:
        raise HTTPException(404)
    if "status" in body: a.status = body["status"]
    if "notes"  in body: a.notes  = body["notes"]
    db.commit()
    return {"ok": True}

@app.delete("/api/pilot/applications/{app_id}")
async def pilot_delete(app_id: int, admin_id: int = Depends(verify_admin), db: Session = Depends(get_session)):
    a = db.get(PilotApplication, app_id)
    if not a:
        raise HTTPException(404)
    db.delete(a)
    db.commit()
    return {"ok": True}

# ── Static file serving ────────────────────────────────────────────────────────

@app.get("/api/health")
async def health():
    return {"ok": True}

# Serve uploaded tickets via /uploads/tickets/{filename} (alleen intern — downloaden via API)
app.mount("/uploads", StaticFiles(directory=str(Path(__file__).parent.parent / "uploads")), name="uploads")

FRONTEND_DIST = Path(__file__).parent.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):  # noqa: F811
        if full_path.startswith("api/") or full_path.startswith("ws/"):
            from fastapi import HTTPException
            raise HTTPException(status_code=404)
        file = FRONTEND_DIST / full_path
        if file.exists() and file.is_file():
            return FileResponse(str(file))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
