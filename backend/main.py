from fastapi import FastAPI, HTTPException, Depends, status, UploadFile, File, Form, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel
from sqlalchemy import create_engine, Column, Integer, String, Text, ForeignKey, Float, Boolean, UniqueConstraint, case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, sessionmaker, Session, relationship
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from dotenv import load_dotenv
from typing import List, Optional
from datetime import date, datetime, time as day_time, timedelta, timezone
import csv, io
import os, re, json, hashlib, hmac, logging, unicodedata, secrets, shutil, threading, time, uuid, tempfile, asyncio, requests as http_requests
from contextlib import asynccontextmanager
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from jose import JWTError, jwt
import bcrypt
import doc_extract
import azure_translator
import local_translator
import hinglish
import script_lang
import result_cache
import language_status
import training_export
import access_policy
import llm_provider
import sentiment
import payments

# --- Load Environment Variables ---
load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

def database_url(env=os.environ) -> str:
    """POSTGRES_URL, else DATABASE_URL (the name Railway, Heroku and Render give their Postgres), else a local default.

    A PostgreSQL URL without a driver gets the one in requirements.txt, psycopg2: SQLAlchemy 2.0 picked psycopg2 for "postgresql://",
    but 2.1 picks psycopg (version 3), which is not installed, so the server would not start. The old "postgres://" scheme, which
    SQLAlchemy 2 refuses, is handled the same way. A URL that names its driver (e.g. "postgresql+psycopg://") is kept as it is."""
    url = (env.get("POSTGRES_URL") or env.get("DATABASE_URL") or "").strip() or "postgresql://postgres:postgres@localhost:5432/annotationtool"
    for scheme in ("postgresql://", "postgres://"):
        if url.startswith(scheme):
            return "postgresql+psycopg2://" + url[len(scheme):]
    return url

POSTGRES_URL       = database_url()
MONGO_URL          = os.getenv("MONGO_URL",    "mongodb://localhost:27017")
MONGO_DB           = os.getenv("MONGO_DB",     "annotationtool")
JWT_ALGORITHM      = os.getenv("JWT_ALGORITHM","HS256")
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))

# Never fall back to a known, hardcoded secret: anyone could forge tokens with it.
# If no real secret is configured, use a random one for this process (logins reset on restart).
# Every secret ever written into this public repository is unsafe, however long (the last one is the development default in docker-compose.yml).
_UNSAFE_SECRETS = {"", "CHANGE_ME_TO_A_LONG_RANDOM_STRING", "supersecretjwtkey2024annotationtool",
                   "annotationtool_jwt_secret_dev_key_32chars_min!"}
JWT_SECRET = os.getenv("JWT_SECRET", "")
if JWT_SECRET in _UNSAFE_SECRETS or len(JWT_SECRET) < 32:
    JWT_SECRET = secrets.token_hex(32)
    logger.warning("JWT_SECRET missing/weak in .env - using a random per-process secret; "
                   "users will be logged out on every restart. Set a 32+ char secret in backend/.env.")

# Optional: MyMemory raises the free daily limit from ~5,000 to ~50,000 characters when requests carry a contact email
MYMEMORY_EMAIL = os.getenv("MYMEMORY_EMAIL", "").strip()

# CORS: only the known frontend origins (comma-separated override via CORS_ORIGINS)
CORS_ORIGINS = [o.strip() for o in os.getenv(
    "CORS_ORIGINS",
    "http://localhost:8081,http://127.0.0.1:8081,http://localhost:19006,http://127.0.0.1:19006",
).split(",") if o.strip()]
# Optional: origins matching this regular expression are allowed too, for hosts that give every deployment its own address
# (Vercel preview deployments: https://<project>-<hash>-<team>.vercel.app). Prefer the exact production address in CORS_ORIGINS and leave
# this empty unless preview deployments must reach the backend. No pattern on vercel.app is airtight: anyone can create a Vercel project
# whose name makes its address match. The risk is limited because logins use a Bearer token, not cookies, so another site cannot act as a
# logged-in user; still keep the pattern tied to the team name, e.g.
#   CORS_ORIGIN_REGEX=^https://annotation-tool-[a-z0-9-]+-annotation-tool1\.vercel\.app$
# Never use a pattern such as .* : any website could then call the API from its users' browsers.
CORS_ORIGIN_REGEX = os.getenv("CORS_ORIGIN_REGEX", "").strip() or None

# -------------------------------------------------------
# Auth helpers
# -------------------------------------------------------
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/login")

def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8")[:72], hashed.encode("utf-8"))
    except ValueError:
        return False

def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8")[:72], bcrypt.gensalt()).decode("utf-8")

def _account_fingerprint(hashed_password: str) -> str:
    """Ties a login token to one account and its current password: the stored hash is salted, so it is different for a new account that
    reuses a deleted username (even with the same password) and it changes when the password changes. Keyed, so a token reveals nothing about it."""
    return hmac.new(JWT_SECRET.encode("utf-8"), b"account:" + hashed_password.encode("utf-8"), hashlib.sha256).hexdigest()[:32]

def create_access_token(data: dict) -> str:
    payload = data.copy()
    payload["exp"] = datetime.now(timezone.utc) + timedelta(minutes=JWT_EXPIRE_MINUTES)
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

# -------------------------------------------------------
# PostgreSQL Setup
# -------------------------------------------------------
# SQLite: several threads write (requests and document jobs, which save their progress); wait up to 30 s for a lock instead of the default 5 s
connect_args = {"check_same_thread": False, "timeout": 30} if POSTGRES_URL.startswith("sqlite") else {}
engine       = create_engine(
    POSTGRES_URL,
    connect_args=connect_args,
    **({} if POSTGRES_URL.startswith("sqlite") else {"pool_size": 20, "max_overflow": 40, "pool_pre_ping": True}),
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base         = declarative_base()

class UserDB(Base):
    __tablename__ = "users"
    id                  = Column(Integer, primary_key=True, index=True)
    username            = Column(String, unique=True, index=True, nullable=False)
    email               = Column(String, unique=True, index=True, nullable=False)
    hashed_password     = Column(String, nullable=False)
    role                = Column(String(20), default="user", nullable=False)   # "admin" | "user"
    is_active           = Column(Boolean, default=True, nullable=False)
    is_rented           = Column(Boolean, default=False, nullable=False)
    rent_status         = Column(String(20), default="none", nullable=False)   # none | active | expired | suspended | revoked (see _rental_state)
    rent_expires_at     = Column(String(50), nullable=True)
    rent_amount         = Column(Float, default=0.0, nullable=False)
    rent_paid           = Column(Boolean, default=False, nullable=False)
    rent_plan_name      = Column(String(60), nullable=True)
    rent_max_analyses   = Column(Integer, nullable=True)
    rent_max_chars      = Column(Integer, nullable=True)
    rent_used_analyses  = Column(Integer, default=0, nullable=False)
    rent_used_chars     = Column(Integer, default=0, nullable=False)
    rent_used_saves     = Column(Integer, default=0)                           # results saved by hand; never more than the analyses used
    # The earliest unpaid installment, copied here by _refresh_dues so every request can judge access without another query
    rent_due_at         = Column(String(50), nullable=True)     # when it is due (UTC, seconds)
    rent_block_at       = Column(String(50), nullable=True)     # when the ID pauses if it is still unpaid (installment 1: at once)
    rent_due_seq        = Column(Integer, nullable=True)        # "installment 2 ...
    rent_due_count      = Column(Integer, nullable=True)        # ... of 3"
    rent_due_paise      = Column(Integer, nullable=True)
    access_policy       = Column(String(30), default=access_policy.NO_ACCESS)  # see access_policy.py; empty or unknown = no access
    access_extras       = Column(Text, default="[]")                           # JSON list of extra permissions
    session_version     = Column(Integer, default=0)            # part of every login; "log out everywhere" increases it
    last_login_at       = Column(String(50), nullable=True)     # kept here because old activity rows are deleted
    disabled_reason     = Column(String(300), nullable=True)    # the admin's own note; the user never sees it
    portal_admin        = Column(Boolean, default=False)        # co-admin: the owner gave this account the admin portal (see _is_coadmin)
    signup_type         = Column(String(10), default="normal")  # what the person chose when registering: normal | rented
    day_date            = Column(String(10), nullable=True)     # the India-time day that day_analyses / day_chars count (normal accounts)
    day_analyses        = Column(Integer, default=0)
    day_chars           = Column(Integer, default=0)
    created_at          = Column(String(50), nullable=True)
    annotations         = relationship("AnnotationDB", back_populates="owner", cascade="all, delete-orphan")


class RentalRequestDB(Base):
    __tablename__ = "rental_requests"
    id                     = Column(Integer, primary_key=True, index=True)
    user_id                = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    requested_days         = Column(Integer, nullable=False, default=30)
    plan_name              = Column(String(60), nullable=False, default="Standard 30D")
    offered_amount         = Column(Float, nullable=False, default=0.0)
    requested_max_analyses = Column(Integer, nullable=True)
    requested_max_chars    = Column(Integer, nullable=True)
    note                   = Column(Text, nullable=True)
    status                 = Column(String(20), nullable=False, default="pending")  # pending | approved | rejected
    admin_note             = Column(Text, nullable=True)
    reviewed_by            = Column(String(100), nullable=True)
    created_at             = Column(String(50), nullable=False)
    reviewed_at            = Column(String(50), nullable=True)


class RentalLogDB(Base):
    __tablename__ = "rental_logs"
    id            = Column(Integer, primary_key=True, index=True)
    user_id       = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    username      = Column(String(100), nullable=False)
    action        = Column(String(40), nullable=False)
    actor         = Column(String(100), nullable=False)
    duration_days = Column(Integer, nullable=True)
    amount        = Column(Float, nullable=True)
    paid          = Column(Boolean, nullable=True)
    expires_at    = Column(String(50), nullable=True)
    details       = Column(Text, nullable=True)
    created_at    = Column(String(50), nullable=False)

class RentInstallmentDB(Base):
    """One payment of a rented ID: the whole rent, or one part of it when the admin splits the rent into installments."""
    __tablename__ = "rent_installments"
    id           = Column(Integer, primary_key=True, index=True)
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    plan_no      = Column(Integer, nullable=False, default=1)     # 1, 2, ... for each rental (or renewal) of this user
    plan_name    = Column(String(60), nullable=True)
    seq          = Column(Integer, nullable=False)                # installment seq of count
    count        = Column(Integer, nullable=False)
    amount_paise = Column(Integer, nullable=False)
    due_at       = Column(String(50), nullable=False)             # UTC, seconds (compared as text with _now_s())
    status       = Column(String(12), nullable=False, default="due")   # due | paid | cancelled (a later rental replaced it)
    paid_at      = Column(String(50), nullable=True)
    paid_via     = Column(String(12), nullable=True)              # razorpay | admin (cash, free, paid outside the app)
    order_id     = Column(String(64), nullable=True, index=True)  # the Razorpay order; one order takes only one successful payment
    payment_id   = Column(String(64), nullable=True)
    marked_by    = Column(String(100), nullable=True)
    note         = Column(String(300), nullable=True)
    created_at   = Column(String(50), nullable=False)


class ActivityLogDB(Base):
    """Who did what and when. It never holds the user's text, results or file names: only the action, languages and sizes."""
    __tablename__ = "activity_logs"
    id          = Column(Integer, primary_key=True, index=True)
    user_id     = Column(Integer, nullable=True, index=True)    # the account it is about; emptied when that account is deleted
    username    = Column(String(100), nullable=False)           # ... and its name at that time
    actor       = Column(String(100), nullable=False)           # who did it: the user, or the admin
    action      = Column(String(40), nullable=False, index=True)
    ok          = Column(Boolean, nullable=False, default=True)
    source_lang = Column(String(16), nullable=True)
    target_lang = Column(String(16), nullable=True)
    chars       = Column(Integer, nullable=True)
    ref_id      = Column(String(40), nullable=True)             # annotation or job id
    details     = Column(String(300), nullable=True)            # admin actions only, e.g. the old and the new policy
    created_at  = Column(String(40), nullable=False, index=True)    # UTC, always the same format, so it sorts as text

class UserGroupDB(Base):
    """A named list of users, used only to choose recipients. A group gives NO permission: access_policy.py does not know about groups."""
    __tablename__ = "user_groups"
    id          = Column(Integer, primary_key=True, index=True)
    name        = Column(String(60), nullable=False)
    name_key    = Column(String(120), unique=True, nullable=False)      # the name in lower case, so "Team A" and "team a" cannot both exist
    description = Column(String(300), nullable=True)
    created_at  = Column(String(50), nullable=False)

class GroupMemberDB(Base):
    __tablename__ = "group_members"
    group_id = Column(Integer, ForeignKey("user_groups.id"), primary_key=True)
    user_id  = Column(Integer, ForeignKey("users.id"), primary_key=True, index=True)
    added_at = Column(String(50), nullable=False)

class SharedFileDB(Base):
    """A file the admin keeps to share. The original and its text are in FILE_DIR under disk_name; the file name is stored only here."""
    __tablename__ = "shared_files"
    id            = Column(Integer, primary_key=True, index=True)
    disk_name     = Column(String(32), unique=True, nullable=False)        # random; never comes from the upload
    title         = Column(String(120), nullable=False)
    description   = Column(String(500), nullable=True)
    original_name = Column(String(200), nullable=False)
    size_bytes    = Column(Integer, nullable=False)
    text_bytes    = Column(Integer, nullable=False, default=0)
    chars         = Column(Integer, nullable=False, default=0)
    has_text      = Column(Boolean, nullable=False, default=False)        # False: no text could be read (e.g. a scanned PDF): download only
    uploaded_by   = Column(String(100), nullable=False)
    created_at    = Column(String(50), nullable=False)

class FileShareDB(Base):
    """One "send" of a file: what the recipients may do with it, and until when."""
    __tablename__ = "file_shares"
    id              = Column(Integer, primary_key=True, index=True)
    file_id         = Column(Integer, ForeignKey("shared_files.id"), nullable=False, index=True)
    can_analyze     = Column(Boolean, nullable=False, default=False)      # viewing is always included
    can_download    = Column(Boolean, nullable=False, default=False)
    expires_at      = Column(String(50), nullable=True)                   # UTC, fixed format; empty = no end
    recipient_count = Column(Integer, nullable=False, default=0)
    created_by      = Column(String(100), nullable=False)
    created_at      = Column(String(50), nullable=False)
    revoked_at      = Column(String(50), nullable=True)

class FileShareRecipientDB(Base):
    """Who got a share and why. Someone chosen directly and through two groups has three rows, so removing them from one group ends only that."""
    __tablename__ = "file_share_recipients"
    __table_args__ = (UniqueConstraint("share_id", "user_id", "source_key"),)
    id         = Column(Integer, primary_key=True, index=True)
    share_id   = Column(Integer, ForeignKey("file_shares.id"), nullable=False, index=True)
    user_id    = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    source_key = Column(String(30), nullable=False)                       # "user" | "all" | "group:<id>"
    group_id   = Column(Integer, nullable=True, index=True)
    added_at   = Column(String(50), nullable=False)

class TaskDB(Base):
    """Work the admin gives users: find the entities in a text and/or translate it. The text is a copy (pasted, or read from a library file
    when the task was made), so later changes to the library do not change a task."""
    __tablename__ = "tasks"
    id             = Column(Integer, primary_key=True, index=True)
    title          = Column(String(120), nullable=False)
    instructions   = Column(Text, nullable=True)
    kind           = Column(String(16), nullable=False)                 # ner | translate | both
    source_lang    = Column(String(16), nullable=False, default="auto")
    target_lang    = Column(String(16), nullable=True)
    text           = Column(Text, nullable=False)
    chars          = Column(Integer, nullable=False, default=0)
    shared_file_id = Column(Integer, nullable=True)                     # the library file the text came from, if any
    due_on         = Column(String(10), nullable=True)                  # the last day as the admin chose it (Indian time)
    due_at         = Column(String(50), nullable=True)                  # UTC end of that day; work submitted later is marked late
    created_by     = Column(String(100), nullable=False)
    created_at     = Column(String(50), nullable=False)
    cancelled_at   = Column(String(50), nullable=True)

class TaskAssignmentDB(Base):
    """One user's copy of a task and their work on it. Leaving a group does not remove it (the work may have started); the admin can."""
    __tablename__ = "task_assignments"
    __table_args__ = (UniqueConstraint("task_id", "user_id"),)
    id                = Column(Integer, primary_key=True, index=True)
    task_id           = Column(Integer, ForeignKey("tasks.id"), nullable=False, index=True)
    user_id           = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    via               = Column(String(200), nullable=True)              # how it was given: chosen, a group, all users
    status            = Column(String(16), nullable=False, default="assigned")   # assigned | in_progress | submitted | returned | approved
    job_id            = Column(String(32), nullable=True)               # the last analysis
    annotation_id     = Column(Integer, nullable=True)                  # the copy that analysis saved in the user's History
    draft_translation = Column(Text, nullable=True)
    draft_entities    = Column(Text, nullable=True)                     # JSON list; empty = not analysed yet
    draft_version     = Column(Integer, nullable=False, default=0)      # increased by every change, so two windows cannot overwrite each other
    late              = Column(Boolean, nullable=False, default=False)
    review_comment    = Column(String(1000), nullable=True)
    assigned_at       = Column(String(50), nullable=False)
    started_at        = Column(String(50), nullable=True)
    saved_at          = Column(String(50), nullable=True)
    submitted_at      = Column(String(50), nullable=True)
    reviewed_at       = Column(String(50), nullable=True)

class SharedAnnotationDB(Base):
    """A copy of saved work (or approved task work) that the admin shares as an example, read-only. Taken when it is made, so later
    changes to the original do not change it. Deleting the author's account deletes it."""
    __tablename__ = "shared_annotations"
    id                   = Column(Integer, primary_key=True, index=True)
    owner_id             = Column(Integer, nullable=True, index=True)       # whose work it is
    source               = Column(String(160), nullable=False)              # for the owner and the admin: "saved work #12" or "task: Names"
    source_annotation_id = Column(Integer, nullable=True)
    title                = Column(String(120), nullable=False)
    note                 = Column(String(500), nullable=True)
    show_author          = Column(Boolean, nullable=False, default=False)  # recipients see the author's name only if the admin chose it
    original_text        = Column(Text, nullable=False)
    translated_text      = Column(Text, nullable=True)
    entities             = Column(Text, nullable=False, default="[]")      # JSON list
    entity_count         = Column(Integer, nullable=False, default=0)
    source_lang          = Column(String(16), nullable=True)
    target_lang          = Column(String(16), nullable=True)
    chars                = Column(Integer, nullable=False, default=0)
    created_by           = Column(String(100), nullable=False)
    created_at           = Column(String(50), nullable=False)

class AnnotationShareDB(Base):
    """One "send" of a shared annotation: whether recipients may copy it into their History, and until when."""
    __tablename__ = "annotation_shares"
    id              = Column(Integer, primary_key=True, index=True)
    item_id         = Column(Integer, ForeignKey("shared_annotations.id"), nullable=False, index=True)
    can_copy        = Column(Boolean, nullable=False, default=False)
    expires_at      = Column(String(50), nullable=True)
    recipient_count = Column(Integer, nullable=False, default=0)
    created_by      = Column(String(100), nullable=False)
    created_at      = Column(String(50), nullable=False)
    revoked_at      = Column(String(50), nullable=True)

class AnnotationShareRecipientDB(Base):
    """Who got a share and why (as for files: one row per way, so leaving one group ends only that)."""
    __tablename__ = "annotation_share_recipients"
    __table_args__ = (UniqueConstraint("share_id", "user_id", "source_key"),)
    id         = Column(Integer, primary_key=True, index=True)
    share_id   = Column(Integer, ForeignKey("annotation_shares.id"), nullable=False, index=True)
    user_id    = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    source_key = Column(String(30), nullable=False)
    group_id   = Column(Integer, nullable=True, index=True)
    added_at   = Column(String(50), nullable=False)

class AnnotationCopyDB(Base):
    """A user copied a shared annotation into their History: once per item."""
    __tablename__ = "annotation_copies"
    item_id       = Column(Integer, primary_key=True)
    user_id       = Column(Integer, primary_key=True, index=True)
    annotation_id = Column(Integer, nullable=True)
    created_at    = Column(String(50), nullable=False)

class AnnotationDB(Base):
    __tablename__ = "annotations"
    id              = Column(Integer, primary_key=True, index=True)
    user_id         = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    original_text   = Column(Text)
    translated_text = Column(Text)
    source_lang     = Column(String(10), default="en")
    target_lang     = Column(String(10), default="fr")
    source_name     = Column(String(255), nullable=True)   # uploaded file name, if any
    review_status   = Column(String(20), default="pending")   # pending | approved | rejected
    review_notes    = Column(Text, nullable=True)
    reviewed_by     = Column(String(100), nullable=True)
    reviewed_at     = Column(String(50), nullable=True)
    owner           = relationship("UserDB", back_populates="annotations")

class JobDB(Base):
    """A document job, persisted so that it survives a server restart (M6). The in-memory JOBS dict stays the working copy."""
    __tablename__ = "jobs"
    id          = Column(String(32), primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    doc_id      = Column(String(32), nullable=False)
    filename    = Column(String(255))
    source_lang = Column(String(16))
    target_lang = Column(String(16))
    mode        = Column(String(16), default="both")      # ner | translate | both
    status      = Column(String(16), index=True)          # queued | running | done | error | cancelled
    stage       = Column(String(255))
    progress    = Column(Float, default=0.0)
    error       = Column(Text, nullable=True)
    warnings    = Column(Text, default="[]")              # JSON list
    result      = Column(Text, nullable=True)             # JSON object
    attempts    = Column(Integer, default=1)              # 2 = restarted once after a server restart
    charged_analyses = Column(Integer, default=0)         # rental usage taken when the job started (what did not succeed is given back)
    charged_chars    = Column(Integer, default=0)
    shared_file_id   = Column(Integer, nullable=True)         # set when the job analyses a file the admin shared
    task_assignment_id = Column(Integer, nullable=True)       # set when the job is a user's work on a task
    engine      = Column(String(16), nullable=True)       # translation engine the user chose (None = automatic)
    created     = Column(Float)
    updated     = Column(Float)

# Add columns that older databases don't have yet (safe migration)
from sqlalchemy import inspect, text
_COLUMN_MIGRATIONS = [
    ("user_id",       "INTEGER REFERENCES users(id)"),
    ("source_name",   "VARCHAR(255)"),
    ("review_status", "VARCHAR(20) DEFAULT 'pending'"),
    ("review_notes",  "TEXT"),
    ("reviewed_by",   "VARCHAR(100)"),
    ("reviewed_at",   "VARCHAR(50)"),
]
_JOB_COLUMN_MIGRATIONS = [
    ("mode", "VARCHAR(16) DEFAULT 'both'"),
    ("charged_analyses", "INTEGER DEFAULT 0"),
    ("charged_chars",    "INTEGER DEFAULT 0"),
    ("shared_file_id",   "INTEGER"),
    ("task_assignment_id", "INTEGER"),
    ("engine",             "VARCHAR(16)"),
]
_USER_COLUMN_MIGRATIONS = [
    ("role",               "VARCHAR(20) DEFAULT 'user'"),
    ("is_active",          "BOOLEAN DEFAULT TRUE"),
    ("is_rented",          "BOOLEAN DEFAULT FALSE"),
    ("rent_status",        "VARCHAR(20) DEFAULT 'none'"),
    ("rent_expires_at",    "VARCHAR(50)"),
    ("rent_amount",        "FLOAT DEFAULT 0"),
    ("rent_paid",          "BOOLEAN DEFAULT FALSE"),
    ("rent_plan_name",     "VARCHAR(60)"),
    ("rent_max_analyses",  "INTEGER"),
    ("rent_max_chars",     "INTEGER"),
    ("rent_used_analyses", "INTEGER DEFAULT 0"),
    ("rent_used_chars",    "INTEGER DEFAULT 0"),
    ("rent_used_saves",    "INTEGER DEFAULT 0"),
    ("rent_due_at",        "VARCHAR(50)"),
    ("rent_block_at",      "VARCHAR(50)"),
    ("rent_due_seq",       "INTEGER"),
    ("rent_due_count",     "INTEGER"),
    ("rent_due_paise",     "INTEGER"),
    ("access_extras",      "TEXT"),
    ("session_version",    "INTEGER DEFAULT 0"),
    ("last_login_at",      "VARCHAR(50)"),
    ("disabled_reason",    "VARCHAR(300)"),
    ("portal_admin",       "BOOLEAN DEFAULT FALSE"),
    ("day_date",           "VARCHAR(10)"),
    ("day_analyses",       "INTEGER DEFAULT 0"),
    ("day_chars",          "INTEGER DEFAULT 0"),
    ("created_at",         "VARCHAR(50)"),
]

def _migrate_table(table: str, cols: list):
    existing = [c["name"] for c in inspect(engine).get_columns(table)]
    for name, ddl in cols:
        if name not in existing:
            with engine.connect() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                conn.commit()
            logger.info(f"Added {name} column to {table} table.")

def _add_access_policy_column():
    """Databases from before access policies: existing accounts keep what they could do, until the admin reviews them.

    The column has no database default and is filled in the same transaction. An account that is missed for any reason has no policy, which means
    no access, never full access. This runs only when the column is missing, so it can never approve an account created later."""
    if "access_policy" in [c["name"] for c in inspect(engine).get_columns("users")]:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE users ADD COLUMN access_policy VARCHAR(30)"))
        kept = conn.execute(
            text("UPDATE users SET access_policy = :policy, access_extras = :extras"),
            {"policy": access_policy.EXISTING_ACCOUNT_POLICY, "extras": access_policy.dump_extras(access_policy.EXISTING_ACCOUNT_EXTRAS)},
        ).rowcount
    logger.warning(f"Access policies added: {kept} existing account(s) keep their access. Review them in the admin panel.")

def _open_registration() -> tuple:
    """(policy, extras) a normal account gets when it registers, from OPEN_REGISTRATION_POLICY (default annotator) and
    OPEN_REGISTRATION_EXTRAS (default upload and export). OPEN_REGISTRATION_POLICY=none brings back approval for every new account.
    A wrong setting is logged and means no access: never more than the owner chose."""
    policy = os.getenv("OPEN_REGISTRATION_POLICY", "annotator").strip().lower() or access_policy.NO_ACCESS
    raw = os.getenv("OPEN_REGISTRATION_EXTRAS", "documents.upload,export.use")
    extras = [x.strip() for x in raw.split(",") if x.strip()]
    if policy == access_policy.NO_ACCESS:
        return access_policy.NO_ACCESS, []
    try:
        return policy, access_policy.validate(policy, extras)
    except ValueError as e:
        logger.error(f"OPEN_REGISTRATION_POLICY / OPEN_REGISTRATION_EXTRAS are not valid ({e}); new accounts wait for approval.")
        return access_policy.NO_ACCESS, []


def _open_waiting_accounts(db: Session) -> int:
    """Accounts that registered while every account needed approval become normal accounts, as if they registered now.

    Only accounts that are still waiting, are not rented IDs, never sent a rental request and were never given access by the admin
    (no admin.access entry): an account the admin set to No access on purpose stays as it is. Not committed here."""
    policy, extras = _open_registration()
    if policy == access_policy.NO_ACCESS:
        return 0
    asked = {r[0] for r in db.query(RentalRequestDB.user_id).all()}
    chosen = {r[0] for r in db.query(ActivityLogDB.user_id).filter(ActivityLogDB.action == "admin.access").all()}
    opened = 0
    for u in db.query(UserDB).filter(or_(UserDB.access_policy.is_(None), UserDB.access_policy == access_policy.NO_ACCESS)).all():
        if _is_admin(u) or u.is_rented or u.is_active is False or u.id in asked or u.id in chosen:
            continue
        u.access_policy, u.access_extras = policy, access_policy.dump_extras(extras)
        opened += 1
    return opened


def _add_signup_type_column():
    """Runs once, when the column is added: older accounts are normal accounts, and the ones still waiting for approval are opened."""
    if "signup_type" in [c["name"] for c in inspect(engine).get_columns("users")]:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE users ADD COLUMN signup_type VARCHAR(10)"))
        conn.execute(text("UPDATE users SET signup_type = 'normal'"))
    db = SessionLocal()
    try:
        opened = _open_waiting_accounts(db)
        db.commit()
        if opened:
            logger.warning(f"Normal accounts without approval: {opened} waiting account(s) now have the normal-account access.")
    finally:
        db.close()


def _add_missing_columns():
    try:
        _migrate_table("annotations", _COLUMN_MIGRATIONS)
        _migrate_table("users", _USER_COLUMN_MIGRATIONS)
        _add_access_policy_column()
        _add_signup_type_column()
        _migrate_table("jobs", _JOB_COLUMN_MIGRATIONS)
    except Exception as e:
        logger.warning(f"Migration check: {e}")

def _admin_username() -> str:
    """The one admin's username from ADMIN_USERNAME, in lower case. Read on every call, so it is never out of step with the setting."""
    return os.getenv("ADMIN_USERNAME", "").strip().lower()


def _admin_email() -> str:
    name = _admin_username()
    return os.getenv("ADMIN_EMAIL", "").strip().lower() or (f"{name}@annotationtool.local" if name else "")


def _is_admin(user: UserDB) -> bool:
    """There is one admin: the account named by ADMIN_USERNAME that startup also gave the admin role.

    The name alone is not enough (someone may have registered it first) and neither is the role (an older version, or a manual database
    change, may have given it to others). Without ADMIN_USERNAME nobody is admin."""
    name = _admin_username()
    return bool(name) and user.role == "admin" and user.username.lower() == name


def _is_coadmin(user: UserDB) -> bool:
    """A co-admin: an account the owner (the one admin, _is_admin) gave the admin portal. It is never the owner, and a disabled account
    is not a co-admin while it is disabled. The role stays "user", so startup (seed_admin_from_env) never touches it."""
    return bool(getattr(user, "portal_admin", False)) and not _is_admin(user) and user.is_active is not False


def _can_use_admin_portal(user: UserDB) -> bool:
    return _is_admin(user) or _is_coadmin(user)


def _protected_account(user: UserDB) -> bool:
    """Accounts that only the owner may open or change: the owner and every co-admin (also a co-admin's own account, so nobody can
    approve their own work or give themselves more)."""
    return _is_admin(user) or bool(getattr(user, "portal_admin", False))


OWNER_ONLY_MESSAGE = "Only the owner can open or change the owner's account or a co-admin's account."


def _guard_target(actor: UserDB, target: Optional[UserDB]):
    """403 when a co-admin acts on the owner or on a co-admin. The owner may act on every account."""
    if target is not None and not _is_admin(actor) and _protected_account(target):
        raise HTTPException(status_code=403, detail=OWNER_ONLY_MESSAGE)


def _reserved_for_admin(username: str, email: str) -> bool:
    """The admin's name and email cannot be taken by anyone else, even while the admin account does not exist yet."""
    name = _admin_username()
    return bool(name) and (username.lower() == name or email.lower() == _admin_email())


ONE_ADMIN_MESSAGE = "There is only one admin account. It is set on the server (ADMIN_USERNAME) and cannot be given to another account here."


def seed_admin_from_env():
    """Make the account named by ADMIN_USERNAME the one and only admin (runs at startup).

    * No such account: it is created with ADMIN_PASSWORD (and ADMIN_EMAIL).
    * A normal account has the name: it is promoted only if ADMIN_PASSWORD is its password, because registration is open and anyone may have
      taken the name first.
    * It is already the admin: it is kept and re-enabled. Its password is not changed (it may have been changed in the admin panel).
    Only when the admin is in place does every other admin become a normal user (their account and data stay). If the admin is refused, for
    example because of a typo in the setting, no stored role changes, so correcting the setting is enough.
    """
    username = os.getenv("ADMIN_USERNAME", "").strip()
    password = os.getenv("ADMIN_PASSWORD", "")
    if not username:
        logger.warning("ADMIN_USERNAME is not set: nobody can use the admin panel, so nobody can approve new accounts.")
        return
    db = SessionLocal()
    try:
        matches = db.query(UserDB).filter(func.lower(UserDB.username) == username.lower()).order_by(UserDB.id).all()
        admin = next((u for u in matches if u.username == username), matches[0] if matches else None)   # the exact spelling wins
        if admin is None or admin.role != "admin":
            if len(password) < 8 or len(password.encode("utf-8")) > 72:
                logger.error("The admin account was not set up: ADMIN_PASSWORD must be 8-72 bytes.")
                return
            if admin is not None:
                if not verify_password(password, admin.hashed_password):
                    logger.error(
                        f"ADMIN_USERNAME '{username}' already belongs to an account whose password is not ADMIN_PASSWORD, so it was NOT made admin. "
                        "Choose another ADMIN_USERNAME, or set ADMIN_PASSWORD to that account's password if it is yours."
                    )
                    return
                admin.role = "admin"
                logger.info(f"Promoted existing user '{admin.username}' to admin.")
            else:
                if db.query(UserDB).filter(func.lower(UserDB.email) == _admin_email()).first():
                    logger.error("The admin account was not created: another account already uses ADMIN_EMAIL. Set a different ADMIN_EMAIL.")
                    return
                admin = UserDB(
                    username=username,
                    email=_admin_email(),
                    hashed_password=get_password_hash(password),
                    role="admin",
                    is_active=True,
                    is_rented=False,
                    rent_status="none",
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
                db.add(admin)
                logger.info(f"Created admin user '{username}' from the settings.")
        admin.is_active = True
        admin.disabled_reason = None
        db.flush()                                  # a new account gets its id here
        db.query(GroupMemberDB).filter(GroupMemberDB.user_id == admin.id).delete(synchronize_session=False)     # groups are for users only
        db.query(FileShareRecipientDB).filter(FileShareRecipientDB.user_id == admin.id).delete(synchronize_session=False)   # the admin sees every file
        db.query(AnnotationShareRecipientDB).filter(AnnotationShareRecipientDB.user_id == admin.id).delete(synchronize_session=False)
        db.query(TaskAssignmentDB).filter(TaskAssignmentDB.user_id == admin.id).delete(synchronize_session=False)   # the admin has no tasks
        for other in db.query(UserDB).filter(UserDB.role == "admin", UserDB.id != admin.id).all():
            other.role = "user"
            logger.warning(f"'{other.username}' is no longer an admin: the only admin is ADMIN_USERNAME ('{admin.username}').")
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Admin setup failed ({type(e).__name__}); no role was changed.")     # not the full text: a database error can contain the password hash
    finally:
        db.close()

Base.metadata.create_all(bind=engine)
_add_missing_columns()
seed_admin_from_env()

# -------------------------------------------------------
# MongoDB Setup
# -------------------------------------------------------
mongo_client   = MongoClient(MONGO_URL)
mongo_db       = mongo_client[MONGO_DB]
ner_collection = mongo_db["ner_tags"]

# -------------------------------------------------------
# FastAPI App
# -------------------------------------------------------
# -------------------------------------------------------
# Model preloading: load and warm the models once, at startup
# -------------------------------------------------------
# Without this the first user request pays the whole model-loading cost (about 15 s for the English NER model).
# PRELOAD_MODELS is a comma-separated list: ner_en, ner_hi, ner_multi, sentiment, mt:<src>-<tgt> (e.g. mt:en-hi). "none" turns it off.
# At most NER_MAX_MODELS (default 2) NER models stay loaded, so do not preload more NER models than that.
MODEL_STATUS: dict = {}

def model_cache_dir() -> Path:
    """Where Hugging Face keeps downloaded models: HF_HOME if set (put it on a big drive), else ~/.cache/huggingface."""
    return Path(os.getenv("HF_HOME") or Path.home() / ".cache" / "huggingface").expanduser()

def disk_status() -> dict:
    """Free space on the drive that holds the model cache. Several model downloads and evaluation runs have failed when it filled."""
    path = model_cache_dir()
    while not path.exists() and path.parent != path:
        path = path.parent
    try:
        free = round(shutil.disk_usage(path).free / 1e9, 1)
    except OSError:
        return {"model_cache": str(model_cache_dir()), "free_gb": None, "low": False}
    try:
        minimum = float(os.getenv("MIN_FREE_GB", "3"))
    except ValueError:
        minimum = 3.0
    return {"model_cache": str(model_cache_dir()), "free_gb": free, "low": free < minimum}

def _warm_up(name: str):
    if name == "ner_en":
        run_ner("Warm up call for Rahul Sharma in Delhi.", "en")
    elif name == "ner_multi":
        run_ner("Appel de mise en route pour Rahul Sharma à Paris.", "fr")
    elif name == "ner_hi":
        run_ner("राहुल शर्मा कल दिल्ली जा रहा है।", "hi")
    elif name == "sentiment":
        sentiment.analyze("Warm up call. It works well.", "en")
    elif name.startswith("mt:") and "-" in name[3:]:
        src, tgt = name[3:].split("-", 1)
        local_translator.translate(src, tgt, "Warm up call.")
    else:
        raise ValueError(f"unknown model name {name!r}")

def preload_models() -> dict:
    disk = disk_status()
    if disk["low"]:
        logger.warning(f"Only {disk['free_gb']} GB free where models are stored ({disk['model_cache']}). A model download "
                       f"(0.3-1.4 GB each) may fail; free space or set HF_HOME to a larger drive.")
    spec = os.getenv("PRELOAD_MODELS", "ner_en").strip().lower()
    names = [] if spec in ("", "none", "0", "off") else [n.strip() for n in spec.split(",") if n.strip()]
    ner_names = [n for n in names if n.startswith("ner_")]
    limit = _ner_max_models()
    if limit and len(ner_names) > limit:
        logger.warning(f"PRELOAD_MODELS lists {len(ner_names)} NER models but NER_MAX_MODELS is {limit}: the first "
                       f"{len(ner_names) - limit} will be unloaded again. Raise NER_MAX_MODELS or preload fewer.")
    for name in names:
        t0 = time.perf_counter()
        try:
            _warm_up(name)
            MODEL_STATUS[name] = {"status": "ready", "seconds": round(time.perf_counter() - t0, 1)}
            logger.info(f"Preloaded {name} in {MODEL_STATUS[name]['seconds']} s")
        except Exception as e:                       # a missing model must never stop the server from starting
            MODEL_STATUS[name] = {"status": "failed", "error": f"{type(e).__name__}: {str(e)[:200]}"}
            logger.warning(f"Could not preload {name}: {e}")
    return MODEL_STATUS

def configure_threads():
    """Fix PyTorch's CPU thread count explicitly instead of trusting a default that differs between machines.

    TORCH_THREADS=<n> wins. Otherwise the number of PHYSICAL cores is used: on a 4-core / 8-thread laptop, 8 threads made a
    single NER call about 20% faster but slowed translation by about 34%, so a document job (NER and translation at the
    same time) was about 28% slower overall. If the core count is unknown, PyTorch's own default is left alone."""
    wanted = os.getenv("TORCH_THREADS", "").strip()
    threads = int(wanted) if wanted.isdigit() and int(wanted) > 0 else None
    if threads is None:
        try:
            import psutil
            threads = psutil.cpu_count(logical=False)
        except ImportError:
            threads = None
    if not threads:
        return None
    try:
        import torch
        torch.set_num_threads(threads)
    except ImportError:
        return None
    logger.info(f"PyTorch CPU threads: {threads}")
    return threads

@asynccontextmanager
async def lifespan(_app):
    seed_admin_from_env()
    configure_threads()
    await asyncio.to_thread(preload_models)         # requests are accepted only after this returns
    await asyncio.to_thread(recover_jobs)           # restart document jobs interrupted by the last shutdown (M6)
    await asyncio.to_thread(clean_file_dir)
    cleaner = asyncio.create_task(_purge_activity_log_daily())
    yield
    cleaner.cancel()

app = FastAPI(title="Language Annotation Tool API", lifespan=lifespan)

MAX_UPLOAD_MB    = 50
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

@app.middleware("http")
async def reject_oversized_uploads(request: Request, call_next):
    """Refuse obviously oversized uploads from the Content-Length header, before reading the body."""
    if request.method == "POST" and request.url.path in ("/api/documents", "/api/admin/files"):
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_UPLOAD_BYTES + 1_000_000:
            return JSONResponse(status_code=413, content={"detail": f"File too large (max {MAX_UPLOAD_MB} MB)."})
    return await call_next(request)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_credentials=False,   # auth uses a Bearer header, not cookies
    allow_methods=["*"],
    allow_headers=["*"],
)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def _parse_iso_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _log_rental(
    db: Session,
    user: UserDB,
    action: str,
    actor: str,
    duration_days: Optional[int] = None,
    amount: Optional[float] = None,
    paid: Optional[bool] = None,
    expires_at: Optional[str] = None,
    details: Optional[str] = None,
):
    db.add(RentalLogDB(
        user_id=user.id,
        username=user.username,
        action=action,
        actor=actor,
        duration_days=duration_days,
        amount=amount,
        paid=paid,
        expires_at=expires_at,
        details=details,
        created_at=datetime.now(timezone.utc).isoformat(),
    ))


def _rental_state(user: UserDB) -> str:
    """none | active | unpaid | expired | suspended | revoked, judged by the clock and not only by the stored status. Anything unclear is closed.

    unpaid: the rental runs, but an installment is unpaid past its block time (the first one at once, a later one after the grace days)."""
    if not user.is_rented:
        return "none"
    if user.rent_status == "active":
        now = datetime.now(timezone.utc)
        exp = _parse_iso_dt(user.rent_expires_at)
        if exp is None or now >= exp:
            return "expired"
        block = _parse_iso_dt(user.rent_block_at)
        return "unpaid" if block is not None and now >= block else "active"
    return user.rent_status if user.rent_status in ("expired", "revoked") else "suspended"


def _now_s() -> str:
    """Now in UTC, whole seconds: the form of every installment time, so they can be compared as text in SQL too."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _utc_s(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _india_date(value: Optional[str]) -> str:
    dt = _parse_iso_dt(value)
    return dt.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y") if dt else "?"


def _refresh_dues(db: Session, user: UserDB):
    """Copy the earliest unpaid installment onto the account (not committed). An account without installments (a free rental, or one
    from before online payment) keeps its paid flag as the admin set it."""
    db.flush()
    rows = db.query(RentInstallmentDB).filter(RentInstallmentDB.user_id == user.id, RentInstallmentDB.status != "cancelled").all()
    due = sorted((r for r in rows if r.status == "due"), key=lambda r: r.due_at)
    if due:
        first = due[0]
        user.rent_due_at, user.rent_due_seq, user.rent_due_count, user.rent_due_paise = first.due_at, first.seq, first.count, first.amount_paise
        user.rent_block_at = min(_utc_s(payments.block_time(r.seq, _parse_iso_dt(r.due_at))) for r in due)
    else:
        user.rent_due_at = user.rent_block_at = user.rent_due_seq = user.rent_due_count = user.rent_due_paise = None
    if rows:
        user.rent_paid = not due


def _make_schedule(db: Session, user: UserDB, start: datetime, duration_days: int, total_rupees: float, count: int,
                   amounts: Optional[List[float]], paid_already: bool, actor: str, replace: bool) -> List["RentInstallmentDB"]:
    """The installments of a new rental or renewal (not committed). Installment 1 is due at the start, so the ID works only once it is
    paid, unless the admin says it was paid already (cash, free). replace: a fresh rental cancels the unpaid installments of earlier ones."""
    try:
        parts = payments.plan_amounts(total_rupees, count, amounts)
        dates = payments.due_dates(start, duration_days, len(parts)) if parts else []
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if replace:
        for r in db.query(RentInstallmentDB).filter(RentInstallmentDB.user_id == user.id, RentInstallmentDB.status == "due").all():
            r.status, r.note = "cancelled", "Replaced by a new rental"
    user.rent_amount = payments.rupees(sum(parts))
    rows = []
    if parts:
        plan_no = (db.query(func.max(RentInstallmentDB.plan_no)).filter(RentInstallmentDB.user_id == user.id).scalar() or 0) + 1
        now = _now_s()
        for seq, (paise, due) in enumerate(zip(parts, dates), start=1):
            row = RentInstallmentDB(
                user_id=user.id, plan_no=plan_no, plan_name=user.rent_plan_name, seq=seq, count=len(parts), amount_paise=paise,
                due_at=_utc_s(due), status="paid" if paid_already else "due", created_at=now,
                **({"paid_at": now, "paid_via": "admin", "marked_by": actor, "note": "Marked paid by the admin when the rental was given"}
                   if paid_already else {}),
            )
            db.add(row)
            rows.append(row)
    _refresh_dues(db, user)
    return rows


def _installment_label(seq: Optional[int], count: Optional[int], paise: Optional[int]) -> str:
    amount = f"₹{payments.rupees(paise or 0):g}"
    return f"The rent ({amount})" if (count or 1) == 1 else f"Installment {seq} of {count} ({amount})"


def _payment_notice(user: UserDB) -> Optional[str]:
    """The message about the next unpaid installment: before it is due, during the grace days, and once it has paused the ID."""
    if not user.is_rented or not user.rent_due_at:
        return None
    now = datetime.now(timezone.utc)
    due, block = _parse_iso_dt(user.rent_due_at), _parse_iso_dt(user.rent_block_at)
    what = _installment_label(user.rent_due_seq, user.rent_due_count, user.rent_due_paise)
    if block is not None and now >= block:
        if (user.rent_due_seq or 1) == 1:
            return f"{what} must be paid before your rented ID can be used. Pay it on the My Access page."
        return f"{what} was due on {_india_date(user.rent_due_at)} and is still unpaid, so your rented ID is paused. Pay it on the My Access page to use it again."
    if due is not None and now >= due:
        return f"{what} was due on {_india_date(user.rent_due_at)}. Pay it by {_india_date(user.rent_block_at)} or your rented ID will be paused."
    if due is not None and due - now <= timedelta(days=payments.notice_days()):
        return f"{what} is due on {_india_date(user.rent_due_at)}. You can pay it now on the My Access page."
    return None


def _next_payment(user: UserDB) -> Optional[dict]:
    if not user.is_rented or not user.rent_due_at:
        return None
    block = _parse_iso_dt(user.rent_block_at)
    due = _parse_iso_dt(user.rent_due_at)
    now = datetime.now(timezone.utc)
    return {
        "seq": user.rent_due_seq, "count": user.rent_due_count, "amount": payments.rupees(user.rent_due_paise or 0),
        "due_at": user.rent_due_at, "block_at": user.rent_block_at,
        "overdue": bool(due and now >= due and (user.rent_due_seq or 1) > 1), "blocking": bool(block and now >= block),
    }


def _sync_user_rental_expiry(user: UserDB, db: Session) -> bool:
    """Record an expiry in the database and the rental log. Returns True if the rental has expired."""
    if _rental_state(user) != "expired":
        return False
    if user.rent_status != "expired":
        user.rent_status = "expired"
        _log_rental(
            db, user, action="expired", actor="system",
            expires_at=user.rent_expires_at,
            details="Rental period ended automatically",
        )
        db.commit()
        db.refresh(user)
    return True


ACCESS_MESSAGES = {
    "disabled":  "Your account has been disabled by an administrator.",
    "pending":   "Your account is waiting for the administrator's approval. You cannot use any feature yet.",
    "expired":   "Your rented ID has expired. You can see its status and request a renewal.",
    "suspended": "Your rented ID is suspended. Please contact the administrator.",
    "revoked":   "Your rented ID has been revoked. Please contact the administrator.",
    "unpaid":    "Your rented ID is waiting for a payment. Open My Access to pay the installment that is due; the ID works again as soon as it is paid.",
}


def _access_state(user: UserDB) -> str:
    """active | pending | expired | suspended | revoked | disabled. Only "active" accounts have permissions."""
    if user.is_active is False:
        return "disabled"
    if _is_admin(user):
        return "active"
    rental = _rental_state(user)
    if rental not in ("none", "active"):
        return rental
    return "active" if access_policy.permissions_for(user.access_policy) else "pending"


def _permissions(user: UserDB) -> frozenset:
    if _access_state(user) != "active":
        return frozenset()
    if _is_admin(user):
        return access_policy.all_permissions()
    return access_policy.permissions_for(user.access_policy, access_policy.parse_extras(user.access_extras))


def _can_request_rental(user: UserDB) -> bool:
    return not _is_admin(user) and _access_state(user) in ("pending", "active", "expired")


def _check_permissions(user: UserDB, *needed: str, any_of: bool = False):
    """403 unless the account has every needed permission (or, with any_of, at least one of them)."""
    state = _access_state(user)
    if state != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=ACCESS_MESSAGES[state])
    have = _permissions(user)
    if not (any(p in have for p in needed) if any_of else all(p in have for p in needed)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Your account does not have permission to do this. Please contact the administrator.")


def _log_activity(user_id: Optional[int], username: str, action: str, ok: bool = True, actor: Optional[str] = None,
                  source_lang: Optional[str] = None, target_lang: Optional[str] = None, chars: Optional[int] = None,
                  ref_id=None, details: Optional[str] = None) -> bool:
    """Add one row to the activity log. Never pass text, results or file names. Call it after the request's own commit (it uses its own
    connection). A failure is logged by type only and never breaks the request. Returns True if the row was saved: opening a user's full
    text depends on it."""
    db = SessionLocal()
    try:
        db.add(ActivityLogDB(
            user_id=user_id, username=username, actor=actor or username, action=action, ok=ok,
            source_lang=(source_lang or "")[:16] or None, target_lang=(target_lang or "")[:16] or None, chars=chars,
            ref_id=str(ref_id)[:40] if ref_id is not None else None, details=(details or "")[:300] or None,
            created_at=datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        ))
        db.commit()
        return True
    except Exception as e:
        db.rollback()
        logger.warning(f"Could not write to the activity log ({type(e).__name__})")
        return False
    finally:
        db.close()


USER_LOG_DAYS = 180                                 # what users did
ADMIN_LOG_DAYS = 365                                # what the admin did ("admin." actions)

def purge_activity_log() -> int:
    """Delete activity rows that are too old (at startup and once a day). Returns how many were deleted."""
    now = datetime.now(timezone.utc)
    user_limit, admin_limit = ((now - timedelta(days=d)).isoformat(timespec="microseconds") for d in (USER_LOG_DAYS, ADMIN_LOG_DAYS))
    by_admin = ActivityLogDB.action.like("admin.%")
    db = SessionLocal()
    try:
        deleted = db.query(ActivityLogDB).filter(or_(
            by_admin & (ActivityLogDB.created_at < admin_limit), ~by_admin & (ActivityLogDB.created_at < user_limit),
        )).delete(synchronize_session=False)
        db.commit()
        if deleted:
            logger.info(f"Activity log: {deleted} old row(s) deleted.")
        return deleted
    except Exception as e:
        db.rollback()
        logger.warning(f"Could not delete old activity rows ({type(e).__name__})")
        return 0
    finally:
        db.close()


async def _purge_activity_log_daily():
    while True:
        await asyncio.to_thread(purge_activity_log)
        await asyncio.sleep(24 * 3600)


def _rental_days_left(user: UserDB) -> Optional[float]:
    if not user.is_rented or not user.rent_expires_at:
        return None
    exp = _parse_iso_dt(user.rent_expires_at)
    if exp is None:
        return None
    secs = (exp - datetime.now(timezone.utc)).total_seconds()
    return round(max(0.0, secs / 86400.0), 1)


def _rental_warning(user: UserDB, days_left: Optional[float]) -> Optional[str]:
    if not user.is_rented:
        return None
    if _rental_state(user) != "active":
        return None
    notice = _payment_notice(user)
    if notice:
        return notice
    if days_left is not None and days_left <= 3.0:
        if days_left < 1.0:
            return "Your rented ID expires in less than 24 hours. Request a renewal to avoid interruption."
        d = int(round(days_left))
        return f"Your rented ID expires in {d} day{'s' if d != 1 else ''}. Request a renewal soon."
    if user.rent_max_analyses:
        rem = user.rent_max_analyses - (user.rent_used_analyses or 0)
        if rem <= max(2, int(user.rent_max_analyses * 0.1)):
            return f"Only {max(0, rem)} analyses remaining in your rental quota."
    return None


def _user_to_out(user: UserDB) -> dict:
    days_left = _rental_days_left(user)
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": "admin" if _is_admin(user) else "user",
        "is_active": bool(user.is_active if user.is_active is not None else True),
        "is_rented": bool(user.is_rented),
        "rent_status": _rental_state(user),
        "rent_expires_at": user.rent_expires_at,
        "rent_days_left": days_left,
        "rent_warning": _rental_warning(user, days_left),
        "rent_amount": float(user.rent_amount or 0.0),
        "rent_paid": bool(user.rent_paid),
        "rent_plan_name": user.rent_plan_name,
        "rent_max_analyses": user.rent_max_analyses,
        "rent_max_chars": user.rent_max_chars,
        "rent_used_analyses": int(user.rent_used_analyses or 0),
        "rent_used_chars": int(user.rent_used_chars or 0),
        "rent_next_payment": _next_payment(user),
        "access_policy": user.access_policy if user.access_policy in access_policy.POLICIES else access_policy.NO_ACCESS,
        "access_policy_label": "Administrator" if _is_admin(user) else access_policy.label(user.access_policy),
        "is_owner": _is_admin(user),
        "portal_admin": _is_coadmin(user),
        "access_extras": list(access_policy.parse_extras(user.access_extras)),
        "access_state": _access_state(user),
        "access_message": (_payment_notice(user) or ACCESS_MESSAGES["unpaid"]) if _access_state(user) == "unpaid" else ACCESS_MESSAGES.get(_access_state(user)),
        "permissions": sorted(_permissions(user)),
        "can_request_rental": _can_request_rental(user),
        "signup_type": user.signup_type or "normal",
        "daily_usage": _daily_usage(user),
        "created_at": user.created_at,
    }


_INDIA = timezone(timedelta(hours=5, minutes=30))


def _india_today() -> str:
    return datetime.now(_INDIA).date().isoformat()


def _daily_limits() -> tuple:
    """(analyses, characters) per India-time day for normal accounts; 0 = no limit. NORMAL_DAILY_MAX_ANALYSES / NORMAL_DAILY_MAX_CHARS."""
    def read(name, default):
        try:
            return max(0, int(os.getenv(name, default)))
        except ValueError:
            return int(default)
    return read("NORMAL_DAILY_MAX_ANALYSES", "50"), read("NORMAL_DAILY_MAX_CHARS", "200000")


def _has_daily_limit(user: UserDB) -> bool:
    """Normal accounts: not a rented ID (it has its own limits), not the owner, not a co-admin."""
    return not user.is_rented and not _can_use_admin_portal(user) and any(_daily_limits())


def _daily_usage(user: UserDB) -> dict:
    max_a, max_c = _daily_limits()
    today = user.day_date == _india_today()
    return {"applies": _has_daily_limit(user), "max_analyses": max_a, "max_chars": max_c,
            "used_analyses": int(user.day_analyses or 0) if today else 0, "used_chars": int(user.day_chars or 0) if today else 0}


def _reserve_daily(user: UserDB, analyses: int, chars: int) -> bool:
    """Take a normal account's daily usage before the work starts; one UPDATE checks and counts, as for rented IDs."""
    max_a, max_c = _daily_limits()
    today = _india_today()
    same_day = func.coalesce(UserDB.day_date, "") == today
    used_a = case((same_day, func.coalesce(UserDB.day_analyses, 0)), else_=0)
    used_c = case((same_day, func.coalesce(UserDB.day_chars, 0)), else_=0)
    conditions = [UserDB.id == user.id, or_(UserDB.is_rented.is_(None), UserDB.is_rented.is_(False))]
    if max_a:
        conditions.append(used_a + analyses <= max_a)
    if max_c:
        conditions.append(used_c + chars <= max_c)
    db = SessionLocal()
    try:
        taken = db.query(UserDB).filter(*conditions).update(
            {UserDB.day_date: today, UserDB.day_analyses: used_a + analyses, UserDB.day_chars: used_c + chars}, synchronize_session=False)
        db.commit()
        if taken:
            return True
        row = db.get(UserDB, user.id)
        usage = _daily_usage(row) if row else {"used_analyses": 0, "used_chars": 0}
        if max_a and usage["used_analyses"] + analyses > max_a:
            what = f"{usage['used_analyses']}/{max_a} analyses used today, this needs {analyses}"
        else:
            what = f"{usage['used_chars']:,}/{max_c:,} characters used today, this needs {chars:,}"
        raise HTTPException(status_code=429, detail=f"Daily limit reached: {what}. It starts again at midnight (India time). "
                                                    "For more, ask the administrator for a rented ID.")
    finally:
        db.close()


def _reserve_usage(user: UserDB, analyses: int, chars: int) -> bool:
    """Take usage BEFORE the work starts: a rented ID's limits, or a normal account's daily limit. Returns True if something was taken.

    Check and increase are one UPDATE statement, so requests sent at the same moment cannot pass the limit together. Whatever does not
    succeed is given back with _refund_usage()."""
    if _is_admin(user):
        return False
    if not user.is_rented:
        return _reserve_daily(user, analyses, chars) if _has_daily_limit(user) else False
    used_a = func.coalesce(UserDB.rent_used_analyses, 0)
    used_c = func.coalesce(UserDB.rent_used_chars, 0)
    db = SessionLocal()
    try:
        taken = db.query(UserDB).filter(
            UserDB.id == user.id, UserDB.is_rented.is_(True), UserDB.rent_status == "active",
            or_(UserDB.rent_block_at.is_(None), UserDB.rent_block_at > _now_s()),
            or_(UserDB.rent_max_analyses.is_(None), UserDB.rent_max_analyses <= 0, used_a + analyses <= UserDB.rent_max_analyses),
            or_(UserDB.rent_max_chars.is_(None), UserDB.rent_max_chars <= 0, used_c + chars <= UserDB.rent_max_chars),
        ).update({UserDB.rent_used_analyses: used_a + analyses, UserDB.rent_used_chars: used_c + chars}, synchronize_session=False)
        db.commit()
        if taken:
            return True
        row = db.get(UserDB, user.id)
        if row is None or _access_state(row) != "active":
            raise HTTPException(status_code=403, detail=ACCESS_MESSAGES[_access_state(row)] if row else "This account no longer exists.")
        a, max_a, c, max_c = int(row.rent_used_analyses or 0), row.rent_max_analyses, int(row.rent_used_chars or 0), row.rent_max_chars
        if max_a and a + analyses > max_a:
            raise HTTPException(status_code=403, detail=f"Rental analysis limit reached: {a}/{max_a} used, this needs {analyses} more. "
                                                        "Please request a renewal or contact the administrator.")
        raise HTTPException(status_code=403, detail=f"Rental character limit reached: {c:,}/{max_c or 0:,} used, this needs {chars:,} more. "
                                                    "Please request a renewal or contact the administrator.")
    finally:
        db.close()


def _refund_usage(user_id: int, analyses: int, chars: int):
    """Give usage back when the work did not succeed. Never below 0 (the admin may have reset the usage meanwhile)."""
    if analyses <= 0 and chars <= 0:
        return
    db = SessionLocal()
    try:
        row = db.get(UserDB, user_id)
        if row is not None and not row.is_rented:          # a normal account's daily count, only if it is still the same day
            db.query(UserDB).filter(UserDB.id == user_id, UserDB.day_date == _india_today()).update({
                UserDB.day_analyses: case((UserDB.day_analyses > analyses, UserDB.day_analyses - analyses), else_=0),
                UserDB.day_chars: case((UserDB.day_chars > chars, UserDB.day_chars - chars), else_=0),
            }, synchronize_session=False)
        else:
            db.query(UserDB).filter(UserDB.id == user_id).update({
                UserDB.rent_used_analyses: case((UserDB.rent_used_analyses > analyses, UserDB.rent_used_analyses - analyses), else_=0),
                UserDB.rent_used_chars: case((UserDB.rent_used_chars > chars, UserDB.rent_used_chars - chars), else_=0),
            }, synchronize_session=False)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Could not give back rental usage for user {user_id} ({type(e).__name__})")
    finally:
        db.close()


def _reserve_save(user: UserDB) -> bool:
    """A rented ID can save one new result per analysis it has used. Saving costs nothing, so the result of the last allowed analysis can
    always be saved, but saving cannot go on for ever. Returns True if a save was taken."""
    if not user.is_rented or _is_admin(user):
        return False
    saves = func.coalesce(UserDB.rent_used_saves, 0)
    db = SessionLocal()
    try:
        taken = db.query(UserDB).filter(UserDB.id == user.id, saves < func.coalesce(UserDB.rent_used_analyses, 0)).update(
            {UserDB.rent_used_saves: saves + 1}, synchronize_session=False)
        db.commit()
    finally:
        db.close()
    if not taken:
        raise HTTPException(status_code=403, detail="Run NER or a translation first: each analysis can be saved once.")
    return True


def _refund_save(user_id: int):
    db = SessionLocal()
    try:
        db.query(UserDB).filter(UserDB.id == user_id, UserDB.rent_used_saves > 0).update(
            {UserDB.rent_used_saves: UserDB.rent_used_saves - 1}, synchronize_session=False)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Could not give back a save for user {user_id} ({type(e).__name__})")
    finally:
        db.close()


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> UserDB:
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload  = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        username = payload.get("sub")
        if not username:
            raise exc
    except JWTError:
        raise exc
    user = db.query(UserDB).filter(UserDB.username == username).first()
    if not user:
        raise exc
    # A token issued for a deleted account (or before a password change) must not open the account that has this username now
    if not hmac.compare_digest(str(payload.get("acc") or "").encode("utf-8"), _account_fingerprint(user.hashed_password).encode("utf-8")):
        raise exc
    # "Log out everywhere" increases the account's number. Tokens from before this feature have none and count as 0, so nobody had to log in again
    if payload.get("ver", 0) != int(user.session_version or 0):
        raise exc
    if user.is_active is False:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=ACCESS_MESSAGES["disabled"])
    if not _is_admin(user):
        _sync_user_rental_expiry(user, db)
    return user


def require_permission(*needed: str, any_of: bool = False):
    """The signed-in user, if the account's policy allows this.

    get_current_user alone only proves WHO is calling, so it also lets in accounts that are waiting for approval, expired or revoked. Use it
    directly only for what those accounts need (their own status, a renewal request, stopping their own job). Every other route needs
    require_permission or require_admin; tests/test_access_policies.py checks every route."""
    unknown = [p for p in needed if p not in access_policy.PERMISSIONS]
    if unknown or not needed:
        raise ValueError(f"Unknown or missing permission: {unknown}")      # a typo stops the server at startup

    def check(current_user: UserDB = Depends(get_current_user)) -> UserDB:
        _check_permissions(current_user, *needed, any_of=any_of)
        return current_user
    return check


def require_admin(current_user: UserDB = Depends(get_current_user)) -> UserDB:
    """The admin portal: the owner or a co-admin. Routes about one account also stop a co-admin there (require_admin_for_account,
    _guard_target); what only the owner may do uses require_owner."""
    if not _can_use_admin_portal(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return current_user


def require_owner(current_user: UserDB = Depends(get_current_user)) -> UserDB:
    if not _is_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can do this.")
    return current_user


def require_admin_for_account(user_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)) -> UserDB:
    """require_admin for /api/admin/users/{user_id}...: a co-admin may not open or change the owner or a co-admin."""
    if not _is_admin(admin):
        _guard_target(admin, db.query(UserDB).filter(UserDB.id == user_id).first())
    return admin


# ── failed logins ─────────────────────────────────────────────────────────
# Wrong passwords are counted per (client address, username) and per client address, in this process's memory (the server runs one
# worker). Behind the deploy's Caddy the client address comes from X-Forwarded-For (FORWARDED_ALLOW_IPS in deploy/oracle/docker-compose.yml).
# The account key includes the address, so somebody guessing from one place cannot lock the real admin out everywhere.
LOGIN_WINDOW_SECONDS      = max(60, int(os.getenv("LOGIN_WINDOW_SECONDS", "900")))
LOGIN_MAX_FAILURES        = max(1, int(os.getenv("LOGIN_MAX_FAILURES", "5")))
LOGIN_MAX_FAILURES_PER_IP = max(1, int(os.getenv("LOGIN_MAX_FAILURES_PER_IP", "30")))
_LOGIN_FAILS: dict = {}
_LOGIN_FAILS_LOCK = threading.Lock()


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _failures_wait(limits: list) -> int:
    """Seconds until another try is allowed: 0 if every (key, limit) is below its limit."""
    now, wait = time.monotonic(), 0
    with _LOGIN_FAILS_LOCK:
        for key, limit in limits:
            times = [t for t in _LOGIN_FAILS.get(key, []) if now - t < LOGIN_WINDOW_SECONDS]
            if times:
                _LOGIN_FAILS[key] = times
            else:
                _LOGIN_FAILS.pop(key, None)
            if len(times) >= limit:
                wait = max(wait, int(times[0] + LOGIN_WINDOW_SECONDS - now) + 1)
    return wait


def _record_failure(*keys):
    now = time.monotonic()
    with _LOGIN_FAILS_LOCK:
        if len(_LOGIN_FAILS) > 20000:                       # memory bound: forget entries whose window has passed
            for k in [k for k, v in _LOGIN_FAILS.items() if not v or now - v[-1] >= LOGIN_WINDOW_SECONDS]:
                del _LOGIN_FAILS[k]
        for key in keys:
            _LOGIN_FAILS.setdefault(key, []).append(now)


def _clear_failures(*keys):
    with _LOGIN_FAILS_LOCK:
        for key in keys:
            _LOGIN_FAILS.pop(key, None)


def _too_many_failures(wait: int, what: str = "failed logins"):
    minutes = max(1, (wait + 59) // 60)
    raise HTTPException(status_code=429, detail=f"Too many {what}. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
                        headers={"Retry-After": str(wait)})

# -------------------------------------------------------
# Pydantic Models
# -------------------------------------------------------
_USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,30}$")
_EMAIL_RE    = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

class UserRegister(BaseModel):
    username: str
    email: str
    password: str
    account_type: str = "normal"                # normal: works at once (OPEN_REGISTRATION_POLICY) | rented: waits for the admin
    rental_days: Optional[int] = None           # rented only: how many days the person asks for (default 30)
    rental_note: Optional[str] = None           # rented only: a note for the admin

class UserLogin(BaseModel):
    username: str
    password: str

class Token(BaseModel):
    access_token: str
    token_type: str

class UserOut(BaseModel):
    id: int
    username: str
    email: str
    role: str = "user"
    is_active: bool = True
    is_rented: bool = False
    rent_status: str = "none"
    rent_expires_at: Optional[str] = None
    rent_days_left: Optional[float] = None
    rent_warning: Optional[str] = None
    rent_amount: float = 0.0
    rent_paid: bool = False
    rent_plan_name: Optional[str] = None
    rent_max_analyses: Optional[int] = None
    rent_max_chars: Optional[int] = None
    rent_used_analyses: int = 0
    rent_used_chars: int = 0
    rent_next_payment: Optional[dict] = None    # the earliest unpaid installment (see _next_payment)
    access_policy: str = access_policy.NO_ACCESS
    access_policy_label: str = ""
    access_extras: List[str] = []
    is_owner: bool = False                      # the one admin (ADMIN_USERNAME)
    portal_admin: bool = False                  # a co-admin: may use the admin portal, given by the owner
    signup_type: str = "normal"                 # what the person chose when registering: normal | rented
    daily_usage: Optional[dict] = None          # a normal account's limit and usage today (India time)
    access_state: str = "pending"
    access_message: Optional[str] = None
    permissions: List[str] = []
    can_request_rental: bool = False
    created_at: Optional[str] = None
    class Config:
        from_attributes = True

class TextRequest(BaseModel):
    text: str
    lang: Optional[str] = None   # source language; picks the NER model (auto-detected if omitted)

class TranslationRequest(BaseModel):
    text: str
    source_lang: str = "en"
    target_lang: str = "fr"
    engine: Optional[str] = None      # "auto"/None = the server's order; else one of KNOWN_PROVIDERS, tried first

class AnnotationCreate(BaseModel):
    original_text:   str
    translated_text: Optional[str] = None
    ner_tags:        Optional[str] = None
    sentiment:       Optional[str] = None      # JSON from POST /api/sentiment, possibly corrected by hand (sentiment.validate_stored)
    source_lang:     Optional[str] = "en"
    target_lang:     Optional[str] = "fr"
    source_name:     Optional[str] = None

class AnnotationUpdate(BaseModel):
    original_text:   Optional[str] = None
    translated_text: Optional[str] = None
    ner_tags:        Optional[str] = None
    sentiment:       Optional[str] = None      # "" or "null" removes it
    source_lang:     Optional[str] = None
    target_lang:     Optional[str] = None
    checked:         Optional[List[List[int]]] = None   # the parts of the text a person has checked: [[start, end], ...]

class AnnotationResponse(BaseModel):
    id:              int
    original_text:   str
    translated_text: Optional[str] = None
    ner_tags:        Optional[str] = None
    sentiment:       Optional[str] = None
    source_lang:     Optional[str] = "en"
    target_lang:     Optional[str] = "fr"
    source_name:     Optional[str] = None
    truncated:       bool = False        # True when a list view clipped very long text/entities
    review_status:   str = "pending"
    review_notes:    Optional[str] = None
    reviewed_by:     Optional[str] = None
    reviewed_at:     Optional[str] = None
    checked_percent: Optional[int] = None  # how much of the text was marked checked in the line / row / column editor
    class Config:
        from_attributes = True

# -------------------------------------------------------
# Translation  (MyMemory REST → Google fallback)
# -------------------------------------------------------

# MyMemory rejects queries over ~500 chars, so stay safely below that
TRANSLATE_CHUNK_CHARS = 450
# BERT NER handles 512 tokens; ~800 chars stays under that even for non-Latin scripts
NER_CHUNK_CHARS       = 800
# Optional overlapping windows (NER_STRIDE_TOKENS > 0, e.g. 64): text goes to the model in pieces of up to NER_WINDOW_CHARS
# and Hugging Face cuts them into 512-token windows that overlap by that many tokens and merges the overlap, so a name on a
# window edge is seen whole. 0 keeps the sentence-aware 800-character chunks.
NER_WINDOW_CHARS      = 3000
MAX_TEXT_CHARS        = 20000

_SENTENCE_RE = re.compile(r"[^.!?।。！？\n]*[.!?।。！？\n]+|[^.!?।。！？\n]+", re.S)

def chunk_text(text: str, max_len: int) -> List[tuple]:
    """Split text into (offset, chunk) pairs of at most max_len chars, preferring sentence boundaries."""
    chunks: List[tuple] = []
    start = end = None
    for m in _SENTENCE_RE.finditer(text):
        # a single over-long sentence is hard-split
        for s in range(m.start(), m.end(), max_len):
            e = min(s + max_len, m.end())
            if start is None:
                start, end = s, e
            elif e - start <= max_len:
                end = e
            else:
                chunks.append((start, text[start:end]))
                start, end = s, e
    if start is not None:
        chunks.append((start, text[start:end]))
    return chunks

def _check_length(text: str):
    if len(text) > MAX_TEXT_CHARS:
        raise HTTPException(status_code=413, detail=f"Text too long (max {MAX_TEXT_CHARS} characters).")

# Map short codes to full language names for MyMemory
_LANG_MAP = {
    "en": "en-GB", "hi": "hi-IN", "fr": "fr-FR", "es": "es-ES",
    "de": "de-DE", "zh": "zh-CN", "ar": "ar-SA", "ja": "ja-JP",
    "ru": "ru-RU", "auto": "en-GB",
}

def _mymemory_translate(src: str, tgt: str, text: str) -> str:
    """MyMemory free API — 5 000 words/day, no key needed."""
    src_mm = _LANG_MAP.get(src, f"{src}-{src.upper()}")
    tgt_mm = _LANG_MAP.get(tgt, f"{tgt}-{tgt.upper()}")
    langpair = f"{src_mm}|{tgt_mm}"
    params = {"q": text, "langpair": langpair}
    if MYMEMORY_EMAIL:
        params["de"] = MYMEMORY_EMAIL
    resp = http_requests.get("https://api.mymemory.translated.net/get", params=params, timeout=10)
    data = resp.json()
    if resp.status_code == 200 and data.get("responseStatus") == 200:
        translated = data["responseData"]["translatedText"]
        if translated and translated.strip():
            return translated
    raise ValueError(f"MyMemory returned: {data.get('responseDetails', 'unknown error')}")

def _mymemory_long(src: str, tgt: str, text: str) -> str:
    """MyMemory refuses requests over ~500 chars, so translate longer text in small pieces."""
    parts = [_mymemory_translate(src, tgt, c.strip()) for _, c in chunk_text(text, TRANSLATE_CHUNK_CHARS) if c.strip()]
    return " ".join(parts)

# Google wants region codes for Chinese
_GOOGLE_LANG = {"zh": "zh-CN"}

# Google throttles to ~5 requests/second per IP; space request starts out so parallel workers stay under it
GOOGLE_MIN_INTERVAL = 0.35
_google_gate_lock   = threading.Lock()
_google_next_slot   = 0.0

# When a provider reports throttling / bad credentials, every worker skips it for a while and uses the next one
GOOGLE_COOLDOWN_SECONDS = 90
AZURE_THROTTLE_COOLDOWN = 15       # seconds; Azure recovers quickly once the send rate drops
AZURE_AUTH_COOLDOWN     = 600      # wrong key/region or free quota used up: do not hammer it
LLM_AUTH_COOLDOWN       = 600      # an LLM key was refused
LLM_LIMIT_COOLDOWN      = 60       # an LLM rate limit or (free-tier) quota was reached
_blocked_until = {"azure": 0.0, "google": 0.0, "local": 0.0, "gemini": 0.0, "claude": 0.0}

def _provider_ok(name: str) -> bool:
    return time.monotonic() >= _blocked_until[name]

def _block_provider(name: str, seconds: float):
    _blocked_until[name] = time.monotonic() + seconds

def _azure_ready() -> bool:
    return azure_translator.is_configured() and _provider_ok("azure")

def _sleep_unless_cancelled(seconds: float, cancelled=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not (cancelled and cancelled()):
        time.sleep(0.25)

def _google_wait_turn():
    global _google_next_slot
    with _google_gate_lock:
        now  = time.monotonic()
        wait = max(0.0, _google_next_slot - now)
        _google_next_slot = max(now, _google_next_slot) + GOOGLE_MIN_INTERVAL
    if wait:
        time.sleep(wait)

def _google_translate(src: str, tgt: str, text: str) -> str:
    """Google Translate via deep-translator."""
    from deep_translator import GoogleTranslator
    _google_wait_turn()
    from deep_translator.exceptions import LanguageNotSupportedException
    s, t = _GOOGLE_LANG.get(src, src), _GOOGLE_LANG.get(tgt, tgt)
    try:
        out = GoogleTranslator(source=s, target=t).translate(text)
    except LanguageNotSupportedException:
        out = GoogleTranslator(source="auto", target=t).translate(text)   # unknown source: let Google detect it
    if not out:
        raise ValueError("Google returned an empty translation")
    return out

# ── translation providers ───────────────────────────────────────────────
# TRANSLATION_PROVIDERS is an ordered, comma-separated list. Default "azure,local": Azure when a key is configured,
# otherwise (or when Azure fails) the offline open-source models. "google" (an unofficial scraper) and "mymemory"
# (a rate-limited free API) are available but must be opted into. "gemini" and "claude" are large language models
# (llm_provider.py); they need GEMINI_API_KEY / ANTHROPIC_API_KEY and are skipped without one.
KNOWN_PROVIDERS = ("azure", "local", "google", "mymemory", "gemini", "claude")
PROVIDER_LABELS = {
    "azure":    "Azure Translator",
    "local":    "Local open-source models (offline)",
    "google":   "Google Translate (unofficial)",
    "mymemory": "MyMemory",
    "gemini":   "Google Gemini (LLM)",
    "claude":   "Anthropic Claude (LLM)",
}
AZURE_CHUNK_CHARS      = 4500   # Azure accepts 50,000 per request; larger chunks mean fewer calls and better context
LLM_CHUNK_CHARS        = 3000   # one LLM request per piece; the answer must fit in its output limit
LOCAL_CHUNK_CHARS      = 1200   # local models are slow: small chunks keep progress and Cancel responsive
LOCAL_FAILURE_COOLDOWN = 120    # e.g. a model could not be downloaded: do not retry on every chunk

ROMAN_HINDI = "hi-Latn"        # Azure's code for Hindi written in English letters

def _provider_order(engine: Optional[str] = None) -> List[str]:
    """Providers in the order they are tried. An engine the user chose goes first; the others stay as fallback."""
    raw   = os.getenv("TRANSLATION_PROVIDERS", "azure,local")
    order = [n for n in (x.strip().lower() for x in raw.split(",")) if n in KNOWN_PROVIDERS] or ["local"]
    order = list(dict.fromkeys(order))
    if engine in KNOWN_PROVIDERS:
        order = [engine] + [n for n in order if n != engine]
    return order

def _provider_ready(name: str, src: str, tgt: str) -> bool:
    if name == "azure":
        return _azure_ready()
    if name == "local":
        return local_translator.is_available() and local_translator.supports(src, tgt) and _provider_ok("local")
    if name == "google":
        return _provider_ok("google")
    if name in llm_provider.KNOWN:
        return llm_provider.is_configured(name) and _provider_ok(name)
    return src != ROMAN_HINDI                              # mymemory (it has no code for Hindi in English letters)

def _first_ready(src: str, tgt: str, engine: Optional[str] = None) -> Optional[str]:
    return next((n for n in _provider_order(engine) if _provider_ready(n, src, tgt)), None)

def _chunk_chars(src: str, tgt: str, engine: Optional[str] = None) -> int:
    first = _first_ready(src, tgt, engine)
    return {"azure": AZURE_CHUNK_CHARS, "google": AZURE_CHUNK_CHARS, "local": LOCAL_CHUNK_CHARS,
            "gemini": LLM_CHUNK_CHARS, "claude": LLM_CHUNK_CHARS}.get(first, TRANSLATE_CHUNK_CHARS)

# Each _try_* returns the translation, or None meaning "use the next provider".
# patient=True (background documents) retries and waits out throttling; False (a user waiting) fails over quickly.

def _try_azure(src: str, tgt: str, text: str, cancelled, patient: bool = True) -> Optional[str]:
    if not _azure_ready():
        return None
    for attempt in range(4 if patient else 1):
        if cancelled():
            return None
        try:
            return azure_translator.translate(src, tgt, text, cancelled=cancelled)
        except azure_translator.AzureAuthError as e:
            _block_provider("azure", AZURE_AUTH_COOLDOWN)
            logger.error(f"Azure rejected the request ({e}); skipping it for {AZURE_AUTH_COOLDOWN}s")
            return None
        except azure_translator.AzureThrottled as e:
            wait = min(60.0, e.retry_after or 5.0 * (attempt + 1))
            if not patient:
                _block_provider("azure", e.retry_after or AZURE_THROTTLE_COOLDOWN)
                logger.warning(f"Azure throttled ({e}); trying the next provider")
                return None
            logger.warning(f"Azure throttled (attempt {attempt + 1}); waiting {wait:.0f}s")
            _sleep_unless_cancelled(wait, cancelled)
        except Exception as e:
            logger.warning(f"Azure failed (attempt {attempt + 1}): {str(e)[:120]}")
            if patient:
                _sleep_unless_cancelled(2.0 * (attempt + 1), cancelled)
    return None

def _try_local(src: str, tgt: str, text: str, cancelled, patient: bool = True) -> Optional[str]:
    if not _provider_ready("local", src, tgt):
        return None
    try:
        return local_translator.translate(src, tgt, text, cancelled=cancelled)
    except local_translator.Cancelled:
        return None
    except Exception as e:
        logger.error(f"Local translation failed ({type(e).__name__}: {str(e)[:200]}); skipping it for {LOCAL_FAILURE_COOLDOWN}s")
        _block_provider("local", LOCAL_FAILURE_COOLDOWN)
        return None

def _try_google(src: str, tgt: str, text: str, cancelled, patient: bool = True) -> Optional[str]:
    for attempt in range(3 if patient else 1):
        if cancelled() or not _provider_ok("google"):
            return None
        try:
            return _google_translate(src, tgt, text)
        except Exception as e:
            if "too many requests" in str(e).lower() or "429" in str(e):
                _block_provider("google", GOOGLE_COOLDOWN_SECONDS)
                logger.warning(f"Google is throttling us; skipping it for {GOOGLE_COOLDOWN_SECONDS}s")
                return None
            logger.warning(f"Google failed (attempt {attempt + 1}): {str(e)[:120]}")
            if patient:
                _sleep_unless_cancelled(1.5 * (attempt + 1), cancelled)
    return None

def _try_mymemory(src: str, tgt: str, text: str, cancelled, patient: bool = True) -> Optional[str]:
    if not _provider_ready("mymemory", src, tgt):
        return None
    try:
        return _mymemory_long(src, tgt, text)
    except Exception as e:
        logger.warning(f"MyMemory failed: {str(e)[:160]}")
        return None

def _try_llm(name: str, src: str, tgt: str, text: str, cancelled, patient: bool = True) -> Optional[str]:
    if not _provider_ready(name, src, tgt):
        return None
    for attempt in range(3 if patient else 1):
        if cancelled():
            return None
        try:
            return llm_provider.translate(src, tgt, text, provider=name)
        except llm_provider.LLMAuthError as e:
            _block_provider(name, LLM_AUTH_COOLDOWN)
            logger.error(f"{name} rejected the request ({e}); skipping it for {LLM_AUTH_COOLDOWN}s")
            return None
        except llm_provider.LLMRateLimited as e:
            if not patient or attempt == 2:
                _block_provider(name, LLM_LIMIT_COOLDOWN)
                logger.warning(f"{name}: {e}; trying the next provider")
                return None
            logger.warning(f"{name}: {e} (attempt {attempt + 1}); waiting")
            _sleep_unless_cancelled(20.0 * (attempt + 1), cancelled)
        except llm_provider.LLMError as e:
            logger.warning(f"{name} failed (attempt {attempt + 1}): {str(e)[:160]}")
            if patient:
                _sleep_unless_cancelled(2.0 * (attempt + 1), cancelled)
    return None

_TRY = {"azure": _try_azure, "local": _try_local, "google": _try_google, "mymemory": _try_mymemory,
        "gemini": lambda *a, **k: _try_llm("gemini", *a, **k), "claude": lambda *a, **k: _try_llm("claude", *a, **k)}

def _translate_piece(src: str, tgt: str, text: str, cancelled=lambda: False, patient: bool = False, engine: Optional[str] = None) -> tuple:
    """Try the configured providers in order (a chosen engine first). Returns (translation, provider) or (None, None)."""
    if src == "hi" and hinglish.is_romanized_hindi(text):
        # Azure given from=hi returns Hindi typed in English letters UNCHANGED (tested 2026-11-18: no translation, no error); from=hi-Latn translates it.
        # The offline model and MyMemory cannot read it, so they are skipped for such text; Google falls back to auto-detection.
        src = ROMAN_HINDI
    preferred = _first_ready(src, tgt, engine)
    # Only a result from the preferred provider is cached, so a temporary outage never leaves a fallback translation behind.
    key = result_cache.make_key("mt", preferred, src, tgt, text, os.getenv("LOCAL_MT_BEAMS", "2"),
                                os.getenv("LOCAL_MT_JA_MODEL", ""),
                                llm_provider.model_name(preferred) if preferred in llm_provider.KNOWN else "") if preferred else None
    if key:
        hit = result_cache.get_json(key)
        if hit:
            return hit["text"], hit["provider"]
    for name in _provider_order(engine):
        if cancelled():
            break
        out = _TRY[name](src, tgt, text, cancelled, patient)
        if out:
            if key and name == preferred:
                result_cache.put_json(key, {"text": out, "provider": name})
            return out, name
    return None, None

def _no_provider_message(src: str, tgt: str) -> str:
    """Why nothing could translate this pair, in words a user can act on."""
    base = f"Translation failed ({src}→{tgt}): no translation provider could handle it."
    if not local_translator.supports(src, tgt) and not _azure_ready():
        return (f"{base} Offline translation is not available for this language pair, and Azure Translator is not set up. "
                f"Add an Azure key to backend/.env (see check_translation.py) to translate it.")
    return base + " Check the server log."

def perform_translation(src: str, tgt: str, text: str, used: Optional[list] = None, engine: Optional[str] = None) -> str:
    """Translate text of any length. `used`, if given, receives the names of the providers that did the work.
    `engine` (optional) is tried first; the other providers stay as fallback."""
    if src == tgt:
        return text
    out = []
    for _, chunk in chunk_text(text, _chunk_chars(src, tgt, engine)):
        core = chunk.strip()
        if not core:
            continue
        if not any(ch.isalpha() for ch in core):
            out.append(chunk)
            continue
        translated, name = _translate_piece(src, tgt, core, patient=False, engine=engine)
        if translated is None:
            logger.error(f"No translation provider succeeded for {src}->{tgt} (order: {_provider_order(engine)})")
            raise HTTPException(status_code=502, detail=_no_provider_message(src, tgt))
        out.append(translated + (chunk[len(chunk.rstrip()):] or " "))
        if used is not None and name not in used:
            used.append(name)
    logger.info(f"Translation ok: {src}->{tgt} via {used}")
    return "".join(out).strip()

def _provider_note(n: str) -> str:
    if n == "azure" and not azure_translator.is_configured():
        return " [no key set]"
    if n in llm_provider.KNOWN:
        return f" ({llm_provider.model_name(n)})" if llm_provider.is_configured(n) else " [no key set]"
    return ""

logger.info("Translation providers (in order): " + ", ".join(f"{n}{_provider_note(n)}" for n in _provider_order()))
if llm_provider.configured():
    logger.info("LLMs set up: " + ", ".join(f"{n} ({llm_provider.model_name(n)})" for n in llm_provider.configured()))

# -------------------------------------------------------
# NER  (lazy-loaded BERT)
# -------------------------------------------------------
_ner_pipelines: dict = {}

# Which model each language uses is NOT hard-coded here: it comes from the model registry (backend/ner_models.json, see ner_registry.py and
# "Changing or adding an NER model" in README.md). Today:
#   English: the B-noFIN student (distilroberta-base, PER/ORG/LOC/MISC), decision D1; falls back to dslim/bert-base-NER if its weights cannot be loaded.
#   Hindi and eight other Indian languages: neuronsbyisshu/indicbert-hi-ner-naamapadam (CC0, PER/ORG/LOC).
#   Every other language: Davlan/xlm-roberta-base-ner-hrl (XLM-R base, AFL-3.0, PER/ORG/LOC), decision D2(a) of 2026-11-25; it replaced the WikiANN model
#   that had no declared licence. Both models have a DATE label in their output head, but the previous one predicted 0 dates on 4,472 Hindi sentences and 2 on
#   2,737 German/Spanish/French sentences, and a 5-sentence check found none for the new one either, so dates are effectively not detected.
# NER_MODEL_EN / NER_MODEL_HI / NER_MODEL_MULTI (a registry name, a Hugging Face id or a local folder) still work and win over the registry file.
import ner_registry

_NER_REGISTRY = ner_registry.load()

NER_MODEL_EN    = _NER_REGISTRY.group_source("en")
NER_MODEL_HI    = _NER_REGISTRY.group_source("indic")
NER_MODEL_MULTI = _NER_REGISTRY.group_source("*")
_NER_LANG_ROUTES = _NER_REGISTRY.language_routes()        # routes for one language (e.g. "fr"), only if a registry file defines any

# Hindi and eight other Indian languages share one open (CC0) model: trained on Hindi only, it transfers to these languages through IndicBERTv2's
# pretraining (strict F1 0.73-0.85 on human-labelled test sets; see evaluation/RESULTS.md and GET /api/languages for each language's status).
# Odia (F1 0.27) and Assamese (51 test sentences) are NOT included.
INDIC_NER_LANGS = {"hi", "mr", "bn", "ta", "te", "gu", "kn", "ml", "pa"}

def ner_model_name(lang: str) -> str:
    """The model used for a language: a route for that language alone, else English, the Indian-language model, or the multilingual one."""
    if lang in _NER_LANG_ROUTES:
        return _NER_LANG_ROUTES[lang]
    return NER_MODEL_EN if lang == "en" else NER_MODEL_HI if lang in INDIC_NER_LANGS else NER_MODEL_MULTI

# A model that cannot be loaded (weights not published yet, no internet) is replaced by its registry 'fallback' so the app keeps working.
# primary source -> fallback source actually in use; reported by GET /health/models and part of the result-cache key.
_ner_fallbacks: dict = {}

def effective_ner_model(lang: str) -> str:
    """The model that really answers for a language (the fallback while the primary cannot be loaded)."""
    primary = ner_model_name(lang)
    return _ner_fallbacks.get(primary, primary)

def _plain_fast_tokenizer(model: str):
    """A tokenizer built from tokenizer.json, for models whose tokenizer_config names a class newer than the pinned transformers."""
    from huggingface_hub import hf_hub_download
    from transformers import PreTrainedTokenizerFast
    local = Path(model)
    file = local / "tokenizer.json" if local.is_dir() else hf_hub_download(model, "tokenizer.json")
    cfg_file = local / "tokenizer_config.json" if local.is_dir() else hf_hub_download(model, "tokenizer_config.json")
    cfg = json.loads(Path(cfg_file).read_text(encoding="utf-8"))
    specials = {k: cfg[k] for k in ("unk_token", "pad_token", "cls_token", "sep_token", "mask_token", "bos_token", "eos_token") if k in cfg}
    return PreTrainedTokenizerFast(tokenizer_file=str(file), model_max_length=512, **specials)

def _remote_code_options(model: str) -> dict:
    """Extra arguments for a model that the registry marks as running code from its own repository (trust_remote_code, with a pinned commit).
    Only a registry entry can do this (ner_registry checks the pin); NER_ALLOW_REMOTE_CODE=0 refuses it here."""
    entry = _NER_REGISTRY.options_for(model)
    if not entry.get("trust_remote_code"):
        return {}
    if os.getenv("NER_ALLOW_REMOTE_CODE", "1").strip().lower() in ("0", "false", "no", "off"):
        raise RuntimeError(f"{model} runs code from its model repository, which is switched off (NER_ALLOW_REMOTE_CODE=0)")
    logger.warning(f"{model} runs code from its model repository (trust_remote_code), pinned to commit {entry['revision']}.")
    return {"trust_remote_code": True, "revision": entry["revision"]}

def _hf_ner_pipeline(model: str):
    from transformers import pipeline
    extra = _remote_code_options(model)
    try:
        # "first" keeps whole words; "simple" splits names into ##subword fragments
        return pipeline("ner", model=model, aggregation_strategy="first", **extra)
    except ValueError as e:
        if "TokenizersBackend" not in str(e):
            raise
        return pipeline("ner", model=model, tokenizer=_plain_fast_tokenizer(model), aggregation_strategy="first", **extra)

# Memory limit: each NER model takes about 0.9-1.1 GB of RAM once loaded (measured), and the app has three (English, Indian, multilingual).
# At most NER_MAX_MODELS stay loaded; when another one is needed, the least recently used is dropped (it is loaded again, in 20-30 s, if needed later).
# 0 means no limit. The dict keeps insertion order, so "most recently used" = moved to the end.
_ner_cache_lock = threading.Lock()      # guards the dict
_ner_load_lock = threading.Lock()       # one model load at a time, so two requests never load the same model twice

def _ner_max_models() -> int:
    try:
        return max(0, int(os.getenv("NER_MAX_MODELS", "2")))
    except ValueError:
        return 2

def _evict_ner_models():
    """Drop the least recently used pipelines until the limit holds (call with _ner_cache_lock held)."""
    limit = _ner_max_models()
    dropped = []
    while limit and len(_ner_pipelines) > limit:
        oldest = next(iter(_ner_pipelines))
        del _ner_pipelines[oldest]
        dropped.append(oldest)
    if dropped:
        import gc
        gc.collect()                    # a request still using a dropped model keeps its own reference until it finishes
        logger.info(f"NER memory limit ({limit} models): unloaded {', '.join(dropped)}")

# ONNX build of a model (export_onnx_ner.py; model.onnx = fp32, identical output, model_int8.onnx = INT8, smaller, lost accuracy on one test set).
# A model gets one through its registry entry ("onnx_dir", "onnx_file"), in every language it serves. The old NER_ONNX_DIR setting still works for English
# only. An export is only ever used for the model it was made from: export_onnx_ner.py records that in export_info.json, and a different model is refused.
_ner_onnx_used: dict = {}           # model source -> (folder, file) of the ONNX build it was loaded from; reported by /health/models, part of the cache key

def _onnx_export_source(folder: Path) -> Optional[str]:
    """The model an ONNX folder was exported from, from export_info.json; None for folders made before that file existed."""
    try:
        return str(json.loads((folder / "export_info.json").read_text(encoding="utf-8")).get("source") or "") or None
    except (OSError, ValueError):
        return None

def _onnx_choice(model: str, lang: str):
    """(folder, file, where it was configured) of the ONNX build to use for `model`, or None to use the normal PyTorch model."""
    entry = _NER_REGISTRY.options_for(model)
    if entry.get("onnx_dir"):
        folder = Path(entry["onnx_dir"])
        if not folder.is_absolute():
            folder = Path(__file__).resolve().parent / folder
        file, where = str(entry.get("onnx_file") or "model.onnx"), "the registry"
    elif lang == "en" and os.getenv("NER_ONNX_DIR", "").strip():
        folder, file, where = Path(os.environ["NER_ONNX_DIR"].strip()), os.getenv("NER_ONNX_FILE", "model_int8.onnx").strip(), "NER_ONNX_DIR"
    else:
        return None
    if not (folder / file).exists():
        logger.warning(f"ONNX file {folder / file} (from {where}) does not exist: using the normal {model} model instead.")
        return None
    made_from = _onnx_export_source(folder)
    if made_from and made_from != model:
        logger.warning(f"ONNX folder {folder} was exported from {made_from}, not from {model}: NOT used (it would give another model's results). "
                       f"Export {model} again with export_onnx_ner.py.")
        return None
    if where == "NER_ONNX_DIR":
        logger.warning(f"NER_ONNX_DIR is the old way to choose an ONNX build and does not say which model it belongs to"
                       f"{'' if made_from else ' (this folder has no export_info.json, so it cannot be checked)'}. "
                       f"Put \"onnx_dir\" / \"onnx_file\" on the model's entry in ner_models.json instead; if you changed the English model, export it again.")
    return folder, file, where

def _load_ner_pipeline(model: str, lang: str):
    _ner_onnx_used.pop(model, None)
    choice = _onnx_choice(model, lang)
    if choice:
        folder, file, where = choice
        try:
            import onnx_ner
            logger.info(f"Loading ONNX NER model {folder}/{file} (from {where}) …")
            nlp = onnx_ner.load_pipeline(str(folder), file=file, threads=os.getenv("TORCH_THREADS") or None)
            _ner_onnx_used[model] = (str(folder), file)
            return nlp
        except Exception as e:                           # onnxruntime missing, damaged file ...: the normal model still works, just slower
            logger.warning(f"ONNX build {folder}/{file} could not be loaded ({type(e).__name__}: {str(e)[:200]}): using the normal {model} model instead.")
    logger.info(f"Loading NER model {model} …")
    entry = _NER_REGISTRY.options_for(model)
    if entry.get("loader") == "otter":
        import otter_ner
        _remote_code_options(model)                      # logs the warning, or refuses when remote code is switched off
        return otter_ner.load(model, revision=entry["revision"], threshold=entry.get("threshold", 0.25))
    return _hf_ner_pipeline(model)

def _load_ner_with_fallback(model: str, lang: str):
    """Load `model`; if that fails and the registry names a fallback for it, load the fallback instead (and say so)."""
    try:
        nlp = _load_ner_pipeline(model, lang)
        _ner_fallbacks.pop(model, None)
        return nlp
    except Exception as e:
        fallback = _NER_REGISTRY.fallback_of(model)
        if not fallback:
            raise
        logger.warning(f"NER model {model} could not be loaded ({type(e).__name__}: {str(e)[:200]}). Using the fallback {fallback} "
                       f"instead; accuracy may be lower. See 'Changing or adding an NER model' in README.md.")
        nlp = _load_ner_pipeline(fallback, lang)
        _ner_fallbacks[model] = fallback
        return nlp

def get_ner_pipeline(lang: str = "en"):
    """Lazy-load one NER pipeline per model (English text uses the English model), keeping at most NER_MAX_MODELS loaded."""
    model = ner_model_name(lang)
    with _ner_cache_lock:
        if model in _ner_pipelines:
            nlp = _ner_pipelines.pop(model)
            _ner_pipelines[model] = nlp                     # mark as most recently used
            return nlp
    with _ner_load_lock:
        with _ner_cache_lock:                               # another request may have loaded it while we waited
            if model in _ner_pipelines:
                return _ner_pipelines[model]
        nlp = _load_ner_with_fallback(model, lang)
        with _ner_cache_lock:
            _ner_pipelines[model] = nlp
            _evict_ner_models()
        logger.info("NER model loaded.")
        return nlp

# Chinese and Japanese are written without spaces, so "the whole word" is the whole clause. For them entities are grouped from word pieces
# (aggregation "simple") and are not grown to the nearest space or punctuation mark.
NO_SPACE_LANGS = {"zh", "ja"}

from ner_clean import _EDGE_PUNCT, _is_wordchar, _snap_to_token, _clean_entities     # noqa: E402  (shared with the evaluation scripts)

class JobCancelled(Exception):
    pass

# HF pipelines/tokenizers are not safe to call from several threads at once
_ner_lock = threading.Lock()

def run_ner(text: str, lang: str, progress=None, cancelled=None, batch_size: Optional[int] = None) -> list:
    """NER over text of any length: chunked, batched, offsets mapped back to the full text.

    progress(done, total) and cancelled() are optional hooks for long background jobs.
    """
    nlp    = get_ner_pipeline(lang)
    if batch_size is None:
        # On a CPU, batching made NER slower in our tests (20,000-character document: batch 1 = 15.3 s, batch 8 = 17.8 s with
        # PyTorch; 9.9 s against 14.6 s with ONNX), and sorting chunks by length did not help. A GPU may behave differently.
        try:
            batch_size = max(1, int(os.getenv("NER_BATCH_SIZE", "1") or 1))
        except ValueError:
            batch_size = 1
    try:
        stride = max(0, min(256, int(os.getenv("NER_STRIDE_TOKENS", "0") or 0)))
    except ValueError:
        stride = 0
    try:
        chunk_chars = max(100, int(os.getenv("NER_CHUNK_CHARS", "") or NER_CHUNK_CHARS))
    except ValueError:
        chunk_chars = NER_CHUNK_CHARS
    chunks = [(o, c) for o, c in chunk_text(text, NER_WINDOW_CHARS if stride else chunk_chars) if c.strip()]
    extra  = {"stride": stride} if stride else {}
    if lang in NO_SPACE_LANGS:
        extra["aggregation_strategy"] = "simple"
    onnx_dir, onnx_file = _ner_onnx_used.get(effective_ner_model(lang), ("", ""))     # the INT8 build gives different results from fp32 or PyTorch
    model_id = "|".join([effective_ner_model(lang), onnx_dir, onnx_file, str(stride)])
    tag = _NER_REGISTRY.variant_tag(effective_ner_model(lang))       # pinned commit / threshold: a different setting must not reuse cached results
    if tag:
        model_id += "|" + tag
    results = []
    for i in range(0, len(chunks), batch_size):
        if cancelled and cancelled():
            raise JobCancelled()
        batch = chunks[i:i + batch_size]
        keys = [result_cache.make_key("ner", model_id, lang, c) for _, c in batch]
        cached = [result_cache.get_json(k) for k in keys]
        todo = [n for n, hit in enumerate(cached) if hit is None]
        if todo:
            import torch
            with _ner_lock, torch.inference_mode():
                outputs = nlp([batch[n][1] for n in todo], batch_size=batch_size, **extra)
            for n, entities in zip(todo, outputs):
                cached[n] = _clean_entities(batch[n][1], entities, 0, snap=lang not in NO_SPACE_LANGS)   # offsets relative to the chunk: reusable
                result_cache.put_json(keys[n], cached[n])
        for (offset, _), entities in zip(batch, cached):
            results.extend({**e, "start": e["start"] + offset, "end": e["end"] + offset} for e in entities)
        if progress:
            progress(min(i + batch_size, len(chunks)), len(chunks))
    return results

# -------------------------------------------------------
# Language detection
# -------------------------------------------------------
def normalize_lang(code: str) -> str:
    """langdetect returns e.g. 'zh-cn' / 'zh-tw'; the app and translators use the base code."""
    return (code or "").strip().lower().split("-")[0].split("_")[0]

DEVANAGARI_LANGS = {"hi", "mr", "ne"}         # the Devanagari languages langdetect knows

SHORT_TEXT_WORDS = 8

def _short_plain_latin(text: str) -> bool:
    """Fewer than SHORT_TEXT_WORDS words, and every letter is a-z: too little for langdetect, and nothing in it rules out English."""
    letters = [ch for ch in text if ch.isalpha()]
    return bool(letters) and all(ch.isascii() for ch in letters) and len(text.split()) < SHORT_TEXT_WORDS

def detect_language(text: str) -> Optional[str]:
    """Return the detected base language code, or None if detection fails.

    Hindi typed in English letters ("Rahul kal Mumbai ja raha hai") is reported as "hi": langdetect has no profile for it (it said Indonesian, Swahili or English),
    while the Hindi NER model reads it well (strict F1 0.94 on 125 test sentences against 0.71 for the old multilingual model; evaluation/RESULTS.md).

    Indian scripts are decided by the script first (script_lang.py): Odia, Punjabi, Gujarati, Tamil, Telugu, Kannada and Malayalam each have their
    own script, Bengali script is Bengali or Assamese (Assamese letters), and Devanagari goes to langdetect (Hindi / Marathi / Nepali) with Hindi as
    the fallback. Before this, Odia made langdetect fail, so Odia text was treated as English.

    langdetect often gives short English text a language that the offline translator does not have (EWT test set: 41% of 1-2 word sentences, 32% of 3-4,
    13% of 5-7, 7% of 8-11, 0.5% of 12 or more), so short text in plain a-z letters then counts as English. Other text keeps its language: Italian,
    Portuguese, Dutch, Korean, ... have the multilingual NER model, and Azure translates them.
    """
    if hinglish.is_romanized_hindi(text):
        return "hi"
    script = script_lang.script_language(text)
    if script and script != "deva":
        return script
    try:
        from langdetect import detect
        lang = normalize_lang(detect(text))
    except Exception:
        lang = None
    if script == "deva" and lang not in DEVANAGARI_LANGS:
        return "hi"                                 # Devanagari text that langdetect could not place (or placed outside Devanagari languages)
    if lang and lang not in local_translator.SUPPORTED_LANGS and _short_plain_latin(text):
        return "en"
    return lang

# -------------------------------------------------------
# Response builder
# -------------------------------------------------------
# List views clip very long (document-sized) text/entities so 100 rows don't ship megabytes.
LIST_TEXT_CHARS   = 20000
LIST_MAX_ENTITIES = 200

def _build_response(row: AnnotationDB, mongo_doc, clip: bool = False) -> AnnotationResponse:
    tags      = mongo_doc["ner_tags"] if mongo_doc and mongo_doc.get("ner_tags") else None
    original  = row.original_text or ""
    translated = row.translated_text
    truncated = False
    if clip:
        if len(original) > LIST_TEXT_CHARS:
            original, truncated = original[:LIST_TEXT_CHARS] + " …", True
        if translated and len(translated) > LIST_TEXT_CHARS:
            translated, truncated = translated[:LIST_TEXT_CHARS] + " …", True
        if tags and len(tags) > LIST_MAX_ENTITIES:
            tags, truncated = tags[:LIST_MAX_ENTITIES], True
    return AnnotationResponse(
        id              = row.id,
        original_text   = original,
        translated_text = translated,
        ner_tags        = json.dumps(tags) if tags else None,
        sentiment       = _sentiment_json(mongo_doc),
        source_lang     = row.source_lang or "en",
        target_lang     = row.target_lang or "fr",
        source_name     = row.source_name,
        truncated       = truncated,
        review_status   = getattr(row, "review_status", None) or "pending",
        review_notes    = getattr(row, "review_notes", None),
        reviewed_by     = getattr(row, "reviewed_by", None),
        reviewed_at     = getattr(row, "reviewed_at", None),
        checked_percent = mongo_doc.get("checked_percent") if mongo_doc else None,
    )

# ── structure and "checked" progress of a saved text (line / row / column correction) ──
# A document keeps its layout (doc_extract: PDF pages or spreadsheet cells) as compact JSON next to its entities, and the
# parts a person marked as checked as merged [start, end] character ranges. Units (lines, sentences, rows, cells) are
# worked out by the frontend from the text and the layout, so a range checked as a row also counts in column mode.
MAX_CHECKED_SPANS = 200_000
HEAVY_FIELDS = {"layout_json": 0, "checked": 0}     # left out of reads that only need the entities


def _merge_spans(spans) -> list:
    out: list = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def _valid_checked(raw: list, text_len: int) -> list:
    if len(raw) > MAX_CHECKED_SPANS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_CHECKED_SPANS:,} checked ranges.")
    for span in raw:
        if len(span) != 2 or not 0 <= span[0] < span[1] <= text_len:
            raise HTTPException(status_code=400, detail="Each checked range must be [start, end] inside the text.")
    return _merge_spans([list(s) for s in raw])


def _checked_percent(text: str, spans: list) -> int:
    """Share of the visible characters (not spaces or line breaks) inside the checked ranges, 0-100."""
    total = sum(1 for ch in text if not ch.isspace())
    if not total:
        return 0
    done = sum(1 for s, e in spans for ch in text[s:e] if not ch.isspace())
    return min(100, int(100 * done / total))


def _mongo_changes(row, update) -> dict:
    """The Mongo update for an edit of a saved annotation (PUT or PATCH). New entities replace the old ones; a changed text drops
    the layout, the checked ranges and the sentiment (their places belonged to the old text) unless a new sentiment is sent; checked ranges
    (PUT only) are validated and merged."""
    changes: dict = {"$set": {}, "$unset": {}}
    if update.ner_tags is not None:
        changes["$set"]["ner_tags"] = _parse_ner_tags(update.ner_tags)
    final_text = update.original_text if update.original_text is not None else (row.original_text or "")
    if final_text != (row.original_text or ""):
        changes["$unset"] = {"layout_json": "", "checked": "", "checked_percent": "", "sentiment": ""}   # sentiment offsets belong to the old text
    if getattr(update, "sentiment", None) is not None:      # a new (or corrected) sentiment; "" or "null" removes it
        value = _parse_sentiment(update.sentiment, final_text)
        if value:
            changes["$set"]["sentiment"] = value
            changes["$unset"].pop("sentiment", None)
        else:
            changes["$unset"]["sentiment"] = ""
    checked = getattr(update, "checked", None)
    if checked is not None:
        spans = _valid_checked(checked, len(final_text))
        changes["$set"].update({"checked": spans, "checked_percent": _checked_percent(final_text, spans)})
        changes["$unset"].pop("checked", None)
        changes["$unset"].pop("checked_percent", None)
    return {k: v for k, v in changes.items() if v}


def _store_annotation(db: Session, user_id: int, original: str, translated: Optional[str], ner_tags: list,
                      src: str, tgt: str, source_name: Optional[str] = None, mongo_text: bool = True, layout: Optional[dict] = None,
                      sentiment_result: Optional[dict] = None):
    """Write the SQL row and its Mongo NER doc so that both exist or neither does."""
    row = AnnotationDB(
        user_id=user_id, original_text=original, translated_text=translated,
        source_lang=src or "en", target_lang=tgt or "fr", source_name=source_name,
    )
    db.add(row)
    db.flush()                       # assigns row.id without committing
    mongo_doc = {"annotation_id": row.id, "user_id": user_id, "ner_tags": ner_tags}
    if sentiment_result:
        mongo_doc["sentiment"] = sentiment_result
    if mongo_text:
        mongo_doc["original_text"] = original
    if layout:
        mongo_doc["layout_json"] = json.dumps(layout, separators=(",", ":"))
    try:
        ner_collection.insert_one(mongo_doc)
    except PyMongoError as e:
        db.rollback()
        logger.error(f"MongoDB write failed, annotation not saved: {e}")
        raise HTTPException(status_code=503, detail="NER store unavailable; annotation not saved.")
    try:
        db.commit()
    except Exception:
        db.rollback()
        ner_collection.delete_one({"annotation_id": mongo_doc["annotation_id"]})
        raise
    db.refresh(row)
    return row, mongo_doc

def _mongo_docs(ids: List[int]) -> dict:
    """Fetch NER docs for many annotations in one query (avoids N+1)."""
    if not ids:
        return {}
    try:
        return {d["annotation_id"]: d for d in ner_collection.find({"annotation_id": {"$in": ids}}, HEAVY_FIELDS)}
    except PyMongoError as e:
        logger.error(f"MongoDB read failed: {e}")
        raise HTTPException(status_code=503, detail="NER store unavailable.")

def _sentiment_json(mongo_doc) -> Optional[str]:
    value = mongo_doc.get("sentiment") if mongo_doc else None
    return json.dumps(value, ensure_ascii=False) if value else None

def _parse_sentiment(raw: Optional[str], text: Optional[str]) -> Optional[dict]:
    """A sentiment result sent by the client, checked; None for empty / "null". Sentence offsets must lie inside the text."""
    if raw is None or not str(raw).strip() or str(raw).strip() == "null":
        return None
    try:
        clean = sentiment.validate_stored(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if text is not None and any(s["end"] > len(text) for s in clean["sentences"]):
        raise HTTPException(status_code=400, detail="A sentiment sentence lies outside the text.")
    return clean

def _parse_ner_tags(raw: Optional[str]) -> list:
    if not raw:
        return []
    try:
        tags = json.loads(raw)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="ner_tags must be valid JSON.")
    if isinstance(tags, dict):
        tags = [tags]
    if not isinstance(tags, list):
        raise HTTPException(status_code=400, detail="ner_tags must be a JSON list.")
    return tags

# =======================================================
# ROUTES
# =======================================================

@app.get("/")
def read_root():
    return {"message": "Backend is running!", "auth": "JWT enabled", "history": "per-user"}

@app.get("/api/languages")
def list_languages():
    """Quality status (stable / beta / experimental / blocked) of each Indian language's entity recognition, generated from the evaluation results
    by evaluation/make_language_status.py. Public: it describes the service, not a user's data."""
    table = language_status.load()
    languages = []
    for lang in table.get("languages", []):
        code = lang["code"]
        languages.append({**lang, "offline_translation": bool(local_translator.supports("en", code) and local_translator.supports(code, "en"))})
    return {**table, "languages": languages, "azure_configured": bool(_azure_ready())}

@app.get("/health/models")
def health_models():
    """Which models are loaded in memory right now, and the result of the startup preload."""
    return {"preload": MODEL_STATUS, "disk": disk_status(),
            "ner_loaded": list(_ner_pipelines),               # least recently used first
            "ner_max_models": _ner_max_models(),
            "ner_routes": _NER_REGISTRY.describe(INDIC_NER_LANGS),   # which model each language uses (from ner_models.json + settings)
            "ner_onnx": {k: "/".join(v) for k, v in _ner_onnx_used.items() if k in _ner_pipelines},   # loaded models that run from an ONNX build
            "ner_fallbacks": dict(_ner_fallbacks),                   # primary -> fallback, only while a primary could not be loaded
            "sentiment_loaded": sentiment.loaded(),
            "sentiment_routes": _sentiment_route(),
            "translation_loaded": local_translator.loaded_engines(),
            "llm": llm_provider.status()}                            # which LLMs have a key (never the key itself)

def _sentiment_route() -> dict:
    """Which sentiment model each route uses (sentiment_models.json + SENTIMENT_MODEL)."""
    try:
        reg = sentiment.registry()
        return {lang: sentiment.model_for(lang if lang != "*" else None, reg)["name"] for lang in reg.get("routes", {})}
    except Exception as e:
        return {"error": f"not configured: {e}"}

# ── Auth ────────────────────────────────────────────────

@app.post("/api/auth/register", response_model=UserOut, status_code=201)
def register_user(user: UserRegister, db: Session = Depends(get_db)):
    username = user.username.strip()
    email    = user.email.strip().lower()
    # plain-string 400s (not pydantic's 422 list) so the UI can show them directly
    if not _USERNAME_RE.match(username):
        raise HTTPException(status_code=400, detail="Username must be 3-30 characters: letters, numbers, . _ -")
    if len(email) > 254 or not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address")
    if len(user.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    if len(user.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password is too long (max 72 bytes)")
    kind = (user.account_type or "normal").strip().lower()
    if kind not in ("normal", "rented"):
        raise HTTPException(status_code=400, detail="Choose a normal account or a rented ID.")
    days = user.rental_days if user.rental_days is not None else 30
    if kind == "rented" and not 1 <= days <= 3650:
        raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days.")
    if user.rental_note and len(user.rental_note) > 500:
        raise HTTPException(status_code=400, detail="The note can have at most 500 characters.")
    existing = db.query(UserDB).filter(
        (func.lower(UserDB.username) == username.lower()) | (func.lower(UserDB.email) == email)
    ).first()
    if existing or _reserved_for_admin(username, email):       # same message, so it does not reveal who the admin is
        raise HTTPException(status_code=400, detail="Username or email already registered")
    new_user = UserDB(
        username        = username,
        email           = email,
        hashed_password = get_password_hash(user.password),
        role            = "user",
        is_active       = True,
        is_rented       = False,
        rent_status     = "none",
        access_policy   = access_policy.NO_ACCESS,             # a rented ID: nothing works until the admin approves it
        access_extras   = "[]",
        signup_type     = kind,
        created_at      = datetime.now(timezone.utc).isoformat(),
    )
    if kind == "normal":                                       # a normal account works at once (see _open_registration)
        policy, extras = _open_registration()
        new_user.access_policy, new_user.access_extras = policy, access_policy.dump_extras(extras)
    db.add(new_user)
    try:
        db.flush()
        if kind == "rented":                                   # the request the admin approves, with days, limits and a policy
            db.add(RentalRequestDB(user_id=new_user.id, requested_days=days, plan_name=f"{days} Days", offered_amount=0.0,
                                   note=(user.rental_note or "").strip() or None, status="pending",
                                   created_at=datetime.now(timezone.utc).isoformat()))
        db.commit()
    except IntegrityError:      # lost a race with a concurrent registration
        db.rollback()
        raise HTTPException(status_code=400, detail="Username or email already registered")
    db.refresh(new_user)
    out = _user_to_out(new_user)
    _log_activity(out["id"], out["username"], "register", details=kind)
    return out

@app.post("/api/auth/login", response_model=Token)
def login_user(user: UserLogin, request: Request, db: Session = Depends(get_db)):
    address = _client_address(request)
    account_key, address_key = ("login", address, user.username.strip().lower()), ("login-ip", address)
    wait = _failures_wait([(account_key, LOGIN_MAX_FAILURES), (address_key, LOGIN_MAX_FAILURES_PER_IP)])
    if wait:                                        # refused before the password is checked, also a correct one: guessing must stop
        _too_many_failures(wait)
    db_user = db.query(UserDB).filter(UserDB.username == user.username).first()
    if not db_user or not verify_password(user.password, db_user.hashed_password):
        _record_failure(account_key, address_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _clear_failures(account_key)
    if db_user.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has been disabled by an administrator.",
        )
    # Accounts that are waiting, expired, suspended or revoked may log in, but only to see their status (see require_permission)
    if not _is_admin(db_user):
        _sync_user_rental_expiry(db_user, db)
    token = create_access_token({"sub": db_user.username, "acc": _account_fingerprint(db_user.hashed_password),
                                 "ver": int(db_user.session_version or 0)})
    db_user.last_login_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    db.commit()
    _log_activity(db_user.id, db_user.username, "login")
    return {"access_token": token, "token_type": "bearer"}

@app.get("/api/auth/me", response_model=UserOut)
def get_me(current_user: UserDB = Depends(get_current_user)):
    return _user_to_out(current_user)

# ── Language Detection ───────────────────────────────────

@app.post("/api/detect-language")
def detect_lang(req: TextRequest, current_user: UserDB = Depends(require_permission("ner.run", "translate.run", any_of=True))):
    # detected_language is null when detection fails; the client decides on a fallback
    lang = detect_language(req.text)
    return {"detected_language": lang, "romanized": lang == "hi" and hinglish.is_romanized_hindi(req.text)}

# ── NER ─────────────────────────────────────────────────

@app.post("/api/ner")
def perform_ner(req: TextRequest, current_user: UserDB = Depends(require_permission("ner.run"))):
    t_start = time.perf_counter()
    user_id, username, chars = current_user.id, current_user.username, len(req.text)
    charged = started = ok = False
    lang = None
    try:
        _check_length(req.text)
        charged = _reserve_usage(current_user, 1, chars)
        started = True
        t_detect = 0.0
        if req.lang and req.lang != "auto":
            lang = normalize_lang(req.lang)
        else:
            t_d0 = time.perf_counter()
            lang = detect_language(req.text) or "en"
            t_detect = time.perf_counter() - t_d0

        t_m0 = time.perf_counter()
        nlp = get_ner_pipeline(lang)
        t_model = time.perf_counter() - t_m0

        t_i0 = time.perf_counter()
        entities = run_ner(req.text, lang)
        t_infer = time.perf_counter() - t_i0

        t_total = time.perf_counter() - t_start
        logger.info(
            f"[TIMING] NER completed in {t_total:.3f}s "
            f"(lang_detect: {t_detect:.3f}s, model_get: {t_model:.3f}s, inference: {t_infer:.3f}s) "
            f"lang='{lang}' chars={len(req.text)} entities={len(entities)}"
        )
        ok = True
        return {"entities": entities}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"NER error: {e}")
        raise HTTPException(status_code=500, detail="Entity recognition failed.")
    finally:
        if charged and not ok:
            _refund_usage(user_id, 1, chars)
        if started:
            _log_activity(user_id, username, "ner", ok=ok, source_lang=lang, chars=chars)

# ── Sentiment ───────────────────────────────────────────

@app.post("/api/sentiment")
def perform_sentiment(req: TextRequest, current_user: UserDB = Depends(require_permission("sentiment.run"))):
    """Positive / neutral / negative for the whole text and for each sentence (sentiment.py). Counted like one NER analysis."""
    t_start = time.perf_counter()
    user_id, username, chars = current_user.id, current_user.username, len(req.text)
    charged = started = ok = False
    lang = None
    try:
        _check_length(req.text)
        charged = _reserve_usage(current_user, 1, chars)
        started = True
        lang = normalize_lang(req.lang) if req.lang and req.lang != "auto" else (detect_language(req.text) or "en")
        result = sentiment.analyze(req.text, lang)
        logger.info(f"[TIMING] Sentiment completed in {time.perf_counter() - t_start:.3f}s lang='{lang}' chars={chars} "
                    f"sentences={len(result['sentences'])} overall={result['overall']['label']}")
        ok = True
        return {**result, "lang": lang}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Sentiment error: {type(e).__name__}: {str(e)[:300]}")
        raise HTTPException(status_code=500, detail="Sentiment analysis failed.")
    finally:
        if charged and not ok:
            _refund_usage(user_id, 1, chars)
        if started:
            _log_activity(user_id, username, "sentiment", ok=ok, source_lang=lang, chars=chars)

# ── AI assistance (Gemini / Claude): entities and suggestions for one piece of text ──
# The correction editor sends one line, sentence, row or cell at a time. Who may use it is set by LLM_ASSIST:
#   off      nobody
#   admins   the owner and co-admins (default: on Gemini's free tier the text may be used by Google, so users' texts are not sent)
#   all      every account that may run NER (normal accounts count it in their daily limit, rented IDs in their rental)
LLM_ASSIST_MAX_CHARS = 4000
LLM_DEFAULT_LABELS = ("PER", "ORG", "LOC", "MISC", "DATE")
LLM_NOTICES = {
    "gemini": "The text is sent to Google Gemini. On the free tier Google may use it to improve its products; do not send personal or confidential text.",
    "claude": "The text is sent to Anthropic Claude.",
}


def _llm_assist_mode() -> str:
    mode = os.getenv("LLM_ASSIST", "admins").strip().lower()
    return mode if mode in ("off", "admins", "all") else "off"


def _llm_assist_provider(user: UserDB) -> Optional[str]:
    """The LLM this account may use for assistance, or None."""
    name, mode = llm_provider.first_configured(), _llm_assist_mode()
    if not name or mode == "off" or (mode == "admins" and not _can_use_admin_portal(user)):
        return None
    return name


class LLMTagRequest(BaseModel):
    text: str
    lang: Optional[str] = None
    labels: Optional[List[str]] = None


class LLMReviewRequest(BaseModel):
    text: str
    lang: Optional[str] = None
    entities: List[dict] = []


@app.get("/api/llm/status")
def llm_assist_status(current_user: UserDB = Depends(require_permission("ner.run"))):
    name = _llm_assist_provider(current_user)
    if not name:
        return {"available": False, "reason": "not set up" if not llm_provider.configured() else "not allowed for this account"}
    return {"available": True, "provider": name, "label": llm_provider.LABELS[name], "model": llm_provider.model_name(name),
            "notice": LLM_NOTICES[name], "max_chars": LLM_ASSIST_MAX_CHARS}


def _llm_assist(current_user: UserDB, text: str, lang: Optional[str], action: str, work):
    """Shared checks for the assistance routes: who may, how much text, usage, errors, activity log."""
    name = _llm_assist_provider(current_user)
    if not name:
        raise HTTPException(status_code=403, detail="AI assistance is not available for this account.")
    if not text.strip():
        raise HTTPException(status_code=400, detail="There is no text to send.")
    if len(text) > LLM_ASSIST_MAX_CHARS:
        raise HTTPException(status_code=400, detail=f"Send at most {LLM_ASSIST_MAX_CHARS:,} characters at a time (one line, sentence or row).")
    user_id, username, chars = current_user.id, current_user.username, len(text)
    code = normalize_lang(lang) if lang and lang != "auto" else (detect_language(text) or "en")
    charged = _reserve_usage(current_user, 1, chars)
    ok = False
    try:
        result = work(name, code)
        ok = True
        return {**result, "provider": name, "model": llm_provider.model_name(name)}
    except llm_provider.LLMRateLimited:
        raise HTTPException(status_code=429, detail=f"{llm_provider.LABELS[name]} limit reached (on the free tier: requests per minute or per day). Try again later.")
    except llm_provider.LLMAuthError:
        logger.error(f"LLM assist: {name} refused the key")
        raise HTTPException(status_code=503, detail="AI assistance is not available right now (the server's key was refused).")
    except llm_provider.LLMRefused:
        raise HTTPException(status_code=422, detail=f"{llm_provider.LABELS[name]} declined this text.")
    except llm_provider.LLMError as e:
        logger.warning(f"LLM assist failed: {str(e)[:160]}")
        raise HTTPException(status_code=502, detail=f"{llm_provider.LABELS[name]} did not answer properly. Try again.")
    finally:
        if charged and not ok:
            _refund_usage(user_id, 1, chars)
        _log_activity(user_id, username, action, ok=ok, source_lang=code, chars=chars, details=name)


@app.post("/api/llm/ner")
def llm_assist_ner(req: LLMTagRequest, current_user: UserDB = Depends(require_permission("ner.run"))):
    labels = [l for l in (req.labels or LLM_DEFAULT_LABELS) if l in llm_provider.ENTITY_TYPES] or list(LLM_DEFAULT_LABELS)
    return _llm_assist(current_user, req.text, req.lang, "llm.ner",
                       lambda name, code: {"entities": llm_provider.ner(req.text, code, provider=name, labels=labels)})


@app.post("/api/llm/review")
def llm_assist_review(req: LLMReviewRequest, current_user: UserDB = Depends(require_permission("ner.run"))):
    if len(req.entities) > 500:
        raise HTTPException(status_code=400, detail="Too many entities.")
    return _llm_assist(current_user, req.text, req.lang, "llm.review",
                       lambda name, code: {"suggestions": llm_provider.review(req.text, req.entities, code, provider=name)})

# ── Translation ──────────────────────────────────────────
# A user may choose the engine (the picker next to Translate). The chosen engine is tried first and the others stay as fallback,
# so a busy or failing engine never stops the translation. Gemini and Claude send the text to an outside company, so who may
# choose them follows the same rule as AI assistance (LLM_ASSIST: off / admins / all).

def _engine_set_up(name: str) -> bool:
    """True when the server can use this engine at all (a key is set or the models are installed); a short outage does not count."""
    if name == "azure":
        return azure_translator.is_configured()
    if name == "local":
        return local_translator.is_available()
    if name in llm_provider.KNOWN:
        return llm_provider.is_configured(name)
    return name in _provider_order()              # google / mymemory need no key: offered only when the admin listed them


def _may_choose_engine(user: UserDB, name: str) -> bool:
    if name not in llm_provider.KNOWN:
        return True
    mode = _llm_assist_mode()
    return mode == "all" or (mode == "admins" and _can_use_admin_portal(user))


def _engine_choices(user: UserDB) -> List[str]:
    """Engines this account may choose: the automatic order first, then the other known engines that are set up."""
    names = list(dict.fromkeys(_provider_order() + list(KNOWN_PROVIDERS)))
    return [n for n in names if _engine_set_up(n) and _may_choose_engine(user, n)]


def _chosen_engine(user: UserDB, engine: Optional[str]) -> Optional[str]:
    """Check a requested engine. None or "auto" = the server's order (TRANSLATION_PROVIDERS)."""
    name = (engine or "").strip().lower()
    if name in ("", "auto"):
        return None
    if name not in KNOWN_PROVIDERS or not _engine_set_up(name):
        raise HTTPException(status_code=400, detail=f"The translation engine '{name[:20]}' is not set up on this server. Choose Automatic or another engine.")
    if not _may_choose_engine(user, name):
        raise HTTPException(status_code=403, detail=f"Your account may not choose {PROVIDER_LABELS[name]}. Ask the admin, or choose Automatic.")
    return name


def _fallback_note(engine: Optional[str], used: List[str]) -> Optional[str]:
    """When the chosen engine did not do (all of) the work, say so: the "Translated with" line must never claim it did."""
    if not engine or not used or used == [engine]:
        return None
    if engine not in used:
        return f"{PROVIDER_LABELS[engine]} could not translate this text (not available or busy), so the next engine was used."
    return f"{PROVIDER_LABELS[engine]} could not translate every part, so the next engine did the rest."


@app.get("/api/translation-engines")
def translation_engines(current_user: UserDB = Depends(require_permission("translate.run"))):
    """What the engine picker offers this account. "automatic" is the server's own order (what Automatic tries)."""
    return {"automatic": [PROVIDER_LABELS[n] for n in _provider_order() if _engine_set_up(n)],
            "engines": [{"name": n, "label": PROVIDER_LABELS[n], "notice": LLM_NOTICES.get(n)} for n in _engine_choices(current_user)]}


@app.post("/api/translate")
def translate(req: TranslationRequest, current_user: UserDB = Depends(require_permission("translate.run"))):
    t_start = time.perf_counter()
    user_id, username, chars = current_user.id, current_user.username, len(req.text)
    charged = started = ok = translated_something = False
    src_norm = tgt_norm = None
    try:
        _check_length(req.text)
        engine = _chosen_engine(current_user, req.engine)
        charged = _reserve_usage(current_user, 1, chars)
        started = True
        t_detect = 0.0
        if req.source_lang and req.source_lang != "auto":
            src = req.source_lang
        else:
            t_d0 = time.perf_counter()
            src = detect_language(req.text) or "en"
            t_detect = time.perf_counter() - t_d0

        src_norm = normalize_lang(src)
        tgt_norm = normalize_lang(req.target_lang)
        used: list = []
        t_i0 = time.perf_counter()
        translated = perform_translation(src_norm, tgt_norm, req.text, used, engine)
        t_infer = time.perf_counter() - t_i0
        t_total = time.perf_counter() - t_start

        provider_name = ", ".join(PROVIDER_LABELS.get(n, n) for n in used) if used else "unknown"
        logger.info(
            f"[TIMING] Translation completed in {t_total:.3f}s "
            f"(lang_detect: {t_detect:.3f}s, inference: {t_infer:.3f}s) "
            f"{src_norm}->{tgt_norm} chars={len(req.text)} via {provider_name}"
        )
        ok = True
        translated_something = bool(used)               # nothing is translated (or counted) when both languages are the same
        return {"translated_text": translated, "provider": provider_name, "engine": engine or "auto",
                "fallback_note": _fallback_note(engine, used)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Translation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if charged and not translated_something:
            _refund_usage(user_id, 1, chars)
        if started:
            _log_activity(user_id, username, "translate", ok=ok, source_lang=src_norm, target_lang=tgt_norm, chars=chars)

# ── Annotations (per-user) ───────────────────────────────

@app.post("/api/annotations", response_model=AnnotationResponse, status_code=201)
def save_annotation(
    annotation: AnnotationCreate,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.save")),
):
    ner_tags = _parse_ner_tags(annotation.ner_tags)   # validate before touching any DB
    sentiment_result = _parse_sentiment(annotation.sentiment, annotation.original_text)
    user_id, username = current_user.id, current_user.username
    taken = _reserve_save(current_user)
    try:
        row, mongo_doc = _store_annotation(
            db, user_id, annotation.original_text, annotation.translated_text, ner_tags,
            annotation.source_lang or "en", annotation.target_lang or "fr", annotation.source_name,
            sentiment_result=sentiment_result,
        )
    except Exception:
        if taken:
            _refund_save(user_id)
        raise
    out = _build_response(row, mongo_doc)
    _log_activity(user_id, username, "annotation.save", source_lang=row.source_lang, target_lang=row.target_lang,
                  chars=len(annotation.original_text or ""), ref_id=row.id)
    return out

@app.get("/api/annotations", response_model=List[AnnotationResponse])
def get_annotations(
    skip: int = 0, limit: int = 100,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.view")),
):
    rows = (
        db.query(AnnotationDB)
        .filter(AnnotationDB.user_id == current_user.id)
        .order_by(AnnotationDB.id.desc())
        .offset(skip).limit(limit)
        .all()
    )
    docs = _mongo_docs([r.id for r in rows])
    return [_build_response(r, docs.get(r.id), clip=True) for r in rows]

@app.get("/api/annotations/{annotation_id}", response_model=AnnotationResponse)
def get_annotation(
    annotation_id: int,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.view")),
):
    row = db.query(AnnotationDB).filter(
        AnnotationDB.id == annotation_id,
        AnnotationDB.user_id == current_user.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Annotation not found")
    return _build_response(row, ner_collection.find_one({"annotation_id": annotation_id}, HEAVY_FIELDS))

@app.get("/api/annotations/{annotation_id}/structure")
def get_annotation_structure(
    annotation_id: int,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.view")),
):
    """The layout of a saved document (pages of a PDF, cells of a spreadsheet; null for typed text and older entries) and the
    ranges the person marked as checked. The text and the entities come from GET /api/annotations/{id}."""
    row = db.query(AnnotationDB).filter(AnnotationDB.id == annotation_id, AnnotationDB.user_id == current_user.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Annotation not found")
    try:
        doc = ner_collection.find_one({"annotation_id": annotation_id}, {"layout_json": 1, "checked": 1, "checked_percent": 1})
    except PyMongoError as e:
        logger.error(f"MongoDB read failed ({type(e).__name__})")
        raise HTTPException(status_code=503, detail="NER store unavailable.")
    layout = None
    if doc and doc.get("layout_json"):
        try:
            layout = json.loads(doc["layout_json"])
        except ValueError:
            logger.warning(f"Annotation {annotation_id}: unreadable layout ignored")
    return {"layout": layout, "checked": (doc or {}).get("checked") or [], "checked_percent": (doc or {}).get("checked_percent")}

@app.put("/api/annotations/{annotation_id}", response_model=AnnotationResponse)
def update_annotation(
    annotation_id: int,
    update: AnnotationUpdate,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.edit")),
):
    row = db.query(AnnotationDB).filter(
        AnnotationDB.id == annotation_id,
        AnnotationDB.user_id == current_user.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Annotation not found")
    changes = _mongo_changes(row, update)                # validates before anything changes
    if update.original_text   is not None: row.original_text   = update.original_text
    if update.translated_text is not None: row.translated_text = update.translated_text
    if update.source_lang     is not None: row.source_lang     = update.source_lang
    if update.target_lang     is not None: row.target_lang     = update.target_lang
    if changes:
        try:
            ner_collection.update_one({"annotation_id": annotation_id}, changes, upsert=True)
        except PyMongoError as e:
            db.rollback()
            logger.error(f"MongoDB update failed: {e}")
            raise HTTPException(status_code=503, detail="NER store unavailable; nothing was updated.")
    db.commit()
    db.refresh(row)
    _log_activity(current_user.id, current_user.username, "annotation.edit", ref_id=annotation_id)
    return _build_response(row, ner_collection.find_one({"annotation_id": annotation_id}))

@app.delete("/api/annotations/{annotation_id}")
def delete_annotation(
    annotation_id: int,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.edit")),
):
    row = db.query(AnnotationDB).filter(
        AnnotationDB.id == annotation_id,
        AnnotationDB.user_id == current_user.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Annotation not found")
    db.delete(row)
    db.commit()
    try:
        ner_collection.delete_one({"annotation_id": annotation_id})
    except PyMongoError as e:
        logger.warning(f"Orphaned NER doc for annotation {annotation_id}: {e}")
    _log_activity(current_user.id, current_user.username, "annotation.delete", ref_id=annotation_id)
    return {"message": f"Annotation {annotation_id} deleted"}

@app.get("/api/export")
def export_annotations(
    format: Optional[str] = None,
    annotation_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("export.use")),
):
    query = db.query(AnnotationDB).filter(
        AnnotationDB.user_id == current_user.id
    )
    if annotation_id is not None:
        query = query.filter(AnnotationDB.id == annotation_id)
    rows = query.order_by(AnnotationDB.id).all()
    docs   = _mongo_docs([r.id for r in rows])
    result = []
    for row in rows:
        mongo_doc = docs.get(row.id)
        result.append({
            "id":              row.id,
            "original_text":   row.original_text,
            "translated_text": row.translated_text,
            "source_lang":     row.source_lang,
            "target_lang":     row.target_lang,
            "source_name":     row.source_name,
            "ner_tags":        mongo_doc["ner_tags"] if mongo_doc and mongo_doc.get("ner_tags") else [],
            "sentiment":       mongo_doc.get("sentiment") if mongo_doc else None,
        })

    fmt = (format or "").lower().strip()
    if fmt in ("", "conll", "bio", "conll_bio", "conll-bio", "jsonl"):
        _log_activity(current_user.id, current_user.username, "export", ref_id=annotation_id,
                      chars=sum(len(r["original_text"] or "") + len(r["translated_text"] or "") for r in result))
    if not fmt:
        return result

    if fmt in ("conll", "bio", "conll_bio", "conll-bio"):
        content = training_export.export_conll(result)
        return PlainTextResponse(
            content=content,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=annotations.conll"}
        )
    elif fmt == "jsonl":
        content = training_export.export_jsonl(result)
        return PlainTextResponse(
            content=content,
            media_type="application/x-ndjson; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=annotations.jsonl"}
        )
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported export format '{format}'. Supported formats: conll, jsonl (or omit for raw JSON list)."
        )


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


@app.post("/api/auth/change-password", response_model=Token)
def change_own_password(body: PasswordChange, db: Session = Depends(get_db), current_user: UserDB = Depends(get_current_user)):
    """Every account, also one that waits for approval, may change its own password. Every other login of the account ends (the
    new password changes the token fingerprint, and the session number goes up); the caller gets a new token and stays logged in."""
    key = ("password", current_user.id)
    wait = _failures_wait([(key, LOGIN_MAX_FAILURES)])
    if wait:
        _too_many_failures(wait, "wrong current passwords")
    if not verify_password(body.current_password, current_user.hashed_password):
        _record_failure(key)
        raise HTTPException(status_code=400, detail="Your current password is not correct.")
    _clear_failures(key)
    if len(body.new_password) < 8 or len(body.new_password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="The new password must be 8-72 bytes.")
    if verify_password(body.new_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Choose a new password that is different from the current one.")
    current_user.hashed_password = get_password_hash(body.new_password)
    current_user.session_version = int(current_user.session_version or 0) + 1
    db.commit()
    db.refresh(current_user)
    _log_activity(current_user.id, current_user.username, "password_change")
    token = create_access_token({"sub": current_user.username, "acc": _account_fingerprint(current_user.hashed_password),
                                 "ver": int(current_user.session_version or 0)})
    return {"access_token": token, "token_type": "bearer"}


# =======================================================
# REVIEW / HUMAN VERIFICATION endpoints
# =======================================================

class ReviewUpdate(BaseModel):
    review_status: str          # "approved" | "rejected" | "pending"
    review_notes:  Optional[str] = None

class AnnotationPatch(BaseModel):
    original_text:   Optional[str] = None
    translated_text: Optional[str] = None
    ner_tags:        Optional[str] = None
    sentiment:       Optional[str] = None      # "" or "null" removes it
    source_lang:     Optional[str] = None       # patch_annotation reads these two; without them every edit failed
    target_lang:     Optional[str] = None
    checked:         Optional[List[List[int]]] = None   # as in PUT: the parts of the text marked as checked

def _build_review_response(row: AnnotationDB, mongo_doc) -> dict:
    tags = mongo_doc["ner_tags"] if mongo_doc and mongo_doc.get("ner_tags") else []
    return {
        "id":             row.id,
        "original_text":  (row.original_text or "")[:LIST_TEXT_CHARS],
        "translated_text": row.translated_text,
        "source_lang":    row.source_lang or "en",
        "target_lang":    row.target_lang or "fr",
        "source_name":    row.source_name,
        "ner_tags":       json.dumps(tags[:LIST_MAX_ENTITIES]) if tags else None,
        "sentiment":      _sentiment_json(mongo_doc),
        "review_status":  getattr(row, "review_status", None) or "pending",
        "review_notes":   getattr(row, "review_notes", None),
        "reviewed_by":    getattr(row, "reviewed_by", None),
        "reviewed_at":    getattr(row, "reviewed_at", None),
        "checked_percent": mongo_doc.get("checked_percent") if mongo_doc else None,
    }

@app.get("/api/review")
def get_review_queue(
    page: int = 1,
    limit: int = 20,
    status: str = "all",
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.edit")),
):
    """List annotations for human review. status=all|pending|approved|rejected"""
    limit = max(1, min(limit, 100))
    page  = max(1, page)
    query = db.query(AnnotationDB).filter(AnnotationDB.user_id == current_user.id)
    if status in ("pending", "approved", "rejected"):
        query = query.filter(AnnotationDB.review_status == status)
    total = query.count()
    rows  = query.order_by(AnnotationDB.id.desc()).offset((page - 1) * limit).limit(limit).all()
    docs  = _mongo_docs([r.id for r in rows])
    return {
        "total": total,
        "page":  page,
        "limit": limit,
        "pages": max(1, (total + limit - 1) // limit),
        "items": [_build_review_response(r, docs.get(r.id)) for r in rows],
    }

@app.patch("/api/annotations/{annotation_id}/review")
def review_annotation(
    annotation_id: int,
    update: ReviewUpdate,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.edit")),
):
    """Approve, reject or reset an annotation's review status."""
    if update.review_status not in ("pending", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="review_status must be pending, approved, or rejected")
    row = db.query(AnnotationDB).filter(
        AnnotationDB.id == annotation_id,
        AnnotationDB.user_id == current_user.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Annotation not found")
    row.review_status = update.review_status
    row.review_notes  = update.review_notes
    row.reviewed_by   = current_user.username
    row.reviewed_at   = datetime.now(timezone.utc).isoformat()
    db.commit()
    db.refresh(row)
    _log_activity(current_user.id, current_user.username, "annotation.review", ref_id=annotation_id)
    mongo_doc = ner_collection.find_one({"annotation_id": annotation_id})
    return _build_review_response(row, mongo_doc)

@app.patch("/api/annotations/{annotation_id}")
def patch_annotation(
    annotation_id: int,
    update: AnnotationPatch,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(require_permission("annotations.edit")),
):
    """Edit original text, translation, or NER tags of a saved annotation."""
    row = db.query(AnnotationDB).filter(
        AnnotationDB.id == annotation_id,
        AnnotationDB.user_id == current_user.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Annotation not found")
    changes = _mongo_changes(row, update)                # validates before anything changes
    if update.original_text   is not None: row.original_text   = update.original_text
    if update.translated_text is not None: row.translated_text = update.translated_text
    if update.source_lang     is not None: row.source_lang     = update.source_lang
    if update.target_lang     is not None: row.target_lang     = update.target_lang
    if changes:
        try:
            ner_collection.update_one({"annotation_id": annotation_id}, changes, upsert=True)
        except PyMongoError as e:
            db.rollback()
            logger.error(f"MongoDB update failed: {e}")
            raise HTTPException(status_code=503, detail="NER store unavailable; nothing was updated.")
    # reset review status when content changes
    row.review_status = "pending"
    row.reviewed_by   = None
    row.reviewed_at   = None
    db.commit()
    db.refresh(row)
    _log_activity(current_user.id, current_user.username, "annotation.edit", ref_id=annotation_id)
    mongo_doc = ner_collection.find_one({"annotation_id": annotation_id})
    return _build_review_response(row, mongo_doc)

# =======================================================
# HEALTH endpoint (for load balancers / monitoring)
# =======================================================

@app.get("/api/health")
def api_health():
    """Quick health check — no auth required. Useful for load balancers."""
    with JOBS_LOCK:
        running = sum(1 for j in JOBS.values() if j.get("status") in ("queued", "running"))
    return {"status": "ok", "jobs_running": running}

# =======================================================
# DOCUMENTS: upload -> extract text -> background analyze/translate job
# =======================================================
MAX_DOC_CHARS             = 1_000_000   # ~400 pages of text
DOC_TRANSLATE_CHUNK_CHARS = 4000        # Google accepts up to 5000 chars per request
TRANSLATE_WORKERS         = 4
DOC_PREVIEW_CHARS         = 3000
RESULT_PREVIEW_CHARS      = 20000
MAX_DISPLAY_ENTITIES      = 300
MAX_STORED_ENTITIES       = 50000       # keeps the Mongo document far below its 16 MB limit
DOC_TTL_SECONDS           = 6 * 3600

# Uploaded documents (extracted text + metadata) wait here for their analysis job. DOC_DIR can point to a persistent volume (Docker);
# the default is the system temp folder, which survives a server restart but not always a reboot.
DOC_DIR = Path(os.getenv("DOC_DIR", "").strip() or Path(tempfile.gettempdir()) / "annotationtool_docs")
DOC_DIR.mkdir(parents=True, exist_ok=True)

JOBS: dict = {}                 # job_id -> state; the working copy. Every job is also saved in the "jobs" table (JobDB), so it survives a restart.
JOBS_LOCK = threading.Lock()
_ID_RE = re.compile(r"^[0-9a-f]{32}$")

class DocumentAnalyzeRequest(BaseModel):
    source_lang: str = "auto"
    target_lang: Optional[str] = "fr"
    mode: Optional[str] = "both"  # "ner", "translate", "both"
    engine: Optional[str] = None  # translation engine to try first (see /api/translation-engines); None = automatic

def _purge_old():
    cutoff = time.time() - DOC_TTL_SECONDS
    for f in DOC_DIR.glob("*"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass
    with JOBS_LOCK:
        for jid in [j for j, v in JOBS.items() if v["created"] < cutoff and v["status"] not in ("queued", "running")]:
            del JOBS[jid]
    db = SessionLocal()
    try:
        db.query(JobDB).filter(JobDB.created < cutoff, JobDB.status.notin_(ACTIVE_JOB_STATES)).delete(synchronize_session=False)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning(f"Could not purge old jobs: {e}")
    finally:
        db.close()

# ── job persistence (M6) ─────────────────────────────────────────────────
ACTIVE_JOB_STATES = ("queued", "running")
MAX_JOB_ATTEMPTS = 2                # a job interrupted by a restart is restarted once automatically; after that the user restarts it
JOB_SAVE_INTERVAL = 2.0             # seconds between progress writes (status changes are always written at once)
_JOB_FIELDS = ("id", "user_id", "doc_id", "filename", "source_lang", "target_lang", "mode", "status", "stage", "progress", "error",
               "warnings", "result", "attempts", "created", "charged_analyses", "charged_chars", "shared_file_id",
               "task_assignment_id", "engine")

def _job_access_problem(user_id: int, mode: str, shared_file_id: Optional[int] = None, task_assignment_id: Optional[int] = None) -> Optional[str]:
    """Why this user may not run a document job now, or None. A job runs in the background, long after the request was checked."""
    db = SessionLocal()
    try:
        user = db.get(UserDB, user_id)
        if user is None:
            return "This account no longer exists."
        if shared_file_id is not None:
            access = _shared_access(db, user, shared_file_id)
            if not access or not access["analyze"]:
                return "You can no longer analyse this shared file."
        if task_assignment_id is not None:
            a = db.get(TaskAssignmentDB, task_assignment_id)
            t = db.get(TaskDB, a.task_id) if a else None
            if a is None or a.user_id != user_id or t is None or t.cancelled_at or a.status not in TASK_WORKABLE:
                return "This task can no longer be worked on."
        needed = ["tasks.work" if task_assignment_id is not None else "shared.view" if shared_file_id is not None else "documents.upload",
                  "annotations.save"]
        needed += ["ner.run"] if mode in ("ner", "both") else []
        needed += ["translate.run"] if mode in ("translate", "both") else []
        try:
            _check_permissions(user, *needed)
        except HTTPException as e:
            return str(e.detail)
        return None
    finally:
        db.close()

def _stop_jobs_without_access(user_id: int):
    """Call after the admin changed or removed an account's access: running jobs that are no longer allowed stop."""
    with JOBS_LOCK:
        live = [j for j in JOBS.values() if j["user_id"] == user_id and j["status"] in ACTIVE_JOB_STATES]
    for job in live:
        if _job_access_problem(user_id, job.get("mode") or "both", job.get("shared_file_id"), job.get("task_assignment_id")):
            with JOBS_LOCK:
                job["cancel"] = True

def _settle_job(job: dict, succeeded: int):
    """Keep the rental usage of the parts that succeeded (entities = 1, translation = 1) and give the rest back, once."""
    with JOBS_LOCK:
        analyses, chars = int(job.get("charged_analyses") or 0), int(job.get("charged_chars") or 0)
        if analyses <= succeeded:
            return
        back = analyses - succeeded
        back_chars = chars // analyses * back
        job["charged_analyses"], job["charged_chars"] = succeeded, chars - back_chars
    _refund_usage(job["user_id"], back, back_chars)

def _save_job(job: dict, force: bool = False):
    """Write a job's current state to the jobs table. Progress-only changes are throttled; a failure is logged and never stops the job."""
    now = time.time()
    with JOBS_LOCK:
        if not force and now - job.get("_saved_at", 0.0) < JOB_SAVE_INTERVAL:
            return
        job["_saved_at"] = now
        snap = {k: job.get(k) for k in _JOB_FIELDS}
    db = SessionLocal()
    try:
        row = db.get(JobDB, snap["id"]) or JobDB(id=snap["id"])
        for k, v in snap.items():
            if k == "warnings":
                v = json.dumps(v or [], ensure_ascii=False)
            elif k == "result":
                v = json.dumps(v, ensure_ascii=False) if v is not None else None
            setattr(row, k, v)
        row.updated = now
        db.merge(row)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning(f"Could not save job {snap['id']}: {e}")
    finally:
        db.close()

def _job_from_row(row: JobDB) -> dict:
    return {"id": row.id, "user_id": row.user_id, "doc_id": row.doc_id, "filename": row.filename, "source_lang": row.source_lang,
            "target_lang": row.target_lang, "mode": row.mode or "both", "status": row.status, "stage": row.stage, "progress": row.progress or 0.0,
            "error": row.error, "warnings": json.loads(row.warnings or "[]"), "result": json.loads(row.result) if row.result else None,
            "attempts": row.attempts or 1, "created": row.created or time.time(), "cancel": False,
            "charged_analyses": row.charged_analyses or 0, "charged_chars": row.charged_chars or 0, "shared_file_id": row.shared_file_id,
            "task_assignment_id": row.task_assignment_id, "engine": row.engine}

def recover_jobs() -> dict:
    """At startup: jobs that were queued or running when the server stopped are restarted once from their saved document;
    jobs that cannot be restarted (document expired, or already restarted once) are marked failed with a clear message."""
    db = SessionLocal()
    try:
        rows = db.query(JobDB).filter(JobDB.status.in_(ACTIVE_JOB_STATES)).all()
        jobs = [_job_from_row(r) for r in rows]
    except Exception as e:
        logger.warning(f"Could not read unfinished jobs: {e}")
        return {"restarted": 0, "failed": 0}
    finally:
        db.close()
    restarted = failed = 0
    for job in jobs:
        doc_ok = (DOC_DIR / f"{job['doc_id']}.txt").exists() and (DOC_DIR / f"{job['doc_id']}.json").exists()
        if doc_ok and job["attempts"] < MAX_JOB_ATTEMPTS:
            job.update(status="queued", stage="Restarting after a server restart", progress=0.0, error=None,
                       attempts=job["attempts"] + 1)
            with JOBS_LOCK:
                JOBS[job["id"]] = job
            _save_job(job, force=True)
            threading.Thread(target=_run_document_job, args=(job["id"],), daemon=True, name=f"doc-job-{job['id'][:6]}").start()
            restarted += 1
        else:
            why = "its document has expired" if not doc_ok else "it was already restarted once"
            _settle_job(job, 0)
            job.update(status="error", stage="Failed",
                       error=f"The server restarted while this document was being processed and the job could not be resumed ({why}). "
                             "Please upload the document and run it again.")
            _save_job(job, force=True)
            failed += 1
    if restarted or failed:
        logger.info(f"Unfinished jobs after restart: {restarted} restarted, {failed} marked failed")
    return {"restarted": restarted, "failed": failed}

def _load_doc(doc_id: str, user_id: int):
    """Return (meta, text_path) for a document this user uploaded, else 404."""
    gone = HTTPException(status_code=404, detail="Document not found or expired - please upload it again.")
    if not _ID_RE.match(doc_id):
        raise gone
    meta_path, text_path = DOC_DIR / f"{doc_id}.json", DOC_DIR / f"{doc_id}.txt"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise gone
    if meta.get("user_id") != user_id or not text_path.exists():
        raise gone
    return meta, text_path

@app.post("/api/documents")
def upload_document(file: UploadFile = File(...), current_user: UserDB = Depends(require_permission("documents.upload"))):
    """Receive a file, extract its text and keep it server-side for a later analyze call."""
    _purge_old()
    name = Path(file.filename or "document").name[:200]
    try:
        ext = doc_extract.check_supported(name)
    except doc_extract.ExtractionError as e:
        raise HTTPException(status_code=400, detail=str(e))

    doc_id   = uuid.uuid4().hex
    tmp_path = DOC_DIR / f"upload_{doc_id}{ext}"
    size = 0
    try:
        with open(tmp_path, "wb") as out:                 # stream to disk, never hold the file in memory
            while True:
                buf = file.file.read(1024 * 1024)
                if not buf:
                    break
                size += len(buf)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail=f"File too large (max {MAX_UPLOAD_MB} MB).")
                out.write(buf)
        if size == 0:
            raise HTTPException(status_code=400, detail="The file is empty.")
        try:
            text, info, layout = doc_extract.extract_with_layout(tmp_path, name)
        except doc_extract.ExtractionError as e:
            raise HTTPException(status_code=400, detail=str(e))
    finally:
        # On Windows a virus scanner or a sync tool can hold a just-written file for a moment; a failed delete must not replace the real answer
        # (for example "No text") with a server error. A leftover file is removed by _purge_old() later.
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"Could not delete the temporary upload {tmp_path.name} ({e}); it will be purged later")

    if len(text) > MAX_DOC_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"This document has {len(text):,} characters of text; the limit is {MAX_DOC_CHARS:,}. Please split it.",
        )

    (DOC_DIR / f"{doc_id}.txt").write_text(text, encoding="utf-8")
    meta = {"user_id": current_user.id, "filename": name, "size": size, "chars": len(text), "info": info, "layout": layout}
    (DOC_DIR / f"{doc_id}.json").write_text(json.dumps(meta), encoding="utf-8")
    logger.info(f"Document upload ({size} bytes) -> {len(text)} chars for user {current_user.id}")
    _log_activity(current_user.id, current_user.username, "document.upload", chars=len(text))
    return {
        "doc_id":            doc_id,
        "filename":          name,
        "size":              size,
        "chars":             len(text),
        "words":             len(text.split()),
        "info":              info,
        "preview":           text[:DOC_PREVIEW_CHARS],
        "detected_language": detect_language(text[:5000]),
    }

@app.post("/api/documents/bulk")
async def upload_documents_bulk(
    files: List[UploadFile] = File(...),
    current_user: UserDB = Depends(require_permission("documents.upload")),
):
    """Upload up to 20 files at once. Returns {uploaded: [...], errors: [...]}."""
    MAX_BULK = 20
    user_id, username = current_user.id, current_user.username      # the files are read in other threads; the database session is not shared with them
    if len(files) > MAX_BULK:
        raise HTTPException(status_code=400, detail=f"Too many files (max {MAX_BULK} per request).")
    _purge_old()

    def _process_one(file: UploadFile):
        name = Path(file.filename or "document").name[:200]
        try:
            ext = doc_extract.check_supported(name)
        except doc_extract.ExtractionError as e:
            return None, {"filename": name, "error": str(e)}
        doc_id   = uuid.uuid4().hex
        tmp_path = DOC_DIR / f"upload_{doc_id}{ext}"
        size = 0
        try:
            with open(tmp_path, "wb") as out:
                while True:
                    buf = file.file.read(1024 * 1024)
                    if not buf:
                        break
                    size += len(buf)
                    if size > MAX_UPLOAD_BYTES:
                        return None, {"filename": name, "error": f"File too large (max {MAX_UPLOAD_MB} MB)."}
                    out.write(buf)
            if size == 0:
                return None, {"filename": name, "error": "The file is empty."}
            try:
                text, info, layout = doc_extract.extract_with_layout(tmp_path, name)
            except doc_extract.ExtractionError as e:
                return None, {"filename": name, "error": str(e)}
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        if len(text) > MAX_DOC_CHARS:
            return None, {"filename": name, "error": f"Document too large ({len(text):,} chars; max {MAX_DOC_CHARS:,})."}
        (DOC_DIR / f"{doc_id}.txt").write_text(text, encoding="utf-8")
        meta = {"user_id": user_id, "filename": name, "size": size, "chars": len(text), "info": info, "layout": layout}
        (DOC_DIR / f"{doc_id}.json").write_text(json.dumps(meta), encoding="utf-8")
        logger.info(f"Bulk upload ({size} bytes) -> {len(text)} chars for user {user_id}")
        _log_activity(user_id, username, "document.upload", chars=len(text))
        return {
            "doc_id":            doc_id,
            "filename":          name,
            "size":              size,
            "chars":             len(text),
            "words":             len(text.split()),
            "info":              info,
            "preview":           text[:DOC_PREVIEW_CHARS],
            "detected_language": detect_language(text[:5000]),
        }, None

    loop = asyncio.get_event_loop()
    results = await asyncio.gather(*[loop.run_in_executor(None, _process_one, f) for f in files])
    uploaded = [r for r, e in results if r is not None]
    errors   = [e for r, e in results if e is not None]
    return {"uploaded": uploaded, "errors": errors}

@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: str, current_user: UserDB = Depends(require_permission("documents.upload"))):
    _load_doc(doc_id, current_user.id)                    # ownership check
    for ext in (".txt", ".json"):
        (DOC_DIR / f"{doc_id}{ext}").unlink(missing_ok=True)
    return {"message": "Document removed"}

# ── background job ──────────────────────────────────────

def _translate_doc_chunk(src: str, tgt: str, chunk: str, cancelled, engine: Optional[str] = None) -> tuple:
    """Translate one chunk. Returns (text, status, provider) with status ok|skipped|failed.

    Providers are tried in TRANSLATION_PROVIDERS order (an engine the user chose first), waiting out throttling. A chunk that cannot be translated
    keeps its original text so one bad request never loses the document.
    """
    core = chunk.strip()
    if not core or not any(ch.isalpha() for ch in core):
        return chunk, "skipped", None
    out, name = _translate_piece(src, tgt, core, cancelled, patient=True, engine=engine)
    if out is None:
        if not cancelled():
            logger.error("Chunk could not be translated by any provider")
        return chunk, "failed", None
    return out + (chunk[len(chunk.rstrip()):] or " "), "ok", name

_WORD_CHAR = re.compile(r"\w")


def _split_at_breaks(text: str, entities: list, layout: Optional[dict] = None) -> list:
    """An entity of a document never spans a line break, nor two cells of a spreadsheet. The model reads the document as one
    stream and sometimes joins the last word of a line with the first word of the next ("Delhi." + line break + "Infosys"), which
    would also join two lines or rows in the correction editor. Such an entity is cut into its parts; parts without a letter or digit
    go."""
    sep = re.compile(r"\n| \| ") if layout and layout.get("kind") == "table" else re.compile(r"\n")
    out = []
    for e in entities:
        s, en = e.get("start"), e.get("end")
        if not isinstance(s, int) or not isinstance(en, int) or not sep.search(text, s, en):
            out.append(e)
            continue
        pos = s
        for m in [*sep.finditer(text, s, en), None]:
            stop = m.start() if m else en
            piece = text[pos:stop]
            lead = len(piece) - len(piece.lstrip())
            ps, pe = pos + lead, pos + len(piece.rstrip())
            if pe > ps and _WORD_CHAR.search(text, ps, pe):
                out.append({**e, "start": ps, "end": pe, "word": text[ps:pe]})
            if m:
                pos = m.end()
    return out


def _summarize_entities(entities: list) -> list:
    """Unique (word, type) pairs with how often they occur - far more useful than 10,000 repeats."""
    seen: dict = {}
    for e in entities:
        key = (e["word"], e["entity_group"])
        item = seen.get(key)
        if item is None:
            seen[key] = {"word": e["word"], "entity_group": e["entity_group"], "score": e["score"], "count": 1}
        else:
            item["count"] += 1
            item["score"] = max(item["score"], e["score"])
    ranked = sorted(seen.values(), key=lambda x: (-x["count"], -x["score"]))
    return ranked

def _run_document_job(job_id: str):
    job = JOBS[job_id]
    cancelled = lambda: job["cancel"]

    def update(**kw):
        with JOBS_LOCK:
            job.update(kw)
        _save_job(job, force="status" in kw)        # a new status is written at once; stage/progress at most every JOB_SAVE_INTERVAL

    def log_job(ok, source=None, target=None, chars=None, annotation_id=None, part=None):
        db = SessionLocal()
        try:
            owner = db.get(UserDB, job["user_id"])
            name = owner.username if owner else None
        finally:
            db.close()
        if name:                                    # a deleted account gets no new rows
            _log_activity(job["user_id"], name, f"document.{part or mode}", ok=ok, source_lang=source, target_lang=target, chars=chars,
                          ref_id=annotation_id if annotation_id is not None else job_id)

    mode = job.get("mode", "both")
    engine = job.get("engine")
    run_ner_flag = mode in ("ner", "both")
    run_tr_flag  = mode in ("translate", "both")

    counters = {"ner": (0, 1), "tr": (0, 1)}
    translate_on = {"v": run_tr_flag}
    weight_tr = {"v": 0.5 if (run_ner_flag and run_tr_flag) else (1.0 if run_tr_flag else 0.0)}

    def refresh():
        with JOBS_LOCK:
            nd, nt = counters["ner"]
            td, tt = counters["tr"]
            f_ner = nd / nt if nt else 1
            f_tr  = (td / tt if tt else 1) if translate_on["v"] else 1
            if run_ner_flag and translate_on["v"]:
                w = weight_tr["v"]
                job["progress"] = round(0.03 + 0.92 * ((1 - w) * f_ner + w * f_tr), 4)
                job["stage"] = f"Finding entities {int(f_ner * 100)}% · Translating {int(f_tr * 100)}%"
            elif run_ner_flag:
                job["progress"] = round(0.03 + 0.92 * f_ner, 4)
                job["stage"] = f"Finding entities {int(f_ner * 100)}%"
            elif translate_on["v"]:
                job["progress"] = round(0.03 + 0.92 * f_tr, 4)
                job["stage"] = f"Translating {int(f_tr * 100)}%"
            else:
                job["progress"] = 0.95
                job["stage"] = "Finalizing"
        _save_job(job)                              # throttled

    pool = None
    try:
        # e.g. revoked while the job waited or the server restarted
        problem = _job_access_problem(job["user_id"], mode, job.get("shared_file_id"), job.get("task_assignment_id"))
        if problem:
            raise RuntimeError(problem)
        update(status="running", stage="Reading document", progress=0.01)
        meta, text_path = _load_doc(job["doc_id"], job["user_id"])
        text = text_path.read_text(encoding="utf-8")

        src = normalize_lang(job["source_lang"])
        if src in ("", "auto"):
            src = detect_language(text[:5000]) or "en"
        tgt = normalize_lang(job["target_lang"])
        translate_on["v"] = run_tr_flag and (src != tgt)
        warnings = []
        if run_tr_flag and src == tgt:
            warnings.append("Source and target language are the same, so translation was skipped.")

        # translation (network-bound) runs in a thread pool while NER (CPU-bound) runs here
        futures = []
        if translate_on["v"]:
            tr_chunks = chunk_text(text, _chunk_chars(src, tgt, engine))
            counters["tr"] = (0, len(tr_chunks))
            local_first = _first_ready(src, tgt, engine) == "local"
            weight_tr["v"] = 0.85 if local_first else 0.5          # local models take far longer than NER
            pool = ThreadPoolExecutor(max_workers=1 if local_first else TRANSLATE_WORKERS)

            def on_done(_f):
                with JOBS_LOCK:
                    counters["tr"] = (counters["tr"][0] + 1, counters["tr"][1])
                refresh()

            for _, c in tr_chunks:
                f = pool.submit(_translate_doc_chunk, src, tgt, c, cancelled, engine)
                f.add_done_callback(on_done)
                futures.append(f)

        entities = []
        if run_ner_flag:
            def ner_progress(done, total):
                with JOBS_LOCK:
                    counters["ner"] = (done, total)
                refresh()

            update(stage="Loading entity model")
            entities = _split_at_breaks(text, run_ner(text, src, progress=ner_progress, cancelled=cancelled), meta.get("layout"))
            with JOBS_LOCK:
                counters["ner"] = (1, 1)

        translated = None
        failed = attempted = 0
        engines: list = []
        if futures:
            parts = []
            for f in futures:
                chunk_text_out, status, provider = f.result()
                parts.append(chunk_text_out)
                if provider and provider not in engines:
                    engines.append(provider)
                if status != "skipped":
                    attempted += 1
                if status == "failed":
                    failed += 1
            if cancelled():
                raise JobCancelled()
            if attempted and failed == attempted:
                # keep the (possibly long) entity analysis instead of failing the whole job
                warnings.append("No translation provider could translate this document (see TRANSLATION_PROVIDERS and the "
                                "server log), so the entities were saved without a translation.")
            else:
                if failed:
                    warnings.append(f"{failed} of {attempted} sections could not be translated and were left in the original language.")
                translated = "".join(parts).strip()

        if cancelled():
            raise JobCancelled()
        update(stage="Saving to history", progress=0.97)
        stored = entities
        if len(entities) > MAX_STORED_ENTITIES:
            stored = entities[:MAX_STORED_ENTITIES]
            warnings.append(f"Only the first {MAX_STORED_ENTITIES:,} of {len(entities):,} entities were stored.")
        db = SessionLocal()
        try:
            row, _ = _store_annotation(
                db, job["user_id"], text, translated, stored,
                src, tgt if run_tr_flag else (job.get("target_lang") or "fr"),
                meta["filename"], mongo_text=False, layout=meta.get("layout")
            )
            annotation_id = row.id
        finally:
            db.close()
        if job.get("task_assignment_id") and not _task_job_finished(job, annotation_id, translated, stored if run_ner_flag else None):
            warnings.append("The result is in your History, but it could not be put into the task (it was submitted or removed meanwhile).")

        summary = _summarize_entities(entities) if entities else []
        translation_ok = attempted > failed
        _settle_job(job, int(run_ner_flag) + int(translation_ok))
        log_job(run_ner_flag or translation_ok, src, tgt if translation_ok else None, len(text), annotation_id,
                part="ner" if run_ner_flag and not translation_ok else mode)
        update(status="done", stage="Done", progress=1.0, warnings=warnings, result={
            "annotation_id":    annotation_id,
            "mode":             mode,
            "source_lang":      src,
            "target_lang":      tgt if run_tr_flag else None,
            "original_chars":   len(text),
            "translated_chars": len(translated) if translated else 0,
            "translation_engines": [PROVIDER_LABELS.get(e, e) for e in engines],
            "translation_fallback_note": _fallback_note(engine, engines),
            "translated_preview": (translated or "")[:RESULT_PREVIEW_CHARS],
            "entity_total":     len(entities),
            "entity_unique":    len(summary),
            "entities":         summary[:MAX_DISPLAY_ENTITIES],
        })
        logger.info(f"Job {job_id} done: {len(text)} chars, {len(entities)} entities, annotation {annotation_id}")
    except JobCancelled:
        _settle_job(job, 0)
        log_job(False)
        update(status="cancelled", stage="Cancelled")
    except HTTPException as e:
        _settle_job(job, 0)
        log_job(False)
        update(status="error", stage="Failed", error=str(e.detail))
    except RuntimeError as e:                      # expected, user-facing failures (e.g. translator down)
        logger.warning(f"Job {job_id} failed: {e}")
        _settle_job(job, 0)
        log_job(False)
        update(status="error", stage="Failed", error=str(e))
    except Exception:
        logger.exception(f"Job {job_id} failed")
        _settle_job(job, 0)
        log_job(False)
        update(status="error", stage="Failed", error="Processing failed unexpectedly.")
    finally:
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)

def _public_job(job: dict) -> dict:
    with JOBS_LOCK:
        return {k: job.get(k) for k in ("id", "doc_id", "filename", "status", "stage", "progress", "error", "warnings", "result")}

def _own_job(job_id: str, user_id: int) -> dict:
    """The job from memory, or from the jobs table (finished jobs from before a restart)."""
    job = JOBS.get(job_id)
    if job is None and _ID_RE.match(job_id or ""):
        db = SessionLocal()
        try:
            row = db.get(JobDB, job_id)
            job = _job_from_row(row) if row else None
        finally:
            db.close()
    if not job or job["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="Job not found (it may have expired). Please run it again.")
    return job

@app.post("/api/documents/{doc_id}/analyze", status_code=202)
def analyze_document(doc_id: str, req: DocumentAnalyzeRequest, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("documents.upload", "annotations.save"))):
    meta, _ = _load_doc(doc_id, current_user.id)
    return _start_document_job(current_user, doc_id, meta, req)

def _start_document_job(current_user: UserDB, doc_id: str, meta: dict, req: DocumentAnalyzeRequest, shared_file_id: Optional[int] = None,
                         task_assignment_id: Optional[int] = None) -> dict:
    mode = (req.mode or "both").lower().strip()
    if mode not in ("ner", "translate", "both"):
        raise HTTPException(status_code=400, detail="Invalid mode. Supported modes: 'ner', 'translate', 'both'.")
    target_lang = (req.target_lang or "").strip()
    if mode in ("translate", "both") and not target_lang:
        raise HTTPException(status_code=400, detail="Choose a target language for translation.")
    _check_permissions(current_user, *{"ner": ("ner.run",), "translate": ("translate.run",)}.get(mode, ("ner.run", "translate.run")))
    engine = _chosen_engine(current_user, getattr(req, "engine", None)) if mode != "ner" else None
    doc_chars = int(meta.get("chars") or 0)
    parts = 2 if mode == "both" else 1              # entities and translation count as one analysis each
    with JOBS_LOCK:
        if any(j["user_id"] == current_user.id and j["status"] in ("queued", "running") for j in JOBS.values()):
            raise HTTPException(status_code=409, detail="A document is already being processed. Wait for it or cancel it first.")
        job_id = uuid.uuid4().hex
        JOBS[job_id] = {
            "id": job_id, "doc_id": doc_id, "user_id": current_user.id, "filename": meta["filename"],
            "source_lang": req.source_lang, "target_lang": target_lang or "fr", "mode": mode,
            "status": "queued", "stage": "Queued", "progress": 0.0, "cancel": False,
            "error": None, "warnings": [], "result": None, "created": time.time(), "attempts": 1,
            "charged_analyses": 0, "charged_chars": 0, "shared_file_id": shared_file_id, "task_assignment_id": task_assignment_id,
            "engine": engine,
        }
    try:
        if _reserve_usage(current_user, parts, parts * doc_chars):
            with JOBS_LOCK:
                JOBS[job_id].update(charged_analyses=parts, charged_chars=parts * doc_chars)
    except Exception:
        with JOBS_LOCK:
            JOBS.pop(job_id, None)                  # not started, so it must not block the next one
        raise
    _save_job(JOBS[job_id], force=True)
    threading.Thread(target=_run_document_job, args=(job_id,), daemon=True, name=f"doc-job-{job_id[:6]}").start()
    return {"job_id": job_id}

@app.get("/api/jobs")
def list_jobs(current_user: UserDB = Depends(require_permission("annotations.view"))):
    """The user's 10 most recent jobs, newest first, so the page can reconnect to a running job after a reload or a restart."""
    db = SessionLocal()
    try:
        rows = (db.query(JobDB).filter(JobDB.user_id == current_user.id).order_by(JobDB.created.desc()).limit(10).all())
        jobs = [_job_from_row(r) for r in rows]
    finally:
        db.close()
    out = []
    for job in jobs:
        live = JOBS.get(job["id"])                  # the in-memory copy is newer than the throttled database row
        out.append(_public_job(live if live else job))
    return {"jobs": out}

@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, current_user: UserDB = Depends(require_permission("annotations.view"))):
    return _public_job(_own_job(job_id, current_user.id))

@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str, current_user: UserDB = Depends(get_current_user)):
    job = _own_job(job_id, current_user.id)
    with JOBS_LOCK:
        live = JOBS.get(job_id)
        if live is None or live["status"] not in ACTIVE_JOB_STATES:
            return {"message": "This job is not running."}
        live["cancel"] = True
    return {"message": "Cancelling"}


# =======================================================
# ID RENT (user-facing) & ADMIN PANEL endpoints
# =======================================================

class RentalRequestCreate(BaseModel):
    requested_days:         int = 30
    plan_name:              str = "Standard 30 Days"
    offered_amount:         float = 0.0
    requested_max_analyses: Optional[int] = None
    requested_max_chars:    Optional[int] = None
    note:                   Optional[str] = None


class AdminCreateUser(BaseModel):
    username:          str
    email:             Optional[str] = None
    password:          Optional[str] = None
    role:              str = "user"
    is_rented:         bool = False
    duration_days:     int = 30
    plan_name:         Optional[str] = "Standard 30 Days"
    rent_amount:       float = 0.0
    rent_paid:         bool = False
    rent_max_analyses: Optional[int] = None
    rent_max_chars:    Optional[int] = None
    installments:      int = 1                    # the rent is paid in this many parts (see _make_schedule)
    installment_amounts: Optional[List[float]] = None   # the admin's own amounts, one per installment; not given = equal parts
    access_policy:     str = access_policy.NO_ACCESS
    access_extras:     List[str] = []


class AdminAccessUpdate(BaseModel):
    access_policy: str
    access_extras: List[str] = []


class AdminUserUpdate(BaseModel):
    is_active:    Optional[bool] = None
    role:         Optional[str] = None
    email:        Optional[str] = None
    new_password: Optional[str] = None
    disabled_reason: Optional[str] = None       # only used while the account is disabled


class GroupBody(BaseModel):
    name:        str
    description: Optional[str] = None


class GroupMembersBody(BaseModel):
    user_ids: List[int]


class AdminRentGrant(BaseModel):
    duration_days:     int = 30
    mode:              str = "set"          # "set" | "extend"
    plan_name:         Optional[str] = None
    rent_amount:       Optional[float] = None
    rent_paid:         Optional[bool] = None
    rent_max_analyses: Optional[int] = None
    rent_max_chars:    Optional[int] = None
    reset_usage:       bool = False
    details:           Optional[str] = None
    access_policy:     Optional[str] = None       # not given = keep the account's policy and extras
    access_extras:     Optional[List[str]] = None
    request_id:        Optional[int] = None       # the user's pending request the admin answered with this form
    admin_note:        Optional[str] = None       # shown to the user on that request
    installments:      int = 1                    # the rent is paid in this many parts (see _make_schedule)
    installment_amounts: Optional[List[float]] = None


class AdminRentPatch(BaseModel):
    action:            Optional[str] = None  # "revoke" | None
    rent_status:       Optional[str] = None  # "active" | "suspended" | "expired"
    rent_paid:         Optional[bool] = None
    rent_amount:       Optional[float] = None
    rent_max_analyses: Optional[int] = None
    rent_max_chars:    Optional[int] = None
    reset_usage:       bool = False
    details:           Optional[str] = None


class AdminRentalDecision(BaseModel):
    decision:          str                   # "approved" | "rejected"
    duration_days:     Optional[int] = None
    plan_name:         Optional[str] = None
    rent_amount:       Optional[float] = None
    rent_paid:         Optional[bool] = None
    rent_max_analyses: Optional[int] = None
    rent_max_chars:    Optional[int] = None
    admin_note:        Optional[str] = None
    access_policy:     Optional[str] = None       # not given = keep the account's policy and extras
    access_extras:     Optional[List[str]] = None
    installments:      int = 1
    installment_amounts: Optional[List[float]] = None


class PaymentVerifyBody(BaseModel):
    razorpay_order_id:   str
    razorpay_payment_id: str
    razorpay_signature:  str


class InstallmentMarkBody(BaseModel):
    note: Optional[str] = None


def _access_text(user: UserDB) -> str:
    extras = access_policy.parse_extras(user.access_extras)
    return access_policy.label(user.access_policy) + (f" + {', '.join(extras)}" if extras else "")


def _set_access(user: UserDB, policy: Optional[str], extras: Optional[List[str]]) -> Optional[str]:
    """Change an account's policy and extras (not committed). Returns "old -> new" for the log, or None if nothing changed."""
    if policy is None and extras is None:
        return None
    before = _access_text(user)
    new_policy = policy if policy is not None else (user.access_policy or access_policy.NO_ACCESS)
    try:
        chosen = access_policy.validate(new_policy, extras or [])       # a new policy without extras starts without any
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    user.access_policy, user.access_extras = new_policy, access_policy.dump_extras(chosen)
    after = _access_text(user)
    return f"{before} -> {after}" if before != after else None


def _check_rental_setup(user: UserDB):
    """Every rented ID needs a policy, and an analysis limit if the policy allows NER or translation (not committed yet when this runs)."""
    if not access_policy.permissions_for(user.access_policy):
        raise HTTPException(status_code=400, detail="Choose an access policy for this rented ID.")
    if access_policy.runs_analyses(user.access_policy) and not (user.rent_max_analyses and user.rent_max_analyses > 0):
        raise HTTPException(status_code=400, detail="Set an analysis limit of at least 1 for this rented ID.")


def _pending_requests(db: Session, user_ids: Optional[List[int]] = None) -> dict:
    """The newest pending ID rent request of each user (user id -> request), so the admin sees what was asked."""
    query = db.query(RentalRequestDB).filter(RentalRequestDB.status == "pending")
    if user_ids is not None:
        query = query.filter(RentalRequestDB.user_id.in_(user_ids))
    found = {}
    for r in query.order_by(RentalRequestDB.id.asc()).all():
        found[r.user_id] = r
    return found


def _admin_user_out(db: Session, user: UserDB) -> dict:
    out = _user_to_out(user)
    out["annotation_count"] = db.query(AnnotationDB).filter(AnnotationDB.user_id == user.id).count()
    pending = _pending_requests(db, [user.id]).get(user.id)
    out["pending_request"] = _rental_request_to_dict(pending, user) if pending else None
    out["installments"] = [_installment_to_dict(r) for r in _installments_of(db, user.id)]
    return out


def _installments_of(db: Session, user_id: int, with_cancelled: bool = False, limit: int = 60) -> list:
    q = db.query(RentInstallmentDB).filter(RentInstallmentDB.user_id == user_id)
    if not with_cancelled:
        q = q.filter(RentInstallmentDB.status != "cancelled")
    return q.order_by(RentInstallmentDB.plan_no.desc(), RentInstallmentDB.seq.asc()).limit(limit).all()


def _installment_to_dict(r: "RentInstallmentDB", user: Optional[UserDB] = None) -> dict:
    now = _now_s()
    block = _utc_s(payments.block_time(r.seq, _parse_iso_dt(r.due_at)))
    out = {
        "id": r.id, "user_id": r.user_id, "plan_no": r.plan_no, "plan_name": r.plan_name, "seq": r.seq, "count": r.count,
        "amount": payments.rupees(r.amount_paise), "due_at": r.due_at, "block_at": block, "status": r.status,
        # The first installment is "due now" (the ID waits for it), never "overdue": that word is for a later one paid late
        "overdue": r.status == "due" and r.seq > 1 and r.due_at <= now, "paid_at": r.paid_at, "paid_via": r.paid_via,
        "payment_id": r.payment_id, "order_id": r.order_id, "marked_by": r.marked_by, "note": r.note, "created_at": r.created_at,
    }
    if user is not None:
        out["username"] = user.username
    return out


def _mark_all(db: Session, user: UserDB, paid: bool, actor: str):
    """The admin's Paid / Unpaid switch on an account with installments (not committed). Paid: every unpaid installment is marked paid
    by the admin. Unpaid: only what the admin marked paid opens again; money that came in online is never undone here."""
    now = _now_s()
    rows = db.query(RentInstallmentDB).filter(RentInstallmentDB.user_id == user.id, RentInstallmentDB.status != "cancelled").all()
    for r in rows:
        if paid and r.status == "due":
            r.status, r.paid_at, r.paid_via, r.marked_by, r.note = "paid", now, "admin", actor, "Marked paid by the admin"
        elif not paid and r.status == "paid" and r.paid_via == "admin":
            r.status, r.paid_at, r.paid_via, r.marked_by, r.note = "due", None, None, actor, "Marked unpaid by the admin"
    if not paid and not any(r.status == "due" for r in rows):
        raise HTTPException(status_code=400, detail="Every installment of this rental was paid online. Refunds are made in the Razorpay dashboard.")
    _refresh_dues(db, user)


def _sync_all_active_rentals(db: Session):
    active_rented = db.query(UserDB).filter(UserDB.is_rented == True, UserDB.rent_status == "active").all()
    for u in active_rented:
        _sync_user_rental_expiry(u, db)


def _rental_request_to_dict(r: RentalRequestDB, user: Optional[UserDB] = None) -> dict:
    return {
        "id": r.id,
        "user_id": r.user_id,
        "username": user.username if user else None,
        "email": user.email if user else None,
        "requested_days": r.requested_days,
        "plan_name": r.plan_name,
        "offered_amount": float(r.offered_amount or 0.0),
        "requested_max_analyses": r.requested_max_analyses,
        "requested_max_chars": r.requested_max_chars,
        "note": r.note,
        "status": r.status,
        "admin_note": r.admin_note,
        "reviewed_by": r.reviewed_by,
        "created_at": r.created_at,
        "reviewed_at": r.reviewed_at,
    }


def _rental_log_to_dict(log: RentalLogDB) -> dict:
    return {
        "id": log.id,
        "user_id": log.user_id,
        "username": log.username,
        "action": log.action,
        "actor": log.actor,
        "duration_days": log.duration_days,
        "amount": log.amount,
        "paid": log.paid,
        "expires_at": log.expires_at,
        "details": log.details,
        "created_at": log.created_at,
    }


@app.get("/api/rental/status")
def get_my_rental_status(db: Session = Depends(get_db), current_user: UserDB = Depends(get_current_user)):
    reqs = (
        db.query(RentalRequestDB)
        .filter(RentalRequestDB.user_id == current_user.id)
        .order_by(RentalRequestDB.id.desc())
        .limit(20)
        .all()
    )
    return {
        "account": _user_to_out(current_user),
        "requests": [_rental_request_to_dict(r, current_user) for r in reqs],
    }


@app.post("/api/rental/request", status_code=201)
def create_rental_request(
    req: RentalRequestCreate,
    db: Session = Depends(get_db),
    current_user: UserDB = Depends(get_current_user),
):
    if not _can_request_rental(current_user):
        raise HTTPException(status_code=403, detail=ACCESS_MESSAGES.get(_access_state(current_user), "The administrator does not need a rental."))
    if req.requested_days < 1 or req.requested_days > 3650:
        raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days.")
    if req.offered_amount < 0:
        raise HTTPException(status_code=400, detail="Amount cannot be negative.")
    existing_pending = db.query(RentalRequestDB).filter(
        RentalRequestDB.user_id == current_user.id,
        RentalRequestDB.status == "pending",
    ).first()
    if existing_pending:
        raise HTTPException(status_code=400, detail="You already have a pending ID rent request.")
    row = RentalRequestDB(
        user_id=current_user.id,
        requested_days=req.requested_days,
        plan_name=(req.plan_name or f"{req.requested_days} Days").strip()[:60],
        offered_amount=float(req.offered_amount or 0.0),
        requested_max_analyses=req.requested_max_analyses if (req.requested_max_analyses and req.requested_max_analyses > 0) else None,
        requested_max_chars=req.requested_max_chars if (req.requested_max_chars and req.requested_max_chars > 0) else None,
        note=(req.note or "").strip() or None,
        status="pending",
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _rental_request_to_dict(row, current_user)


def _record_payment(db: Session, inst: "RentInstallmentDB", payment_id: str, via_webhook: bool) -> bool:
    """Mark an installment paid by Razorpay, once. One UPDATE checks and changes it, so the browser and the webhook arriving at the same
    moment record it a single time. Returns True if this call recorded it. Commits."""
    now = _now_s()
    was_cancelled = inst.status == "cancelled"
    note = "Paid after this installment was cancelled: refund it in Razorpay or count it towards the new rental" if was_cancelled else None
    taken = db.query(RentInstallmentDB).filter(RentInstallmentDB.id == inst.id, RentInstallmentDB.status != "paid").update(
        {RentInstallmentDB.status: "paid", RentInstallmentDB.paid_at: now, RentInstallmentDB.paid_via: "razorpay",
         RentInstallmentDB.payment_id: payment_id[:64], RentInstallmentDB.note: note}, synchronize_session=False)
    if not taken:
        db.rollback()
        return False
    user = db.query(UserDB).filter(UserDB.id == inst.user_id).first()
    if user is not None:
        db.refresh(inst)
        _refresh_dues(db, user)
        _log_rental(db, user, action="payment_received", actor="razorpay" if via_webhook else user.username,
                    amount=payments.rupees(inst.amount_paise), paid=user.rent_paid, expires_at=user.rent_expires_at,
                    details=f"{_installment_label(inst.seq, inst.count, inst.amount_paise)} paid online ({payment_id[:64]})"
                            + (" after it was cancelled" if was_cancelled else ""))
    db.commit()
    if user is not None:
        _log_activity(user.id, user.username, "rental.payment", actor="razorpay" if via_webhook else user.username, ref_id=inst.id,
                      details=f"₹{payments.rupees(inst.amount_paise):g}")
    return True


@app.get("/api/rental/payments")
def my_rental_payments(db: Session = Depends(get_db), current_user: UserDB = Depends(get_current_user)):
    """The user's installments (paid, due and cancelled) and whether online payment is set up. Open in every access state: an ID that
    waits for its payment must be able to pay."""
    return {
        "installments": [_installment_to_dict(r) for r in _installments_of(db, current_user.id, with_cancelled=True, limit=120)],
        "next_payment": _next_payment(current_user),
        "payments": payments.public_config(),
    }


@app.post("/api/rental/installments/{inst_id}/pay")
def start_installment_payment(inst_id: int, db: Session = Depends(get_db), current_user: UserDB = Depends(get_current_user)):
    """A Razorpay order for one of the user's own unpaid installments; the browser opens Razorpay Checkout with it. An order made before
    for the same installment is used again, so paying twice (two tabs) is not possible: Razorpay takes one payment per order."""
    inst = db.query(RentInstallmentDB).filter(RentInstallmentDB.id == inst_id, RentInstallmentDB.user_id == current_user.id).first()
    if inst is None:
        raise HTTPException(status_code=404, detail="Installment not found.")
    if inst.status != "due":
        raise HTTPException(status_code=409, detail="This installment is already paid." if inst.status == "paid" else "This installment was cancelled.")
    if current_user.is_active is False or current_user.rent_status == "revoked":
        raise HTTPException(status_code=403, detail="This rented ID cannot take payments. Please contact the administrator.")
    if not payments.enabled():
        raise HTTPException(status_code=503, detail="Online payment is not set up on this server. Pay the administrator, who will mark it paid.")
    if not inst.order_id:
        try:
            order = payments.create_order(inst.amount_paise, receipt=f"rent-{inst.id}",
                                          notes={"installment_id": str(inst.id), "user_id": str(current_user.id)})
        except payments.PaymentError as e:
            logger.warning(f"Razorpay order for installment {inst.id} failed: {e}")
            raise HTTPException(status_code=502, detail=str(e))
        inst.order_id = order["id"][:64]
        db.commit()
        db.refresh(inst)
    email = (current_user.email or "")
    return {
        "key_id": payments.keys()[0], "order_id": inst.order_id, "amount": inst.amount_paise, "currency": payments.CURRENCY,
        "name": "Language Annotation Tool",
        "description": f"{inst.plan_name or 'Rented ID'} - {_installment_label(inst.seq, inst.count, inst.amount_paise)}"[:250],
        "prefill": {"name": current_user.username, **({"email": email} if email and not email.endswith(".local") else {})},
        "test_mode": payments.test_mode(),
    }


@app.post("/api/rental/payments/verify")
def verify_installment_payment(body: PaymentVerifyBody, db: Session = Depends(get_db), current_user: UserDB = Depends(get_current_user)):
    """The browser's proof after Razorpay Checkout: the signature over order id and payment id, made with the key secret only Razorpay and
    this server know. Without a valid signature nothing changes."""
    if not payments.checkout_signature_ok(body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature):
        logger.warning(f"Payment signature check failed for user {current_user.id}")
        raise HTTPException(status_code=400, detail="The payment could not be verified. If money was taken, it will be matched automatically or the administrator can check it.")
    inst = db.query(RentInstallmentDB).filter(RentInstallmentDB.order_id == body.razorpay_order_id,
                                              RentInstallmentDB.user_id == current_user.id).first()
    if inst is None:
        raise HTTPException(status_code=404, detail="This payment does not belong to one of your installments.")
    _record_payment(db, inst, body.razorpay_payment_id, via_webhook=False)
    db.refresh(current_user)
    db.refresh(inst)
    return {"installment": _installment_to_dict(inst), "account": _user_to_out(current_user)}


@app.post("/api/payments/razorpay/webhook")
async def razorpay_webhook(request: Request):
    """Razorpay calls this after a payment (set it up in Dashboard > Webhooks, events payment.captured and order.paid). It records a
    payment even when the user's browser closed before it could report it. No login: the signature with RAZORPAY_WEBHOOK_SECRET is the proof."""
    if not payments.webhook_secret():
        raise HTTPException(status_code=503, detail="Webhook not configured.")
    body = await request.body()
    if not payments.webhook_signature_ok(body, request.headers.get("X-Razorpay-Signature", "")):
        raise HTTPException(status_code=400, detail="Bad signature.")
    try:
        event = json.loads(body)
        payment = (event.get("payload") or {}).get("payment", {}).get("entity") or {}
    except (ValueError, AttributeError):
        return {"status": "ignored"}
    if event.get("event") not in ("payment.captured", "order.paid") or not payment.get("order_id") or not payment.get("id"):
        return {"status": "ignored"}

    def record() -> str:
        db = SessionLocal()
        try:
            inst = db.query(RentInstallmentDB).filter(RentInstallmentDB.order_id == payment["order_id"]).first()
            if inst is None:
                return "unknown order"
            if int(payment.get("amount") or 0) != inst.amount_paise:
                logger.error(f"Razorpay webhook: amount {payment.get('amount')} does not match installment {inst.id} ({inst.amount_paise}); not recorded")
                return "amount mismatch"
            return "recorded" if _record_payment(db, inst, str(payment["id"]), via_webhook=True) else "already recorded"
        finally:
            db.close()

    return {"status": await asyncio.to_thread(record)}


@app.get("/api/admin/overview")
def admin_overview(db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    _sync_all_active_rentals(db)
    users = db.query(UserDB).all()
    total_users = len(users)
    active_users = sum(1 for u in users if u.is_active is not False)
    disabled_users = total_users - active_users
    admin_users = sum(1 for u in users if _is_admin(u))
    coadmin_users = sum(1 for u in users if _is_coadmin(u))
    rented_users = [u for u in users if u.is_rented]
    rented_active = sum(1 for u in rented_users if _rental_state(u) == "active")
    rented_expired = sum(1 for u in rented_users if u.rent_status == "expired")
    rented_suspended = sum(1 for u in rented_users if u.rent_status == "suspended")
    rented_revoked = sum(1 for u in rented_users if u.rent_status == "revoked")
    waiting = sum(1 for u in users if _access_state(u) == "pending")
    rented_expiring_soon = sum(
        1 for u in rented_users
        if u.rent_status == "active" and (_rental_days_left(u) is not None and _rental_days_left(u) <= 3.0)
    )
    # Money from installments, plus rentals from before installments (or free ones), which only have the admin's paid flag
    planned_ids = {r[0] for r in db.query(RentInstallmentDB.user_id).distinct().all()}
    paid_paise = db.query(func.coalesce(func.sum(RentInstallmentDB.amount_paise), 0)).filter(RentInstallmentDB.status == "paid").scalar()
    due_paise = db.query(func.coalesce(func.sum(RentInstallmentDB.amount_paise), 0)).filter(RentInstallmentDB.status == "due").scalar()
    old_style = [u for u in rented_users if u.id not in planned_ids]
    revenue_paid = round(payments.rupees(paid_paise) + sum(float(u.rent_amount or 0.0) for u in old_style if u.rent_paid), 2)
    revenue_unpaid = round(payments.rupees(due_paise) + sum(float(u.rent_amount or 0.0) for u in old_style if not u.rent_paid), 2)
    rented_unpaid = sum(1 for u in rented_users if _rental_state(u) == "unpaid")
    pending_requests = db.query(RentalRequestDB).filter(RentalRequestDB.status == "pending").count()
    total_annotations = db.query(AnnotationDB).count()
    pending_reviews = db.query(AnnotationDB).filter(AnnotationDB.review_status == "pending").count()
    approved_reviews = db.query(AnnotationDB).filter(AnnotationDB.review_status == "approved").count()
    rejected_reviews = db.query(AnnotationDB).filter(AnnotationDB.review_status == "rejected").count()
    with JOBS_LOCK:
        jobs_running = sum(1 for j in JOBS.values() if j.get("status") in ("queued", "running"))
    return {
        "total_users": total_users,
        "active_users": active_users,
        "disabled_users": disabled_users,
        "admin_users": admin_users,
        "coadmin_users": coadmin_users,
        "rented_active": rented_active,
        "rented_expiring_soon": rented_expiring_soon,
        "rented_expired": rented_expired,
        "rented_suspended": rented_suspended,
        "rented_revoked": rented_revoked,
        "accounts_waiting": waiting,
        "revenue_paid": revenue_paid,
        "revenue_unpaid": revenue_unpaid,
        "rented_unpaid": rented_unpaid,
        "pending_rent_requests": pending_requests,
        "total_annotations": total_annotations,
        "annotations_pending_review": pending_reviews,
        "annotations_approved": approved_reviews,
        "annotations_rejected": rejected_reviews,
        "jobs_running": jobs_running,
    }


@app.get("/api/admin/users")
def admin_list_users(
    search: str = "",
    filter: str = "all",
    db: Session = Depends(get_db),
    _admin: UserDB = Depends(require_admin),
):
    _sync_all_active_rentals(db)
    users = db.query(UserDB).order_by(UserDB.id.desc()).all()
    counts = dict(
        db.query(AnnotationDB.user_id, func.count(AnnotationDB.id))
        .group_by(AnnotationDB.user_id)
        .all()
    )
    pending = _pending_requests(db)
    plans = {}                                       # each account's installments, in one query
    for r in (db.query(RentInstallmentDB).filter(RentInstallmentDB.status != "cancelled")
              .order_by(RentInstallmentDB.plan_no.desc(), RentInstallmentDB.seq.asc()).all()):
        plans.setdefault(r.user_id, []).append(_installment_to_dict(r))
    q = search.strip().lower()
    items = []
    for u in users:
        if q and q not in u.username.lower() and q not in u.email.lower():
            continue
        out = _user_to_out(u)
        out["annotation_count"] = int(counts.get(u.id, 0))
        out["installments"] = plans.get(u.id, [])[:60]
        out["pending_request"] = _rental_request_to_dict(pending[u.id], u) if u.id in pending else None
        if filter == "pending" and out["access_state"] != "pending":
            continue
        if filter == "active" and not out["is_active"]:
            continue
        if filter == "disabled" and out["is_active"]:
            continue
        if filter == "rented" and not out["is_rented"]:
            continue
        if filter == "expiring" and not (out["is_rented"] and out["rent_status"] == "active" and out["rent_days_left"] is not None and out["rent_days_left"] <= 3.0):
            continue
        if filter == "expired" and not (out["is_rented"] and out["rent_status"] == "expired"):
            continue
        if filter == "admins" and out["role"] != "admin":
            continue
        if filter == "payment" and not out["rent_next_payment"]:
            continue
        items.append(out)
    return {"total": len(items), "users": items}


@app.get("/api/admin/access-policies")
def admin_access_policies(_admin: UserDB = Depends(require_admin)):
    """The policies and extra permissions the admin can choose from."""
    return access_policy.catalog()


@app.patch("/api/admin/users/{user_id}/access")
def admin_set_access(
    user_id: int,
    body: AdminAccessUpdate,
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin_for_account),
):
    """Approve an account, or change what it may do. It takes effect with the account's next request."""
    target = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if _is_admin(target):
        raise HTTPException(status_code=400, detail="The admin account always has full access.")
    change = _set_access(target, body.access_policy, body.access_extras)
    if target.is_rented and body.access_policy != access_policy.NO_ACCESS:
        _check_rental_setup(target)
    db.commit()
    db.refresh(target)
    if change:
        _log_activity(target.id, target.username, "admin.access", actor=admin.username, details=change)
        _stop_jobs_without_access(target.id)
    return _admin_user_out(db, target)


@app.post("/api/admin/users", status_code=201)
def admin_create_user(
    body: AdminCreateUser,
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin),
):
    username = body.username.strip()
    if not _USERNAME_RE.match(username):
        raise HTTPException(status_code=400, detail="Username must be 3-30 characters: letters, numbers, . _ -")
    email = (body.email or f"{username.lower()}@rented.local").strip().lower()
    if len(email) > 254 or not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address")
    if body.role == "admin":
        raise HTTPException(status_code=400, detail=ONE_ADMIN_MESSAGE)
    if body.role != "user":
        raise HTTPException(status_code=400, detail="Role must be 'user'")
    raw_password = body.password if (body.password and body.password.strip()) else secrets.token_urlsafe(9)
    if len(raw_password) < 8 or len(raw_password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password must be 8-72 bytes")
    existing = db.query(UserDB).filter(
        (func.lower(UserDB.username) == username.lower()) | (func.lower(UserDB.email) == email)
    ).first()
    if existing or _reserved_for_admin(username, email):
        raise HTTPException(status_code=400, detail="Username or email already exists")

    now = datetime.now(timezone.utc)
    expires_at = None
    if body.is_rented:
        if body.duration_days < 1 or body.duration_days > 3650:
            raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days.")
        expires_at = (now + timedelta(days=body.duration_days)).isoformat()

    new_user = UserDB(
        username=username,
        email=email,
        hashed_password=get_password_hash(raw_password),
        role="user",
        is_active=True,
        is_rented=bool(body.is_rented),
        rent_status="active" if body.is_rented else "none",
        rent_expires_at=expires_at,
        rent_amount=float(body.rent_amount or 0.0) if body.is_rented else 0.0,
        rent_paid=bool(body.rent_paid) if body.is_rented else False,
        rent_plan_name=(body.plan_name or f"{body.duration_days} Days") if body.is_rented else None,
        rent_max_analyses=body.rent_max_analyses if (body.is_rented and body.rent_max_analyses and body.rent_max_analyses > 0) else None,
        rent_max_chars=body.rent_max_chars if (body.is_rented and body.rent_max_chars and body.rent_max_chars > 0) else None,
        rent_used_analyses=0,
        rent_used_chars=0,
        rent_used_saves=0,
        access_policy=access_policy.NO_ACCESS,
        access_extras="[]",
        created_at=now.isoformat(),
    )
    _set_access(new_user, body.access_policy, body.access_extras)
    if new_user.is_rented:
        _check_rental_setup(new_user)
    db.add(new_user)
    db.flush()
    if body.is_rented:
        _make_schedule(db, new_user, now, body.duration_days, new_user.rent_amount, body.installments, body.installment_amounts,
                       bool(body.rent_paid), admin.username, replace=False)
        _log_rental(
            db, new_user, action="generated", actor=admin.username,
            duration_days=body.duration_days, amount=new_user.rent_amount,
            paid=new_user.rent_paid, expires_at=expires_at,
            details=f"Generated rental ID ({new_user.rent_plan_name})",
        )
    db.commit()
    db.refresh(new_user)
    out = _user_to_out(new_user)
    out["annotation_count"] = 0
    _log_activity(new_user.id, new_user.username, "admin.create_user", actor=admin.username, details=_access_text(new_user))
    return {"user": out, "generated_password": raw_password}


# The admin chooses days in Indian time; the log stores UTC
IST = timezone(timedelta(hours=5, minutes=30))
MAX_RANGE_DAYS = 366


def _ist_range(start: str, end: str) -> tuple:
    """(first UTC time, first UTC time after the range, first day, last day) for whole Indian days. Default: the last 30 days."""
    try:
        last = date.fromisoformat(end) if end else datetime.now(IST).date()
        first = date.fromisoformat(start) if start else last - timedelta(days=29)
        if not (2000 <= first.year and last.year <= 2100):
            raise ValueError
    except (ValueError, OverflowError):
        raise HTTPException(status_code=400, detail="Use dates like 2026-12-31.")
    if first > last or (last - first).days >= MAX_RANGE_DAYS:
        raise HTTPException(status_code=400, detail=f"The first day must not be after the last day, and at most {MAX_RANGE_DAYS} days can be shown.")
    low, high = (datetime.combine(d, day_time.min, IST).astimezone(timezone.utc).isoformat(timespec="microseconds")
                 for d in (first, last + timedelta(days=1)))
    return low, high, first, last


def _activity_query(db: Session, user: UserDB, low: str, high: str):
    """Rows about this account. For the admin also what the admin did to other accounts."""
    about = ActivityLogDB.user_id == user.id
    if _can_use_admin_portal(user):
        about = or_(about, ActivityLogDB.actor == user.username)
    return db.query(ActivityLogDB).filter(about, ActivityLogDB.created_at >= low, ActivityLogDB.created_at < high)


def _find_user(db: Session, user_id: int) -> UserDB:
    user = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@app.get("/api/admin/users/{user_id}")
def admin_user_details(user_id: int, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin_for_account)):
    user = _find_user(db, user_id)
    _sync_user_rental_expiry(user, db)
    last_login = user.last_login_at or db.query(func.max(ActivityLogDB.created_at)).filter(
        ActivityLogDB.user_id == user_id, ActivityLogDB.action == "login").scalar()
    groups = (db.query(UserGroupDB).join(GroupMemberDB, GroupMemberDB.group_id == UserGroupDB.id)
              .filter(GroupMemberDB.user_id == user_id).order_by(UserGroupDB.name_key).all())
    return {**_admin_user_out(db, user), "last_login_at": last_login, "disabled_reason": user.disabled_reason,
            "groups": [{"id": g.id, "name": g.name} for g in groups]}


@app.get("/api/admin/users/{user_id}/usage")
def admin_user_usage(user_id: int, start: str = "", end: str = "",
                     db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin_for_account)):
    """How much the account used each feature. Only successful work counts; failures are counted separately."""
    user = _find_user(db, user_id)
    low, high, first, last = _ist_range(start, end)
    rows = (_activity_query(db, user, low, high).filter(ActivityLogDB.user_id == user_id)
            .with_entities(ActivityLogDB.action, ActivityLogDB.ok, func.count(ActivityLogDB.id), func.coalesce(func.sum(ActivityLogDB.chars), 0))
            .group_by(ActivityLogDB.action, ActivityLogDB.ok).all())

    def total(*actions):
        picked = [r for r in rows if r[1] and r[0] in actions]
        return {"count": int(sum(r[2] for r in picked)), "chars": int(sum(r[3] for r in picked))}

    return {
        "start": first.isoformat(), "end": last.isoformat(),
        "ner": total("ner", "document.ner", "document.both"),
        "translation": total("translate", "document.translate", "document.both"),
        "uploads": total("document.upload"),
        "saves": total("annotation.save", "document.ner", "document.translate", "document.both")["count"],     # a finished document is saved by itself
        "exports": total("export")["count"],
        "logins": total("login")["count"],
        "failed": int(sum(r[2] for r in rows if not r[1])),
    }


@app.get("/api/admin/users/{user_id}/activity")
def admin_user_activity(user_id: int, start: str = "", end: str = "", action: str = "", result: str = "all", page: int = 1, limit: int = 25,
                        db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin_for_account)):
    user = _find_user(db, user_id)
    low, high, first, last = _ist_range(start, end)
    if result not in ("all", "ok", "failed"):
        raise HTTPException(status_code=400, detail="result must be all, ok or failed")
    page, limit = max(1, min(page, 1_000_000)), max(1, min(limit, 100))
    q = _activity_query(db, user, low, high)
    actions = sorted(r[0] for r in q.with_entities(ActivityLogDB.action).distinct())      # for the filter; not limited by the filters below
    if action:
        q = q.filter(ActivityLogDB.action == action)
    if result != "all":
        q = q.filter(ActivityLogDB.ok.is_(result == "ok"))
    count = q.count()
    rows = q.order_by(ActivityLogDB.created_at.desc(), ActivityLogDB.id.desc()).offset((page - 1) * limit).limit(limit).all()
    return {
        "start": first.isoformat(), "end": last.isoformat(), "actions": actions,
        "total": count, "page": page, "pages": max(1, (count + limit - 1) // limit),
        "items": [{"id": r.id, "created_at": r.created_at, "username": r.username, "actor": r.actor, "action": r.action, "ok": r.ok,
                   "source_lang": r.source_lang, "target_lang": r.target_lang, "chars": r.chars, "ref_id": r.ref_id, "details": r.details} for r in rows],
    }


@app.post("/api/admin/users/{user_id}/logout")
def admin_force_logout(user_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin_for_account)):
    """End every login of this account on all devices. The user can log in again; use Disable to prevent that."""
    user, admin_name = _find_user(db, user_id), admin.username
    username = user.username
    db.query(UserDB).filter(UserDB.id == user_id).update(
        {UserDB.session_version: func.coalesce(UserDB.session_version, 0) + 1}, synchronize_session=False)
    db.commit()
    _log_activity(user_id, username, "admin.force_logout", actor=admin_name)
    return {"message": f"@{username} is logged out on all devices."}


class PortalAccessBody(BaseModel):
    portal_admin: bool


@app.patch("/api/admin/users/{user_id}/portal")
def admin_set_portal_access(user_id: int, body: PortalAccessBody, db: Session = Depends(get_db), owner: UserDB = Depends(require_owner)):
    """Only the owner: make an account a co-admin, or end that. It takes effect with the account's next request."""
    target = _find_user(db, user_id)
    if _is_admin(target):
        raise HTTPException(status_code=400, detail="The owner always has the admin portal.")
    if body.portal_admin and target.is_active is False:
        raise HTTPException(status_code=400, detail="Enable the account first.")
    if bool(target.portal_admin) != body.portal_admin:
        target.portal_admin = body.portal_admin
        db.commit()
        db.refresh(target)
        _log_activity(target.id, target.username, "admin.portal_access", actor=owner.username,
                      details="given" if body.portal_admin else "removed")
    return _admin_user_out(db, target)


# ── groups ──────────────────────────────────────────────────────────────────
def _find_group(db: Session, group_id: int) -> UserGroupDB:
    group = db.query(UserGroupDB).filter(UserGroupDB.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    return group


def _group_out(group: UserGroupDB, members: int) -> dict:
    return {"id": group.id, "name": group.name, "description": group.description, "created_at": group.created_at, "member_count": members}


def _member_count(db: Session, group_id: int) -> int:
    return db.query(GroupMemberDB).filter(GroupMemberDB.group_id == group_id).count()


def _fill_group(group: UserGroupDB, body: GroupBody):
    name = " ".join(body.name.split())
    if not 1 <= len(name) <= 60:
        raise HTTPException(status_code=400, detail="The group name must have 1-60 characters.")
    group.name, group.name_key = name, name.lower()
    group.description = (body.description or "").strip()[:300] or None


def _commit_group(db: Session, message: str):
    """Commit; if something else changed the same data at the same moment, nothing is saved."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail=message)


@app.get("/api/admin/groups")
def admin_list_groups(db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    counts = dict(db.query(GroupMemberDB.group_id, func.count(GroupMemberDB.user_id)).group_by(GroupMemberDB.group_id).all())
    return {"groups": [_group_out(g, int(counts.get(g.id, 0))) for g in db.query(UserGroupDB).order_by(UserGroupDB.name_key).all()]}


@app.post("/api/admin/groups", status_code=201)
def admin_create_group(body: GroupBody, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    group = UserGroupDB(created_at=datetime.now(timezone.utc).isoformat())
    _fill_group(group, body)
    db.add(group)
    _commit_group(db, "A group with this name already exists.")
    out = _group_out(group, 0)
    _log_activity(admin.id, admin.username, "admin.group_create", ref_id=out["id"], details=out["name"])
    return out


@app.get("/api/admin/groups/{group_id}")
def admin_group_details(group_id: int, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    group = _find_group(db, group_id)
    members = (db.query(UserDB).join(GroupMemberDB, GroupMemberDB.user_id == UserDB.id)
               .filter(GroupMemberDB.group_id == group_id).order_by(func.lower(UserDB.username)).all())
    return {**_group_out(group, len(members)),
            "members": [{"id": u.id, "username": u.username, "email": u.email, "access_state": _access_state(u),
                         "access_policy_label": access_policy.label(u.access_policy)} for u in members]}


@app.patch("/api/admin/groups/{group_id}")
def admin_update_group(group_id: int, body: GroupBody, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    group = _find_group(db, group_id)
    old_name = group.name
    _fill_group(group, body)
    _commit_group(db, "A group with this name already exists.")
    out = _group_out(group, _member_count(db, group_id))
    _log_activity(admin.id, admin.username, "admin.group_update", ref_id=group_id,
                  details=f"{old_name} -> {out['name']}" if old_name != out["name"] else out["name"])
    return out


@app.delete("/api/admin/groups/{group_id}")
def admin_delete_group(group_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Delete the group only: its members and their data stay."""
    name = _find_group(db, group_id).name
    affected = {r[0] for r in db.query(FileShareRecipientDB.user_id).filter(FileShareRecipientDB.group_id == group_id)}
    ended = db.query(FileShareRecipientDB).filter(FileShareRecipientDB.group_id == group_id).delete(synchronize_session=False)
    db.query(AnnotationShareRecipientDB).filter(AnnotationShareRecipientDB.group_id == group_id).delete(synchronize_session=False)
    db.query(GroupMemberDB).filter(GroupMemberDB.group_id == group_id).delete(synchronize_session=False)
    db.query(UserGroupDB).filter(UserGroupDB.id == group_id).delete(synchronize_session=False)
    _commit_group(db, "The group was changed at the same time. Please try again.")
    _log_activity(admin.id, admin.username, "admin.group_delete", ref_id=group_id,
                  details=name + (f"; {ended} shared-file access(es) from this group ended" if ended else ""))
    for uid in affected:
        _stop_jobs_without_access(uid)
    return {"message": f"Group '{name}' deleted. Its members keep their accounts and data."}


@app.post("/api/admin/groups/{group_id}/members")
def admin_add_group_members(group_id: int, body: GroupMembersBody, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Add users. If one of them cannot be added, nobody is added."""
    name = _find_group(db, group_id).name
    wanted = set(body.user_ids)
    if not 1 <= len(wanted) <= 500:
        raise HTTPException(status_code=400, detail="Choose between 1 and 500 users.")
    users = db.query(UserDB).filter(UserDB.id.in_(wanted)).all()
    if len(users) != len(wanted):
        raise HTTPException(status_code=400, detail="One of these users no longer exists. Nobody was added.")
    if any(_is_admin(u) for u in users):
        raise HTTPException(status_code=400, detail="The admin cannot be a member of a group. Nobody was added.")
    present = {r[0] for r in db.query(GroupMemberDB.user_id).filter(GroupMemberDB.group_id == group_id)}
    added = sorted((u.id, u.username) for u in users if u.id not in present)
    now = datetime.now(timezone.utc).isoformat()
    for uid, _ in added:
        db.add(GroupMemberDB(group_id=group_id, user_id=uid, added_at=now))
    _commit_group(db, "The group was changed at the same time. Please try again.")
    admin_name = admin.username
    for uid, username in added:
        _log_activity(uid, username, "admin.group_add", actor=admin_name, ref_id=group_id, details=name)
    return {"added": len(added), "member_count": _member_count(db, group_id)}


@app.delete("/api/admin/groups/{group_id}/members/{user_id}")
def admin_remove_group_member(group_id: int, user_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    name, username = _find_group(db, group_id).name, _find_user(db, user_id).username
    removed = db.query(GroupMemberDB).filter(GroupMemberDB.group_id == group_id, GroupMemberDB.user_id == user_id).delete(synchronize_session=False)
    if not removed:
        db.rollback()
        raise HTTPException(status_code=404, detail="This user is not in the group.")
    # access that came through this group ends; access from other groups, direct shares or "all users" stays
    ended = db.query(FileShareRecipientDB).filter(FileShareRecipientDB.group_id == group_id, FileShareRecipientDB.user_id == user_id).delete(synchronize_session=False)
    db.query(AnnotationShareRecipientDB).filter(AnnotationShareRecipientDB.group_id == group_id, AnnotationShareRecipientDB.user_id == user_id).delete(
        synchronize_session=False)
    db.commit()
    _log_activity(user_id, username, "admin.group_remove", actor=admin.username, ref_id=group_id,
                  details=name + (f"; {ended} shared-file access(es) from this group ended" if ended else ""))
    if ended:
        _stop_jobs_without_access(user_id)
    return {"removed": 1, "member_count": _member_count(db, group_id)}


# =======================================================
# SHARED FILES: the admin's file library, and what each user may do with a shared file
# =======================================================
# Kept for good, unlike uploads in DOC_DIR (which are deleted after a few hours). Point FILE_DIR at a persistent volume and back it up
# together with the database.
FILE_DIR = Path(os.getenv("FILE_DIR", "").strip() or Path(__file__).resolve().parent / "shared_files")
FILE_DIR.mkdir(parents=True, exist_ok=True)
SHARED_PAGE_CHARS = 5000
MAX_SHARE_DAYS = 3650
_FILE_LOCK = threading.Lock()                       # one stored-size check and insert at a time, so the total cannot pass the limit


def _shared_limit_bytes() -> int:
    try:
        return int(float(os.getenv("SHARED_FILES_MAX_GB", "5")) * 1024 ** 3)
    except ValueError:
        return 5 * 1024 ** 3


def _file_paths(f: SharedFileDB) -> tuple:
    return FILE_DIR / f"{f.disk_name}.bin", FILE_DIR / f"{f.disk_name}.txt"


def _layout_path(f: SharedFileDB) -> Path:
    """Where the file's layout (doc_extract) is kept, if it has one; files uploaded before layouts existed have none."""
    return FILE_DIR / f"{f.disk_name}.layout"


def _read_layout(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except (OSError, ValueError):
        return None


def clean_file_dir() -> dict:
    """At startup: delete uploads that never finished (older than an hour). Files without a database row are only reported: if the server is
    pointed at another database by mistake, deleting them would destroy real files."""
    cutoff, removed, unknown = time.time() - 3600, 0, 0
    db = SessionLocal()
    try:
        known = {r[0] for r in db.query(SharedFileDB.disk_name)}
    except Exception as e:
        logger.warning(f"Could not check the shared files ({type(e).__name__})")
        return {"removed": 0, "unknown": 0}
    finally:
        db.close()
    for p in FILE_DIR.iterdir():
        try:
            if ".part" in p.name or ".upload" in p.name:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
                    removed += 1
            elif p.stem not in known:
                unknown += 1
        except OSError:
            pass
    if removed or unknown:
        logger.warning(f"Shared files folder: {removed} unfinished upload(s) removed; {unknown} file(s) without a database row kept (check FILE_DIR and the database).")
    return {"removed": removed, "unknown": unknown}


def _active_shares(db: Session, user_id: int, file_id: Optional[int] = None):
    """Shares that reach this user now: not revoked, not expired."""
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    q = (db.query(FileShareDB).join(FileShareRecipientDB, FileShareRecipientDB.share_id == FileShareDB.id)
         .filter(FileShareRecipientDB.user_id == user_id, FileShareDB.revoked_at.is_(None),
                 or_(FileShareDB.expires_at.is_(None), FileShareDB.expires_at > now)))
    if file_id is not None:
        q = q.filter(FileShareDB.file_id == file_id)
    return q.distinct().all()


def _shared_access(db: Session, user: UserDB, file_id: int) -> Optional[dict]:
    """What this user may do with this file now. Both the account and at least one active share must allow it; None = nothing."""
    perms = _permissions(user)
    if "shared.view" not in perms:
        return None
    shares = _active_shares(db, user.id, file_id)
    if not shares:
        return None
    ends = [s.expires_at for s in shares]
    return {
        "view": True,
        "analyze": any(s.can_analyze for s in shares) and "annotations.save" in perms and bool({"ner.run", "translate.run"} & perms),
        "download": any(s.can_download for s in shares) and "files.download" in perms,
        "expires_at": None if None in ends else max(ends),
        "shared_at": max(s.created_at for s in shares),
    }


def _file_for(db: Session, user: UserDB, file_id: int, need: str) -> tuple:
    """(file, access) if the user may do `need` (view | analyze | download). A file the user cannot see does not exist for them."""
    f = db.query(SharedFileDB).filter(SharedFileDB.id == file_id).first()
    access = _shared_access(db, user, file_id) if f else None
    if not access:
        raise HTTPException(status_code=404, detail="File not found.")
    if not access[need]:
        raise HTTPException(status_code=403, detail="You may not do this with this file. Please contact the administrator.")
    return f, access


def _file_out(f: SharedFileDB) -> dict:
    return {"id": f.id, "title": f.title, "description": f.description, "original_name": f.original_name, "size_bytes": f.size_bytes,
            "chars": f.chars, "has_text": f.has_text, "created_at": f.created_at}


def _download(f: SharedFileDB) -> FileResponse:
    original, _ = _file_paths(f)
    if not original.exists():
        raise HTTPException(status_code=410, detail="The stored file is missing. Please contact the administrator.")
    # always saved, never opened in the browser: an HTML file or a macro must not run as part of this site
    return FileResponse(original, media_type="application/octet-stream", filename=f.original_name,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


# ── what users see ──────────────────────────────────────────────────────────
class SharedAnalyzeRequest(BaseModel):
    source_lang: str = "auto"
    target_lang: Optional[str] = "fr"
    mode: Optional[str] = "both"


@app.get("/api/shared/files")
def list_shared_files(db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("shared.view"))):
    """Files shared with this user, newest share first. Other recipients are never shown."""
    ids = {s.file_id for s in _active_shares(db, current_user.id)}
    out = []
    for f in db.query(SharedFileDB).filter(SharedFileDB.id.in_(ids)).all() if ids else []:
        access = _shared_access(db, current_user, f.id)
        if access:
            out.append({**_file_out(f), "can_analyze": access["analyze"] and f.has_text and f.chars <= MAX_DOC_CHARS,
                        "can_download": access["download"], "expires_at": access["expires_at"], "shared_at": access["shared_at"]})
    return {"files": sorted(out, key=lambda x: x["shared_at"], reverse=True)}


@app.get("/api/shared/files/{file_id}/text")
def read_shared_file(file_id: int, page: int = 1, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("shared.view"))):
    """The text read from the file, in pages. The original file is never shown in the browser."""
    f, _ = _file_for(db, current_user, file_id, "view")
    if not f.has_text:
        raise HTTPException(status_code=400, detail="No text could be read from this file (for example a scanned PDF). It can only be downloaded, if the administrator allows it.")
    _, text_path = _file_paths(f)
    try:
        text = text_path.read_text(encoding="utf-8")
    except OSError:
        raise HTTPException(status_code=410, detail="The stored file is missing. Please contact the administrator.")
    pages = max(1, -(-len(text) // SHARED_PAGE_CHARS))
    page = max(1, min(page, pages))
    if page == 1:
        _log_activity(current_user.id, current_user.username, "shared.view", ref_id=f.id)
    return {"id": f.id, "title": f.title, "page": page, "pages": pages, "chars": len(text),
            "text": text[(page - 1) * SHARED_PAGE_CHARS: page * SHARED_PAGE_CHARS]}


@app.get("/api/shared/files/{file_id}/download")
def download_shared_file(file_id: int, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("shared.view", "files.download"))):
    f, _ = _file_for(db, current_user, file_id, "download")
    response = _download(f)
    _log_activity(current_user.id, current_user.username, "shared.download", ref_id=f.id)
    return response


@app.post("/api/shared/files/{file_id}/analyze", status_code=202)
def analyze_shared_file(file_id: int, req: SharedAnalyzeRequest, db: Session = Depends(get_db),
                        current_user: UserDB = Depends(require_permission("shared.view", "annotations.save"))):
    """Analyse a shared file like an uploaded document. The result, with the text, is saved in the user's own history and stays there when
    access to the file ends."""
    f, _ = _file_for(db, current_user, file_id, "analyze")
    if not f.has_text:
        raise HTTPException(status_code=400, detail="No text could be read from this file, so it cannot be analysed.")
    if f.chars > MAX_DOC_CHARS:
        raise HTTPException(status_code=413, detail=f"This file has {f.chars:,} characters of text; the limit for an analysis is {MAX_DOC_CHARS:,}.")
    _, text_path = _file_paths(f)
    doc_id = uuid.uuid4().hex                       # a private copy for this job, like an uploaded document (deleted after a few hours)
    try:
        (DOC_DIR / f"{doc_id}.txt").write_text(text_path.read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        raise HTTPException(status_code=410, detail="The stored file is missing. Please contact the administrator.")
    meta = {"user_id": current_user.id, "filename": f.original_name, "size": f.size_bytes, "chars": f.chars, "info": {}, "shared_file_id": f.id,
            "layout": _read_layout(_layout_path(f))}
    (DOC_DIR / f"{doc_id}.json").write_text(json.dumps(meta), encoding="utf-8")
    try:
        started = _start_document_job(current_user, doc_id, meta,
                                      DocumentAnalyzeRequest(source_lang=req.source_lang, target_lang=req.target_lang, mode=req.mode), shared_file_id=f.id)
    except Exception:
        for ext in (".txt", ".json"):
            (DOC_DIR / f"{doc_id}{ext}").unlink(missing_ok=True)
        raise
    _log_activity(current_user.id, current_user.username, "shared.analyze", ref_id=f.id, chars=f.chars)
    return started


# ── the admin's library ─────────────────────────────────────────────────────
class FileUpdate(BaseModel):
    title:       Optional[str] = None
    description: Optional[str] = None


class ShareBody(BaseModel):
    user_ids:     List[int] = []
    group_ids:    List[int] = []
    all_users:    bool = False
    can_analyze:  bool = False
    can_download: bool = False
    expires_on:   Optional[str] = None             # the last day of access (Indian time), e.g. 2026-12-31; empty = no end
    fingerprint:  Optional[str] = None             # from the preview: the list must not have changed


def _find_file(db: Session, file_id: int) -> SharedFileDB:
    f = db.query(SharedFileDB).filter(SharedFileDB.id == file_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="File not found.")
    return f


def _stored_bytes(db: Session) -> int:
    return int(db.query(func.coalesce(func.sum(SharedFileDB.size_bytes + SharedFileDB.text_bytes), 0)).scalar() or 0)


@app.get("/api/admin/files")
def admin_list_files(search: str = "", db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    q = db.query(SharedFileDB)
    if search.strip():
        like = f"%{search.strip().lower()}%"
        q = q.filter(or_(func.lower(SharedFileDB.title).like(like), func.lower(SharedFileDB.original_name).like(like)))
    files = q.order_by(SharedFileDB.id.desc()).all()
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    reach = dict(db.query(FileShareDB.file_id, func.count(func.distinct(FileShareRecipientDB.user_id)))
                 .join(FileShareRecipientDB, FileShareRecipientDB.share_id == FileShareDB.id)
                 .filter(FileShareDB.revoked_at.is_(None), or_(FileShareDB.expires_at.is_(None), FileShareDB.expires_at > now))
                 .group_by(FileShareDB.file_id).all())
    return {"files": [{**_file_out(f), "recipients": int(reach.get(f.id, 0))} for f in files],
            "stored_bytes": _stored_bytes(db), "limit_bytes": _shared_limit_bytes(), "max_file_bytes": MAX_UPLOAD_BYTES}


@app.post("/api/admin/files", status_code=201)
def admin_upload_file(file: UploadFile = File(...), title: str = Form(""), description: str = Form(""),
                      db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Keep a file for sharing. Its text is read now; if none can be read the file can only be downloaded."""
    name = Path(file.filename or "file").name[:200]
    try:
        ext = doc_extract.check_supported(name)
    except doc_extract.ExtractionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    disk = uuid.uuid4().hex
    upload, original, text_file = FILE_DIR / f"{disk}.upload{ext}", FILE_DIR / f"{disk}.bin", FILE_DIR / f"{disk}.txt"
    keep = False
    try:
        size = 0
        with open(upload, "wb") as out:
            while True:
                buf = file.file.read(1024 * 1024)
                if not buf:
                    break
                size += len(buf)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail=f"File too large (max {MAX_UPLOAD_MB} MB).")
                out.write(buf)
        if size == 0:
            raise HTTPException(status_code=400, detail="The file is empty.")
        layout = None
        try:
            text, _info, layout = doc_extract.extract_with_layout(upload, name)
        except doc_extract.ExtractionError:
            text = ""
        text_bytes = len(text.encode("utf-8"))
        part = FILE_DIR / f"{disk}.txt.part"
        part.write_text(text, encoding="utf-8")
        with _FILE_LOCK:
            if _stored_bytes(db) + size + text_bytes > _shared_limit_bytes():
                raise HTTPException(status_code=413, detail="The storage limit for shared files is reached. Delete files you no longer need, "
                                                            "or raise SHARED_FILES_MAX_GB on the server.")
            os.replace(upload, original)
            os.replace(part, text_file)
            if layout:
                (FILE_DIR / f"{disk}.layout").write_text(json.dumps(layout, separators=(",", ":")), encoding="utf-8")
            row = SharedFileDB(disk_name=disk, title=(" ".join(title.split()) or Path(name).stem or name)[:120],
                               description=description.strip()[:500] or None, original_name=name, size_bytes=size,
                               text_bytes=text_bytes, chars=len(text), has_text=bool(text.strip()), uploaded_by=admin.username,
                               created_at=datetime.now(timezone.utc).isoformat())
            db.add(row)
            db.commit()
            keep = True
    finally:
        if not keep:                                # nothing half-finished stays behind
            db.rollback()
            for p in (upload, original, text_file, FILE_DIR / f"{disk}.txt.part", FILE_DIR / f"{disk}.layout"):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
    db.refresh(row)
    out = {**_file_out(row), "recipients": 0}
    _log_activity(admin.id, admin.username, "admin.file_upload", ref_id=row.id, chars=row.chars)
    return out


@app.get("/api/admin/files/{file_id}")
def admin_file_details(file_id: int, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    """The file, every share of it, and who can use it now (with what each person may really do)."""
    f = _find_file(db, file_id)
    shares = db.query(FileShareDB).filter(FileShareDB.file_id == file_id).order_by(FileShareDB.id.desc()).all()
    rows = (db.query(FileShareRecipientDB, UserDB).join(UserDB, UserDB.id == FileShareRecipientDB.user_id)
            .filter(FileShareRecipientDB.share_id.in_([s.id for s in shares])).all()) if shares else []
    groups = {g.id: g.name for g in db.query(UserGroupDB).all()}
    people: dict = {}
    for r, u in rows:
        entry = people.setdefault(u.id, {"user": u, "via": set()})
        entry["via"].add("all users" if r.source_key == "all" else "chosen" if r.source_key == "user" else f"group: {groups.get(r.group_id, '(deleted)')}")
    recipients = []
    for uid, entry in people.items():
        access = _shared_access(db, entry["user"], file_id)
        recipients.append({"id": uid, "username": entry["user"].username, "via": sorted(entry["via"]),
                           "can_view": bool(access), "can_analyze": bool(access and access["analyze"]), "can_download": bool(access and access["download"])})
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    return {**_file_out(f), "uploaded_by": f.uploaded_by,
            "shares": [{"id": s.id, "can_analyze": s.can_analyze, "can_download": s.can_download, "expires_at": s.expires_at,
                        "recipient_count": s.recipient_count, "created_by": s.created_by, "created_at": s.created_at, "revoked_at": s.revoked_at,
                        "active": s.revoked_at is None and (s.expires_at is None or s.expires_at > now)} for s in shares],
            "recipients": sorted(recipients, key=lambda x: x["username"].lower())}


@app.patch("/api/admin/files/{file_id}")
def admin_update_file(file_id: int, body: FileUpdate, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    f = _find_file(db, file_id)
    if body.title is not None:
        title = " ".join(body.title.split())
        if not 1 <= len(title) <= 120:
            raise HTTPException(status_code=400, detail="The title must have 1-120 characters.")
        f.title = title
    if body.description is not None:
        f.description = body.description.strip()[:500] or None
    db.commit()
    db.refresh(f)
    _log_activity(admin.id, admin.username, "admin.file_update", ref_id=file_id)
    return _file_out(f)


@app.delete("/api/admin/files/{file_id}")
def admin_delete_file(file_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Delete the file and every share of it. Results that users already saved from it stay in their history."""
    f = _find_file(db, file_id)
    paths = (*_file_paths(f), _layout_path(f))
    share_ids = [r[0] for r in db.query(FileShareDB.id).filter(FileShareDB.file_id == file_id)]
    affected = {r[0] for r in db.query(FileShareRecipientDB.user_id).filter(FileShareRecipientDB.share_id.in_(share_ids))} if share_ids else set()
    if share_ids:
        db.query(FileShareRecipientDB).filter(FileShareRecipientDB.share_id.in_(share_ids)).delete(synchronize_session=False)
        db.query(FileShareDB).filter(FileShareDB.id.in_(share_ids)).delete(synchronize_session=False)
    db.delete(f)
    db.commit()
    for p in paths:
        try:
            p.unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"Could not delete a stored file ({type(e).__name__}); it is reported at the next start")
    _log_activity(admin.id, admin.username, "admin.file_delete", ref_id=file_id, details=f"{len(affected)} user(s) lost access")
    for uid in affected:
        _stop_jobs_without_access(uid)
    return {"message": "File deleted.", "users_lost_access": len(affected)}


@app.get("/api/admin/files/{file_id}/download")
def admin_download_file(file_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    f = _find_file(db, file_id)
    response = _download(f)
    _log_activity(admin.id, admin.username, "admin.file_download", ref_id=file_id)
    return response


def _last_day_utc(value: Optional[str], what: str) -> Optional[str]:
    """A last day chosen in Indian time (e.g. 2026-12-31), as the UTC moment it ends. Empty = no last day."""
    if not (value or "").strip():
        return None
    try:
        last = date.fromisoformat(value.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Use a date like 2026-12-31 for {what}.")
    today = datetime.now(IST).date()
    if not today <= last <= today + timedelta(days=MAX_SHARE_DAYS):
        raise HTTPException(status_code=400, detail=f"The last day must be between today and {MAX_SHARE_DAYS} days from now.")
    return datetime.combine(last + timedelta(days=1), day_time.min, IST).astimezone(timezone.utc).isoformat(timespec="microseconds")


def _collect_recipients(db: Session, user_ids: List[int], group_ids: List[int], all_users: bool) -> tuple:
    """(sources, groups, accounts) for a choice of users, groups and/or all users: why each account is in it, the group names, the accounts."""
    if not (user_ids or group_ids or all_users):
        raise HTTPException(status_code=400, detail="Choose at least one user, a group or all users.")
    if len(set(user_ids)) > 1000 or len(set(group_ids)) > 200:
        raise HTTPException(status_code=400, detail="Too many users or groups at once.")
    sources: dict = {}
    users = {u.id: u for u in db.query(UserDB).filter(UserDB.id.in_(set(user_ids))).all()} if user_ids else {}
    if len(users) != len(set(user_ids)):
        raise HTTPException(status_code=400, detail="One of the chosen users no longer exists. Please choose again.")
    for uid in users:
        sources.setdefault(uid, set()).add(("user", None))
    groups = {}
    if group_ids:
        groups = {g.id: g.name for g in db.query(UserGroupDB).filter(UserGroupDB.id.in_(set(group_ids))).all()}
        if len(groups) != len(set(group_ids)):
            raise HTTPException(status_code=400, detail="One of the chosen groups no longer exists. Please choose again.")
        for gid, uid in db.query(GroupMemberDB.group_id, GroupMemberDB.user_id).filter(GroupMemberDB.group_id.in_(groups)).all():
            sources.setdefault(uid, set()).add((f"group:{gid}", gid))
    if all_users:
        for (uid,) in db.query(UserDB.id).all():
            sources.setdefault(uid, set()).add(("all", None))
    everyone = {u.id: u for u in db.query(UserDB).filter(UserDB.id.in_(set(sources))).all()} if sources else {}
    return sources, groups, everyone


def _plan_share(db: Session, f: SharedFileDB, body: ShareBody) -> dict:
    """Who would get this share, who cannot, and who could only view. The same answer for the same data, so a send can check that
    nothing changed since the preview."""
    sources, groups, everyone = _collect_recipients(db, body.user_ids, body.group_ids, body.all_users)
    expires_at = _last_day_utc(body.expires_on, "the last day of access")
    recipients, excluded, limited = [], [], []
    for uid in sorted(everyone, key=lambda i: everyone[i].username.lower()):
        u = everyone[uid]
        if _is_admin(u):
            if ("user", None) in sources[uid]:
                excluded.append({"id": uid, "username": u.username, "reason": "The admin sees every file."})
            continue                                # "all users" and groups never include the admin
        perms, state = _permissions(u), _access_state(u)
        if "shared.view" not in perms:
            reason = {"pending": "Waiting for approval", "disabled": "Disabled", "expired": "Rented ID expired", "suspended": "Rented ID suspended",
                      "revoked": "Rented ID revoked"}.get(state, "No permission to see shared items")
            excluded.append({"id": uid, "username": u.username, "reason": reason})
            continue
        via = sorted("chosen" if k == "user" else "all users" if k == "all" else f"group: {groups[g]}" for k, g in sources[uid])
        recipients.append({"id": uid, "username": u.username, "via": via, "sources": sorted(sources[uid], key=lambda s: s[0])})
        missing = []
        if body.can_analyze and not ("annotations.save" in perms and {"ner.run", "translate.run"} & perms):
            missing.append("cannot analyse (account policy)")
        if body.can_download and "files.download" not in perms:
            missing.append("cannot download (Download is off for the account)")
        if missing:
            limited.append({"id": uid, "username": u.username, "reason": "; ".join(missing)})
    digest = hashlib.sha256(json.dumps([f.id, body.can_analyze, body.can_download, expires_at,
                                        [[r["id"], r["sources"]] for r in recipients], [e["id"] for e in excluded]], default=str).encode()).hexdigest()
    return {"recipients": recipients, "excluded": excluded, "limited": limited, "expires_at": expires_at, "fingerprint": digest}


def _public_plan(plan: dict) -> dict:
    return {"recipients": [{k: r[k] for k in ("id", "username", "via")} for r in plan["recipients"]],
            "excluded": plan["excluded"], "limited": plan["limited"], "expires_at": plan["expires_at"], "fingerprint": plan["fingerprint"]}


@app.post("/api/admin/files/{file_id}/share/preview")
def admin_preview_share(file_id: int, body: ShareBody, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    return _public_plan(_plan_share(db, _find_file(db, file_id), body))


@app.post("/api/admin/files/{file_id}/share", status_code=201)
def admin_share_file(file_id: int, body: ShareBody, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Send the file exactly to the people the preview showed. Users who join later do not get it."""
    f = _find_file(db, file_id)
    plan = _plan_share(db, f, body)
    if body.fingerprint != plan["fingerprint"]:
        raise HTTPException(status_code=409, detail="The list of recipients changed since the preview. Please look at the new preview and send again.")
    if not plan["recipients"]:
        raise HTTPException(status_code=400, detail="Nobody in this choice can receive the file.")
    now = datetime.now(timezone.utc).isoformat()
    share = FileShareDB(file_id=file_id, can_analyze=body.can_analyze, can_download=body.can_download, expires_at=plan["expires_at"],
                        recipient_count=len(plan["recipients"]), created_by=admin.username, created_at=now)
    db.add(share)
    db.flush()
    for r in plan["recipients"]:
        for key, gid in r["sources"]:
            db.add(FileShareRecipientDB(share_id=share.id, user_id=r["id"], source_key=key, group_id=gid, added_at=now))
    db.commit()
    rights = "view" + (" + analyse" if body.can_analyze else "") + (" + download" if body.can_download else "")
    admin_name = admin.username
    for r in plan["recipients"]:
        _log_activity(r["id"], r["username"], "admin.file_share", actor=admin_name, ref_id=file_id,
                      details=f"share #{share.id}: {rights}" + (f", until {body.expires_on}" if body.expires_on else ""))
    return {"share_id": share.id, "recipients": len(plan["recipients"]), "excluded": len(plan["excluded"])}


@app.post("/api/admin/file-shares/{share_id}/revoke")
def admin_revoke_share(share_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """End one share for all its recipients. Other shares of the same file stay."""
    share = db.query(FileShareDB).filter(FileShareDB.id == share_id).first()
    if not share:
        raise HTTPException(status_code=404, detail="Share not found.")
    if share.revoked_at:
        return {"message": "This share has already ended."}
    share.revoked_at = datetime.now(timezone.utc).isoformat()
    people = {r[0]: r[1] for r in db.query(UserDB.id, UserDB.username).join(FileShareRecipientDB, FileShareRecipientDB.user_id == UserDB.id)
              .filter(FileShareRecipientDB.share_id == share_id)}
    db.commit()
    for uid, name in people.items():
        _log_activity(uid, name, "admin.file_unshare", actor=admin.username, ref_id=share.file_id, details=f"share #{share_id} ended")
        _stop_jobs_without_access(uid)
    return {"message": "Share ended.", "users": len(people)}


@app.delete("/api/admin/files/{file_id}/recipients/{user_id}")
def admin_remove_file_recipient(file_id: int, user_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """End every share of this file for one person (direct, through groups and through "all users")."""
    _find_file(db, file_id)
    username = _find_user(db, user_id).username
    share_ids = [r[0] for r in db.query(FileShareDB.id).filter(FileShareDB.file_id == file_id)]
    removed = db.query(FileShareRecipientDB).filter(FileShareRecipientDB.share_id.in_(share_ids), FileShareRecipientDB.user_id == user_id).delete(
        synchronize_session=False) if share_ids else 0
    db.commit()
    if not removed:
        raise HTTPException(status_code=404, detail="This user has no share of this file.")
    _log_activity(user_id, username, "admin.file_unshare", actor=admin.username, ref_id=file_id, details="all shares of this file ended for this user")
    _stop_jobs_without_access(user_id)
    return {"message": f"@{username} can no longer use this file."}


# =======================================================
# TASKS: the admin gives users work on a text (entities and/or a translation), checks it, and approves it or sends it back
# =======================================================
TASK_MAX_CHARS = 100_000            # a person checks a task by hand; a longer text is split into several tasks
TASK_MAX_ENTITIES = 20_000
TASK_KINDS = ("ner", "translate", "both")
TASK_STATES = ("assigned", "in_progress", "submitted", "returned", "approved")
TASK_WORKABLE = ("assigned", "in_progress", "returned")
_TASK_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,19}$")
_STATE_REASONS = {"pending": "Waiting for approval", "disabled": "Disabled", "expired": "Rented ID expired", "suspended": "Rented ID suspended",
                  "revoked": "Rented ID revoked"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _task_needs(kind: str) -> set:
    """What an account needs to work on a task of this kind. A task gives no permission of its own."""
    need = {"tasks.work", "annotations.save"}
    if kind in ("ner", "both"):
        need.add("ner.run")
    if kind in ("translate", "both"):
        need.add("translate.run")
    return need


class TaskCreate(BaseModel):
    title:          str
    instructions:   str = ""
    kind:           str = "ner"
    source_lang:    str = "auto"
    target_lang:    Optional[str] = None
    text:           Optional[str] = None
    shared_file_id: Optional[int] = None
    due_on:         Optional[str] = None


class TaskUpdate(BaseModel):
    title:        Optional[str] = None
    instructions: Optional[str] = None
    due_on:       Optional[str] = None            # "" removes the last day


class TaskAssignBody(BaseModel):
    user_ids:    List[int] = []
    group_ids:   List[int] = []
    all_users:   bool = False
    fingerprint: Optional[str] = None


class TaskDraft(BaseModel):
    version:     int
    translation: Optional[str] = None
    entities:    Optional[List[dict]] = None


class TaskSubmit(BaseModel):
    version: int


class TaskReview(BaseModel):
    comment: str = ""


def _task_out(t: TaskDB) -> dict:
    return {"id": t.id, "title": t.title, "instructions": t.instructions, "kind": t.kind, "source_lang": t.source_lang, "target_lang": t.target_lang,
            "chars": t.chars, "shared_file_id": t.shared_file_id, "due_on": t.due_on, "due_at": t.due_at, "created_at": t.created_at,
            "cancelled_at": t.cancelled_at}


def _task_job(assignment_id: int) -> Optional[dict]:
    """The analysis running for this task now, if any."""
    with JOBS_LOCK:
        for j in JOBS.values():
            if j.get("task_assignment_id") == assignment_id and j["status"] in ACTIVE_JOB_STATES:
                return {k: j.get(k) for k in ("id", "status", "stage", "progress")}
    return None


def _assignment_out(a: TaskAssignmentDB, t: TaskDB, work: bool = False, task: bool = True) -> dict:
    entities = json.loads(a.draft_entities) if a.draft_entities else None
    out = {"id": a.id, "status": a.status, "late": bool(a.late), "via": a.via,
           "overdue": bool(t.due_at and a.status in TASK_WORKABLE and _utc_now() > t.due_at),
           "assigned_at": a.assigned_at, "started_at": a.started_at, "saved_at": a.saved_at, "submitted_at": a.submitted_at,
           "reviewed_at": a.reviewed_at, "review_comment": a.review_comment, "annotation_id": a.annotation_id, "version": a.draft_version or 0,
           "entity_count": len(entities) if entities is not None else None, "translation_chars": len(a.draft_translation or ""),
           "job": _task_job(a.id)}
    if task:
        out["task"] = _task_out(t)
    if work:
        out["entities"] = entities
        out["translation"] = a.draft_translation
    return out


def _clean_task_entities(text: str, items: list) -> list:
    """Check entities sent by the user against the task text. One without a place is put at the first occurrence of its word that is not
    taken yet."""
    if len(items) > TASK_MAX_ENTITIES:
        raise HTTPException(status_code=413, detail=f"A task can have at most {TASK_MAX_ENTITIES:,} entities.")
    out, taken = [], set()
    placed = lambda e: type(e.get("start")) is int and type(e.get("end")) is int     # noqa: E731
    for e in sorted(items, key=lambda e: not placed(e)):     # entities with a place first, so a new one does not take their place
        word, label = e.get("word"), e.get("entity_group")
        if not isinstance(word, str) or not word.strip() or len(word) > 200:
            raise HTTPException(status_code=400, detail="Each entity needs a word of 1-200 characters.")
        if not isinstance(label, str) or not _TASK_LABEL_RE.match(label):
            raise HTTPException(status_code=400, detail="A label has 1-20 letters, digits, _ or - and starts with a letter (for example PER).")
        if placed(e):
            start, end = e["start"], e["end"]
            if not 0 <= start < end <= len(text) or text[start:end] != word:
                raise HTTPException(status_code=400, detail=f"'{word[:40]}' is not at the given place in the task text.")
        else:
            start = text.find(word)
            while start != -1 and (start, start + len(word)) in taken:
                start = text.find(word, start + 1)
            if start == -1:
                raise HTTPException(status_code=400, detail=f"'{word[:40]}' is not in the task text, or every place of it is already marked.")
            end = start + len(word)
        item = {"word": word, "entity_group": label, "start": start, "end": end}
        score = e.get("score")
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            item["score"] = round(float(score), 4)
        else:
            item["manual"] = True
        if e.get("doubt") is True:                       # the person is not sure (Doubt in the editor); the admin sees it
            item["doubt"] = True
        taken.add((start, end))
        out.append(item)
    return sorted(out, key=lambda x: (x["start"], x["end"]))


def _task_job_finished(job: dict, annotation_id: int, translated: Optional[str], entities: Optional[list]) -> bool:
    """A task's analysis finished: its result becomes the user's draft, unless the work was submitted or removed meanwhile."""
    db = SessionLocal()
    try:
        a = db.get(TaskAssignmentDB, job["task_assignment_id"])
        if a is None or a.user_id != job["user_id"] or a.status not in TASK_WORKABLE:
            return False
        if translated is not None:
            a.draft_translation = translated
        if entities is not None:
            a.draft_entities = json.dumps([{k: e[k] for k in ("word", "entity_group", "start", "end", "score") if k in e}
                                           for e in entities[:TASK_MAX_ENTITIES]], ensure_ascii=False)
        a.job_id, a.annotation_id = job["id"], annotation_id
        a.draft_version = (a.draft_version or 0) + 1
        a.saved_at = _utc_now()
        a.started_at = a.started_at or a.saved_at
        if a.status == "assigned":
            a.status = "in_progress"
        db.commit()
        return True
    except Exception as e:
        db.rollback()
        logger.warning(f"Could not put a task result into the task ({type(e).__name__})")
        return False
    finally:
        db.close()


# ── what users see ──────────────────────────────────────────────────────────
def _my_assignment(db: Session, user: UserDB, assignment_id: int) -> tuple:
    """(assignment, task) if it is this user's and the task is not cancelled. The account must still allow the work."""
    a = db.get(TaskAssignmentDB, assignment_id)
    t = db.get(TaskDB, a.task_id) if a else None
    if a is None or a.user_id != user.id or t is None or t.cancelled_at:
        raise HTTPException(status_code=404, detail="Task not found.")
    _check_permissions(user, *_task_needs(t.kind))
    return a, t


@app.get("/api/tasks")
def list_my_tasks(db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("tasks.work"))):
    """The user's tasks: work sent back first, then open work, then submitted and approved work."""
    rows = (db.query(TaskAssignmentDB, TaskDB).join(TaskDB, TaskDB.id == TaskAssignmentDB.task_id)
            .filter(TaskAssignmentDB.user_id == current_user.id, TaskDB.cancelled_at.is_(None)).order_by(TaskAssignmentDB.id.desc()).all())
    order = {"returned": 0, "assigned": 1, "in_progress": 1, "submitted": 2, "approved": 3}
    return {"tasks": sorted((_assignment_out(a, t) for a, t in rows), key=lambda x: order.get(x["status"], 9))}


@app.get("/api/tasks/{assignment_id}")
def get_my_task(assignment_id: int, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("tasks.work"))):
    a, t = _my_assignment(db, current_user, assignment_id)
    return _assignment_out(a, t, work=True)


@app.get("/api/tasks/{assignment_id}/text")
def read_my_task_text(assignment_id: int, page: int = 1, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("tasks.work"))):
    """The task text in pages, while the task is open. After approval the result is in the user's History."""
    a, t = _my_assignment(db, current_user, assignment_id)
    if a.status == "approved":
        raise HTTPException(status_code=403, detail="This task is approved and closed. Its result is in your History.")
    pages = max(1, -(-len(t.text) // SHARED_PAGE_CHARS))
    page = max(1, min(page, pages))
    if page == 1:
        _log_activity(current_user.id, current_user.username, "task.view", ref_id=t.id)
    return {"page": page, "pages": pages, "chars": len(t.text), "page_chars": SHARED_PAGE_CHARS,
            "text": t.text[(page - 1) * SHARED_PAGE_CHARS: page * SHARED_PAGE_CHARS]}


@app.post("/api/tasks/{assignment_id}/run", status_code=202)
def run_my_task(assignment_id: int, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("tasks.work", "annotations.save"))):
    """Analyse the task text as the task says (kind and languages). Usage counts like any analysis; the result also goes to the History."""
    a, t = _my_assignment(db, current_user, assignment_id)
    if a.status not in TASK_WORKABLE:
        raise HTTPException(status_code=409, detail="This task was submitted. It can be changed only if the admin sends it back.")
    doc_id = uuid.uuid4().hex
    meta = {"user_id": current_user.id, "filename": f"Task: {t.title}"[:200], "size": len(t.text.encode("utf-8")), "chars": t.chars, "info": {}}
    try:
        with open(DOC_DIR / f"{doc_id}.txt", "w", encoding="utf-8", newline="") as out:      # exactly the task text: entity places refer to it
            out.write(t.text)
        (DOC_DIR / f"{doc_id}.json").write_text(json.dumps(meta), encoding="utf-8")
        started = _start_document_job(current_user, doc_id, meta, DocumentAnalyzeRequest(source_lang=t.source_lang, target_lang=t.target_lang or "fr",
                                                                                          mode=t.kind), task_assignment_id=a.id)
    except Exception:
        for ext in (".txt", ".json"):
            (DOC_DIR / f"{doc_id}{ext}").unlink(missing_ok=True)
        raise
    db.query(TaskAssignmentDB).filter(TaskAssignmentDB.id == a.id).update(
        {TaskAssignmentDB.job_id: started["job_id"], TaskAssignmentDB.started_at: a.started_at or _utc_now(),
         TaskAssignmentDB.status: "in_progress" if a.status == "assigned" else a.status}, synchronize_session=False)
    db.commit()
    _log_activity(current_user.id, current_user.username, "task.run", ref_id=t.id, chars=t.chars)
    return started


@app.put("/api/tasks/{assignment_id}/draft")
def save_my_task(assignment_id: int, body: TaskDraft, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("tasks.work"))):
    """Save the user's corrections. The version must be the one the page loaded, so an older window cannot overwrite newer work."""
    a, t = _my_assignment(db, current_user, assignment_id)
    if a.status not in TASK_WORKABLE:
        raise HTTPException(status_code=409, detail="This task was submitted. It can be changed only if the admin sends it back.")
    if _task_job(a.id):
        raise HTTPException(status_code=409, detail="Wait until the analysis is finished.")
    values = {}
    if body.translation is not None:
        if t.kind == "ner":
            raise HTTPException(status_code=400, detail="This task has no translation.")
        if len(body.translation) > 4 * TASK_MAX_CHARS:
            raise HTTPException(status_code=413, detail="The translation is too long.")
        values[TaskAssignmentDB.draft_translation] = body.translation
    if body.entities is not None:
        if t.kind == "translate":
            raise HTTPException(status_code=400, detail="This task has no entities.")
        values[TaskAssignmentDB.draft_entities] = json.dumps(_clean_task_entities(t.text, body.entities), ensure_ascii=False)
    if not values:
        raise HTTPException(status_code=400, detail="Nothing to save.")
    now = _utc_now()
    values.update({TaskAssignmentDB.draft_version: TaskAssignmentDB.draft_version + 1, TaskAssignmentDB.saved_at: now,
                   TaskAssignmentDB.started_at: a.started_at or now, TaskAssignmentDB.status: "in_progress" if a.status == "assigned" else a.status})
    changed = db.query(TaskAssignmentDB).filter(TaskAssignmentDB.id == a.id, TaskAssignmentDB.draft_version == body.version,
                                                TaskAssignmentDB.status == a.status).update(values, synchronize_session=False)
    db.commit()
    if not changed:
        raise HTTPException(status_code=409, detail="Your work changed in the meantime (another window, or an analysis finished). Please reload the task.")
    _log_activity(current_user.id, current_user.username, "task.save", ref_id=t.id)
    db.refresh(a)
    return _assignment_out(a, t, work=True)


@app.post("/api/tasks/{assignment_id}/submit")
def submit_my_task(assignment_id: int, body: TaskSubmit, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("tasks.work"))):
    a, t = _my_assignment(db, current_user, assignment_id)
    if a.status not in TASK_WORKABLE:
        raise HTTPException(status_code=409, detail="This task was already submitted.")
    if _task_job(a.id):
        raise HTTPException(status_code=409, detail="Wait until the analysis is finished.")
    if (t.kind in ("ner", "both") and a.draft_entities is None) or (t.kind in ("translate", "both") and not (a.draft_translation or "").strip()):
        raise HTTPException(status_code=400, detail="Run the task first (or add your work), then submit it.")
    now = _utc_now()
    late = bool(t.due_at and now > t.due_at)
    changed = db.query(TaskAssignmentDB).filter(TaskAssignmentDB.id == a.id, TaskAssignmentDB.draft_version == body.version,
                                                TaskAssignmentDB.status.in_(TASK_WORKABLE)).update(
        {TaskAssignmentDB.status: "submitted", TaskAssignmentDB.submitted_at: now, TaskAssignmentDB.late: late}, synchronize_session=False)
    db.commit()
    if not changed:
        raise HTTPException(status_code=409, detail="Your work changed in the meantime (another window, or an analysis finished). Please reload the task.")
    _log_activity(current_user.id, current_user.username, "task.submit", ref_id=t.id, details="late" if late else None)
    return {"status": "submitted", "late": late}


# ── the admin's side ────────────────────────────────────────────────────────
def _find_task(db: Session, task_id: int) -> TaskDB:
    t = db.get(TaskDB, task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Task not found.")
    return t


def _find_assignment(db: Session, assignment_id: int) -> tuple:
    a = db.get(TaskAssignmentDB, assignment_id)
    if a is None:
        raise HTTPException(status_code=404, detail="This user does not have this task.")
    return a, db.get(TaskDB, a.task_id), db.get(UserDB, a.user_id)


@app.get("/api/admin/tasks")
def admin_list_tasks(search: str = "", db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    q = db.query(TaskDB)
    if search.strip():
        q = q.filter(func.lower(TaskDB.title).like(f"%{search.strip().lower()}%"))
    tasks = q.order_by(TaskDB.id.desc()).all()
    counts: dict = {}
    for tid, state, late, n in (db.query(TaskAssignmentDB.task_id, TaskAssignmentDB.status, TaskAssignmentDB.late, func.count(TaskAssignmentDB.id))
                                .group_by(TaskAssignmentDB.task_id, TaskAssignmentDB.status, TaskAssignmentDB.late).all()):
        c = counts.setdefault(tid, {**{s: 0 for s in TASK_STATES}, "late": 0, "total": 0})
        c[state] = c.get(state, 0) + n
        c["total"] += n
        c["late"] += n if late else 0
    empty = {**{s: 0 for s in TASK_STATES}, "late": 0, "total": 0}
    return {"tasks": [{**_task_out(t), "counts": counts.get(t.id, empty)} for t in tasks], "max_chars": TASK_MAX_CHARS}


@app.post("/api/admin/tasks", status_code=201)
def admin_create_task(body: TaskCreate, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    title = " ".join(body.title.split())
    if not 1 <= len(title) <= 120:
        raise HTTPException(status_code=400, detail="The title must have 1-120 characters.")
    instructions = body.instructions.strip()
    if len(instructions) > 2000:
        raise HTTPException(status_code=400, detail="The instructions can have at most 2,000 characters.")
    kind = (body.kind or "").strip().lower()
    if kind not in TASK_KINDS:
        raise HTTPException(status_code=400, detail="Choose what to do: ner, translate or both.")
    target = (body.target_lang or "").strip()[:16] or None
    if kind != "ner" and not target:
        raise HTTPException(status_code=400, detail="Choose the language to translate into.")
    if (body.text is None) == (body.shared_file_id is None):
        raise HTTPException(status_code=400, detail="Give the task a text, or choose a file from the library (not both).")
    if body.shared_file_id is not None:
        f = _find_file(db, body.shared_file_id)
        if not f.has_text:
            raise HTTPException(status_code=400, detail="No text could be read from this file, so it cannot be a task.")
        try:
            text = _file_paths(f)[1].read_text(encoding="utf-8")
        except OSError:
            raise HTTPException(status_code=410, detail="The stored file is missing.")
    else:
        text = body.text
    text = text.replace("\r\n", "\n").replace("\r", "\n")       # one kind of line end, so entity places stay right
    if not text.strip():
        raise HTTPException(status_code=400, detail="The task text is empty.")
    if len(text) > TASK_MAX_CHARS:
        raise HTTPException(status_code=413, detail=f"The text has {len(text):,} characters; a task can have at most {TASK_MAX_CHARS:,}. "
                                                    "Split it into several tasks.")
    due_at = _last_day_utc(body.due_on, "the last day")
    t = TaskDB(title=title, instructions=instructions or None, kind=kind, source_lang=(body.source_lang or "auto").strip()[:16] or "auto",
               target_lang=target if kind != "ner" else None, text=text, chars=len(text), shared_file_id=body.shared_file_id,
               due_on=body.due_on.strip() if due_at else None, due_at=due_at, created_by=admin.username, created_at=_utc_now())
    db.add(t)
    db.commit()
    db.refresh(t)
    _log_activity(admin.id, admin.username, "admin.task_create", ref_id=t.id, chars=t.chars)
    return _task_out(t)


@app.get("/api/admin/tasks/{task_id}")
def admin_task_details(task_id: int, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    t = _find_task(db, task_id)
    rows = (db.query(TaskAssignmentDB, UserDB).join(UserDB, UserDB.id == TaskAssignmentDB.user_id)
            .filter(TaskAssignmentDB.task_id == task_id).all())
    people = [{**_assignment_out(a, t, task=False), "user_id": u.id, "username": u.username} for a, u in rows]
    return {**_task_out(t), "created_by": t.created_by, "text_preview": t.text[:1000],
            "assignments": sorted(people, key=lambda x: x["username"].lower())}


@app.patch("/api/admin/tasks/{task_id}")
def admin_update_task(task_id: int, body: TaskUpdate, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Title, instructions and the last day can change; the text and the kind cannot (work may have started)."""
    t = _find_task(db, task_id)
    if body.title is not None:
        title = " ".join(body.title.split())
        if not 1 <= len(title) <= 120:
            raise HTTPException(status_code=400, detail="The title must have 1-120 characters.")
        t.title = title
    if body.instructions is not None:
        if len(body.instructions.strip()) > 2000:
            raise HTTPException(status_code=400, detail="The instructions can have at most 2,000 characters.")
        t.instructions = body.instructions.strip() or None
    if body.due_on is not None:
        t.due_at = _last_day_utc(body.due_on, "the last day")
        t.due_on = body.due_on.strip() if t.due_at else None
    db.commit()
    db.refresh(t)
    _log_activity(admin.id, admin.username, "admin.task_update", ref_id=task_id)
    return _task_out(t)


def _task_people(db: Session, task_id: int) -> list:
    return db.query(UserDB.id, UserDB.username).join(TaskAssignmentDB, TaskAssignmentDB.user_id == UserDB.id).filter(TaskAssignmentDB.task_id == task_id).all()


@app.post("/api/admin/tasks/{task_id}/cancel")
def admin_cancel_task(task_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Users no longer see the task and running analyses stop. Results already in their History stay."""
    t = _find_task(db, task_id)
    if t.cancelled_at:
        return {"message": "This task was already cancelled."}
    t.cancelled_at = _utc_now()
    people = _task_people(db, task_id)
    db.commit()
    for uid, name in people:
        _log_activity(uid, name, "admin.task_cancel", actor=admin.username, ref_id=task_id)
        _stop_jobs_without_access(uid)
    return {"message": "Task cancelled.", "users": len(people)}


@app.delete("/api/admin/tasks/{task_id}")
def admin_delete_task(task_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Delete the task and everybody's work on it. Results already in the users' History stay."""
    t = _find_task(db, task_id)
    people = _task_people(db, task_id)
    db.query(TaskAssignmentDB).filter(TaskAssignmentDB.task_id == task_id).delete(synchronize_session=False)
    db.delete(t)
    db.commit()
    _log_activity(admin.id, admin.username, "admin.task_delete", ref_id=task_id, details=f"{len(people)} user(s) had it")
    for uid, _name in people:
        _stop_jobs_without_access(uid)
    return {"message": "Task deleted.", "users": len(people)}


def _plan_task(db: Session, t: TaskDB, body: TaskAssignBody) -> dict:
    """Who would get this task and who cannot, with the reason. The same answer for the same data, so a send can check that nothing
    changed since the preview."""
    sources, groups, everyone = _collect_recipients(db, body.user_ids, body.group_ids, body.all_users)
    have = {r[0] for r in db.query(TaskAssignmentDB.user_id).filter(TaskAssignmentDB.task_id == t.id)}
    need = _task_needs(t.kind)
    recipients, excluded = [], []
    for uid in sorted(everyone, key=lambda i: everyone[i].username.lower()):
        u = everyone[uid]
        if _is_admin(u):
            if ("user", None) in sources[uid]:
                excluded.append({"id": uid, "username": u.username, "reason": "The admin cannot have tasks."})
            continue                                # "all users" and groups never include the admin
        if uid in have:
            excluded.append({"id": uid, "username": u.username, "reason": "Already has this task"})
            continue
        missing = need - _permissions(u)
        if missing:
            reason = _STATE_REASONS.get(_access_state(u)) or (
                "No permission to work on tasks" if "tasks.work" in missing else
                "Cannot find entities (account policy)" if "ner.run" in missing else
                "Cannot translate (account policy)" if "translate.run" in missing else "Cannot save results (account policy)")
            excluded.append({"id": uid, "username": u.username, "reason": reason})
            continue
        via = sorted("chosen" if k == "user" else "all users" if k == "all" else f"group: {groups[g]}" for k, g in sources[uid])
        recipients.append({"id": uid, "username": u.username, "via": via})
    digest = hashlib.sha256(json.dumps([t.id, [[r["id"], r["via"]] for r in recipients], [[e["id"], e["reason"]] for e in excluded]]).encode()).hexdigest()
    return {"recipients": recipients, "excluded": excluded, "fingerprint": digest}


@app.post("/api/admin/tasks/{task_id}/assign/preview")
def admin_preview_task(task_id: int, body: TaskAssignBody, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    return _plan_task(db, _find_task(db, task_id), body)


@app.post("/api/admin/tasks/{task_id}/assign", status_code=201)
def admin_assign_task(task_id: int, body: TaskAssignBody, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Give the task exactly to the people the preview showed. Each gets their own copy; users who join a group later do not get it."""
    t = _find_task(db, task_id)
    if t.cancelled_at:
        raise HTTPException(status_code=400, detail="This task was cancelled.")
    plan = _plan_task(db, t, body)
    if body.fingerprint != plan["fingerprint"]:
        raise HTTPException(status_code=409, detail="The list of users changed since the preview. Please look at the new preview and send again.")
    if not plan["recipients"]:
        raise HTTPException(status_code=400, detail="Nobody in this choice can get the task.")
    now = _utc_now()
    for r in plan["recipients"]:
        db.add(TaskAssignmentDB(task_id=t.id, user_id=r["id"], via=", ".join(r["via"])[:200], status="assigned", draft_version=0, late=False,
                                assigned_at=now))
    try:
        db.commit()
    except IntegrityError:                          # someone got it from another window in the meantime
        db.rollback()
        raise HTTPException(status_code=409, detail="The list of users changed since the preview. Please look at the new preview and send again.")
    for r in plan["recipients"]:
        _log_activity(r["id"], r["username"], "admin.task_assign", actor=admin.username, ref_id=t.id,
                      details=f"task #{t.id}" + (f", last day {t.due_on}" if t.due_on else ""))
    return {"assigned": len(plan["recipients"]), "excluded": len(plan["excluded"])}


@app.get("/api/admin/task-assignments/{assignment_id}")
def admin_open_task_work(assignment_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """One user's work on a task. Opening it is logged first: if the log row cannot be saved, the work is not shown."""
    a, t, u = _find_assignment(db, assignment_id)
    _guard_target(admin, u)
    if not _log_activity(u.id, u.username, "admin.task_open", actor=admin.username, ref_id=t.id):
        raise HTTPException(status_code=503, detail="Opening the work could not be logged, so it is not shown. Please try again.")
    return {**_assignment_out(a, t, work=True), "user_id": u.id, "username": u.username, "text": t.text}


def _review(db: Session, admin: UserDB, assignment_id: int, approve: bool, comment: str) -> dict:
    a, t, u = _find_assignment(db, assignment_id)
    _guard_target(admin, u)                         # nobody approves their own work
    comment = comment.strip()
    if len(comment) > 1000:
        raise HTTPException(status_code=400, detail="The comment can have at most 1,000 characters.")
    if not approve and not comment:
        raise HTTPException(status_code=400, detail="Write what should be changed.")
    changed = db.query(TaskAssignmentDB).filter(TaskAssignmentDB.id == a.id, TaskAssignmentDB.status == "submitted").update(
        {TaskAssignmentDB.status: "approved" if approve else "returned", TaskAssignmentDB.review_comment: comment or None,
         TaskAssignmentDB.reviewed_at: _utc_now()}, synchronize_session=False)
    db.commit()
    if not changed:
        raise HTTPException(status_code=409, detail="Only submitted work can be approved or sent back.")
    _log_activity(u.id, u.username, "admin.task_approve" if approve else "admin.task_return", actor=admin.username, ref_id=t.id)
    return {"status": "approved" if approve else "returned"}


@app.post("/api/admin/task-assignments/{assignment_id}/approve")
def admin_approve_task_work(assignment_id: int, body: TaskReview, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Approved work is final: the user cannot change it any more."""
    return _review(db, admin, assignment_id, True, body.comment)


@app.post("/api/admin/task-assignments/{assignment_id}/return")
def admin_return_task_work(assignment_id: int, body: TaskReview, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Send the work back with a comment; the user changes it and submits it again."""
    return _review(db, admin, assignment_id, False, body.comment)


@app.delete("/api/admin/task-assignments/{assignment_id}")
def admin_remove_task_user(assignment_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    a, t, u = _find_assignment(db, assignment_id)
    _guard_target(admin, u)
    db.delete(a)
    db.commit()
    _log_activity(u.id, u.username, "admin.task_unassign", actor=admin.username, ref_id=t.id)
    _stop_jobs_without_access(u.id)
    return {"message": f"@{u.username} no longer has this task."}


def _csv_cell(value) -> str:
    """A spreadsheet must not run a cell as a formula."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@app.get("/api/admin/tasks/{task_id}/export")
def admin_export_task(task_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Who has the task and how far they are, as CSV (no text)."""
    t = _find_task(db, task_id)
    rows = (db.query(TaskAssignmentDB, UserDB).join(UserDB, UserDB.id == TaskAssignmentDB.user_id)
            .filter(TaskAssignmentDB.task_id == task_id).order_by(func.lower(UserDB.username)).all())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["username", "status", "late", "assigned_at", "started_at", "submitted_at", "reviewed_at", "entities", "translation_chars", "review_comment"])
    for a, u in rows:
        info = _assignment_out(a, t, task=False)
        w.writerow([_csv_cell(v) for v in (u.username, a.status, "yes" if a.late else "no", a.assigned_at, a.started_at, a.submitted_at, a.reviewed_at,
                                           info["entity_count"], info["translation_chars"], a.review_comment)])
    _log_activity(admin.id, admin.username, "admin.task_export", ref_id=task_id)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename=task-{task_id}.csv", "X-Content-Type-Options": "nosniff"})


# =======================================================
# SHARED ANNOTATIONS: the admin shares a copy of saved work, or of approved task work, as a read-only example
# =======================================================
SHARED_ENTITIES_PAGE = 50


class SharedAnnotationCreate(BaseModel):
    annotation_id:      Optional[int] = None
    task_assignment_id: Optional[int] = None
    title:              str = ""
    note:               str = ""
    show_author:        bool = False


class SharedAnnotationUpdate(BaseModel):
    title:       Optional[str] = None
    note:        Optional[str] = None
    show_author: Optional[bool] = None


class AnnotationShareBody(BaseModel):
    user_ids:    List[int] = []
    group_ids:   List[int] = []
    all_users:   bool = False
    can_copy:    bool = False
    expires_on:  Optional[str] = None
    fingerprint: Optional[str] = None


def _active_annotation_shares(db: Session, user_id: int, item_id: Optional[int] = None):
    now = _utc_now()
    q = (db.query(AnnotationShareDB).join(AnnotationShareRecipientDB, AnnotationShareRecipientDB.share_id == AnnotationShareDB.id)
         .filter(AnnotationShareRecipientDB.user_id == user_id, AnnotationShareDB.revoked_at.is_(None),
                 or_(AnnotationShareDB.expires_at.is_(None), AnnotationShareDB.expires_at > now)))
    if item_id is not None:
        q = q.filter(AnnotationShareDB.item_id == item_id)
    return q.distinct().all()


def _annotation_access(db: Session, user: UserDB, item_id: int) -> Optional[dict]:
    """What this user may do with this shared annotation now: the account must see shared items AND a share must be active."""
    perms = _permissions(user)
    if "shared.view" not in perms:
        return None
    shares = _active_annotation_shares(db, user.id, item_id)
    if not shares:
        return None
    ends = [s.expires_at for s in shares]
    return {"copy": any(s.can_copy for s in shares) and "annotations.save" in perms,
            "expires_at": None if None in ends else max(ends), "shared_at": max(s.created_at for s in shares)}


def _shared_item_for(db: Session, user: UserDB, item_id: int) -> tuple:
    item = db.get(SharedAnnotationDB, item_id)
    access = _annotation_access(db, user, item_id) if item else None
    if not access:
        raise HTTPException(status_code=404, detail="Not found.")
    return item, access


def _item_out(db: Session, item: SharedAnnotationDB, admin_view: bool = False) -> dict:
    owner = db.get(UserDB, item.owner_id) if item.owner_id is not None and (admin_view or item.show_author) else None
    out = {"id": item.id, "title": item.title, "note": item.note, "chars": item.chars, "entity_count": item.entity_count,
           "source_lang": item.source_lang, "target_lang": item.target_lang, "has_translation": bool(item.translated_text),
           "author": owner.username if owner and (admin_view or item.show_author) else None, "created_at": item.created_at}
    if admin_view:
        out.update({"show_author": item.show_author, "source": item.source})
    return out


def _page(text: str, page: int, size: int) -> tuple:
    pages = max(1, -(-len(text) // size))
    page = max(1, min(page, pages))
    return text[(page - 1) * size: page * size], page, pages


# ── what users see ──────────────────────────────────────────────────────────
@app.get("/api/shared/annotations")
def list_shared_annotations(db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("shared.view"))):
    """Annotations shared with this user. Other recipients are never shown; the author only if the admin chose it."""
    ids = {s.item_id for s in _active_annotation_shares(db, current_user.id)}
    copied = {r[0] for r in db.query(AnnotationCopyDB.item_id).filter(AnnotationCopyDB.user_id == current_user.id)}
    out = []
    for item in db.query(SharedAnnotationDB).filter(SharedAnnotationDB.id.in_(ids)).all() if ids else []:
        access = _annotation_access(db, current_user, item.id)
        if access:
            out.append({**_item_out(db, item), "can_copy": access["copy"], "copied": item.id in copied,
                        "expires_at": access["expires_at"], "shared_at": access["shared_at"]})
    return {"items": sorted(out, key=lambda x: x["shared_at"], reverse=True)}


@app.get("/api/shared/annotations/{item_id}")
def read_shared_annotation(item_id: int, page: int = 1, tpage: int = 1, epage: int = 1, db: Session = Depends(get_db),
                           current_user: UserDB = Depends(require_permission("shared.view"))):
    """The text, the translation and the entities, each in pages."""
    item, access = _shared_item_for(db, current_user, item_id)
    text, page, pages = _page(item.original_text, page, SHARED_PAGE_CHARS)
    translation, tpage, tpages = _page(item.translated_text or "", tpage, SHARED_PAGE_CHARS)
    entities = json.loads(item.entities or "[]")
    epages = max(1, -(-len(entities) // SHARED_ENTITIES_PAGE))
    epage = max(1, min(epage, epages))
    if page == tpage == epage == 1:
        _log_activity(current_user.id, current_user.username, "shared.annotation_view", ref_id=item.id)
    return {**_item_out(db, item), "can_copy": access["copy"], "page": page, "pages": pages, "text": text,
            "tpage": tpage, "tpages": tpages, "tchars": len(item.translated_text or ""), "translation": translation, "epage": epage, "epages": epages,
            "entities": entities[(epage - 1) * SHARED_ENTITIES_PAGE: epage * SHARED_ENTITIES_PAGE]}


@app.post("/api/shared/annotations/{item_id}/copy", status_code=201)
def copy_shared_annotation(item_id: int, db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("shared.view", "annotations.save"))):
    """Copy a shared annotation into the user's own History, once, if the share allows it. It is not an analysis, so it uses no rental usage."""
    item, access = _shared_item_for(db, current_user, item_id)
    if not access["copy"]:
        raise HTTPException(status_code=403, detail="This item may not be copied. Please contact the administrator.")
    db.add(AnnotationCopyDB(item_id=item.id, user_id=current_user.id, created_at=_utc_now()))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You already copied this into your History.")
    try:
        row, _ = _store_annotation(db, current_user.id, item.original_text, item.translated_text, json.loads(item.entities or "[]"),
                                   item.source_lang or "en", item.target_lang or "fr", f"Shared: {item.title}"[:255])
    except Exception:
        db.rollback()
        db.query(AnnotationCopyDB).filter(AnnotationCopyDB.item_id == item.id, AnnotationCopyDB.user_id == current_user.id).delete(synchronize_session=False)
        db.commit()
        raise
    db.query(AnnotationCopyDB).filter(AnnotationCopyDB.item_id == item.id, AnnotationCopyDB.user_id == current_user.id).update(
        {AnnotationCopyDB.annotation_id: row.id}, synchronize_session=False)
    db.commit()
    _log_activity(current_user.id, current_user.username, "shared.annotation_copy", ref_id=item.id, chars=item.chars)
    return {"annotation_id": row.id}


@app.get("/api/shared/my-work")
def my_shared_work(db: Session = Depends(get_db), current_user: UserDB = Depends(require_permission("annotations.view"))):
    """The user's own work that the admin shares now, and with how many people (never who)."""
    now = _utc_now()
    rows = (db.query(SharedAnnotationDB.id, SharedAnnotationDB.source, func.count(func.distinct(AnnotationShareRecipientDB.user_id)),
                     func.min(AnnotationShareDB.created_at))
            .join(AnnotationShareDB, AnnotationShareDB.item_id == SharedAnnotationDB.id)
            .join(AnnotationShareRecipientDB, AnnotationShareRecipientDB.share_id == AnnotationShareDB.id)
            .filter(SharedAnnotationDB.owner_id == current_user.id, AnnotationShareDB.revoked_at.is_(None),
                    or_(AnnotationShareDB.expires_at.is_(None), AnnotationShareDB.expires_at > now))
            .group_by(SharedAnnotationDB.id, SharedAnnotationDB.source).all())
    return {"items": [{"source": source, "users": int(n), "since": since} for _id, source, n, since in rows if n]}


# ── the admin's side ────────────────────────────────────────────────────────
def _find_item(db: Session, item_id: int) -> SharedAnnotationDB:
    item = db.get(SharedAnnotationDB, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Shared annotation not found.")
    return item


def _clean_title(value: str, fallback: str) -> str:
    title = " ".join((value or "").split()) or fallback
    if len(title) > 120:
        raise HTTPException(status_code=400, detail="The title can have at most 120 characters.")
    return title


@app.get("/api/admin/shared-annotations")
def admin_list_shared_annotations(db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    now = _utc_now()
    reach = dict(db.query(AnnotationShareDB.item_id, func.count(func.distinct(AnnotationShareRecipientDB.user_id)))
                 .join(AnnotationShareRecipientDB, AnnotationShareRecipientDB.share_id == AnnotationShareDB.id)
                 .filter(AnnotationShareDB.revoked_at.is_(None), or_(AnnotationShareDB.expires_at.is_(None), AnnotationShareDB.expires_at > now))
                 .group_by(AnnotationShareDB.item_id).all())
    items = db.query(SharedAnnotationDB).order_by(SharedAnnotationDB.id.desc()).all()
    return {"items": [{**_item_out(db, i, admin_view=True), "recipients": int(reach.get(i.id, 0))} for i in items]}


@app.post("/api/admin/shared-annotations", status_code=201)
def admin_make_shared_annotation(body: SharedAnnotationCreate, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Take a copy of saved work, or of approved task work, to share. Taking it is logged first on the author's account."""
    if (body.annotation_id is None) == (body.task_assignment_id is None):
        raise HTTPException(status_code=400, detail="Choose saved work or task work (one of them).")
    if len(body.note.strip()) > 500:
        raise HTTPException(status_code=400, detail="The note can have at most 500 characters.")
    if body.annotation_id is not None:
        row = db.get(AnnotationDB, body.annotation_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Annotation not found")
        try:
            doc = ner_collection.find_one({"annotation_id": row.id})
        except PyMongoError as e:
            logger.error(f"MongoDB read failed ({type(e).__name__})")
            raise HTTPException(status_code=503, detail="NER store unavailable.")
        entities = (doc or {}).get("ner_tags") or []
        owner_id, source = row.user_id, f"saved work #{row.id}"
        original, translated, src, tgt = row.original_text or "", row.translated_text, row.source_lang, row.target_lang
    else:
        a, t, _u = _find_assignment(db, body.task_assignment_id)
        if a.status != "approved":
            raise HTTPException(status_code=400, detail="Only approved task work can be shared.")
        entities = json.loads(a.draft_entities or "[]")
        owner_id, source = a.user_id, f"task: {t.title}"[:160]
        original, translated, src, tgt = t.text, a.draft_translation, t.source_lang, t.target_lang
    if not original.strip():
        raise HTTPException(status_code=400, detail="This work has no text.")
    owner = db.get(UserDB, owner_id) if owner_id is not None else None
    _guard_target(admin, owner)                     # a co-admin does not copy the owner's or a co-admin's work
    title = _clean_title(body.title, "Shared example")
    # logged first, before this session writes anything (SQLite has one writer at a time, and the log uses its own connection)
    if not _log_activity(owner.id if owner else None, owner.username if owner else "unknown", "admin.annotation_snapshot", actor=admin.username,
                         ref_id=body.annotation_id if body.annotation_id is not None else f"task-work-{body.task_assignment_id}", details=source):
        raise HTTPException(status_code=503, detail="This could not be logged, so nothing was copied. Please try again.")
    item = SharedAnnotationDB(owner_id=owner_id, source=source, source_annotation_id=body.annotation_id, title=title,
                              note=body.note.strip() or None, show_author=body.show_author, original_text=original, translated_text=translated,
                              entities=json.dumps(entities, ensure_ascii=False), entity_count=len(entities), source_lang=src, target_lang=tgt,
                              chars=len(original), created_by=admin.username, created_at=_utc_now())
    db.add(item)
    db.commit()
    db.refresh(item)
    return {**_item_out(db, item, admin_view=True), "recipients": 0}


@app.get("/api/admin/shared-annotations/{item_id}")
def admin_shared_annotation_details(item_id: int, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    item = _find_item(db, item_id)
    shares = db.query(AnnotationShareDB).filter(AnnotationShareDB.item_id == item_id).order_by(AnnotationShareDB.id.desc()).all()
    rows = (db.query(AnnotationShareRecipientDB, UserDB).join(UserDB, UserDB.id == AnnotationShareRecipientDB.user_id)
            .filter(AnnotationShareRecipientDB.share_id.in_([s.id for s in shares])).all()) if shares else []
    groups = {g.id: g.name for g in db.query(UserGroupDB).all()}
    people: dict = {}
    for r, u in rows:
        entry = people.setdefault(u.id, {"user": u, "via": set()})
        entry["via"].add("all users" if r.source_key == "all" else "chosen" if r.source_key == "user" else f"group: {groups.get(r.group_id, '(deleted)')}")
    recipients = []
    for uid, entry in people.items():
        access = _annotation_access(db, entry["user"], item_id)
        recipients.append({"id": uid, "username": entry["user"].username, "via": sorted(entry["via"]), "can_view": bool(access),
                           "can_copy": bool(access and access["copy"])})
    now = _utc_now()
    return {**_item_out(db, item, admin_view=True), "preview": item.original_text[:300],
            "shares": [{"id": s.id, "can_copy": s.can_copy, "expires_at": s.expires_at, "recipient_count": s.recipient_count, "created_by": s.created_by,
                        "created_at": s.created_at, "revoked_at": s.revoked_at,
                        "active": s.revoked_at is None and (s.expires_at is None or s.expires_at > now)} for s in shares],
            "recipients": sorted(recipients, key=lambda x: x["username"].lower())}


@app.patch("/api/admin/shared-annotations/{item_id}")
def admin_update_shared_annotation(item_id: int, body: SharedAnnotationUpdate, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Title, note and whether the author's name is shown. The copied work itself never changes."""
    item = _find_item(db, item_id)
    if body.title is not None:
        item.title = _clean_title(body.title, item.title)
    if body.note is not None:
        if len(body.note.strip()) > 500:
            raise HTTPException(status_code=400, detail="The note can have at most 500 characters.")
        item.note = body.note.strip() or None
    if body.show_author is not None:
        item.show_author = body.show_author
    db.commit()
    db.refresh(item)
    _log_activity(admin.id, admin.username, "admin.annotation_update", ref_id=item_id)
    return _item_out(db, item, admin_view=True)


def _delete_items(db: Session, item_ids: list) -> set:
    """Delete shared annotations with their shares (not the copies users made into their History). Returns the users who lost access."""
    if not item_ids:
        return set()
    share_ids = [r[0] for r in db.query(AnnotationShareDB.id).filter(AnnotationShareDB.item_id.in_(item_ids))]
    affected = set()
    if share_ids:
        affected = {r[0] for r in db.query(AnnotationShareRecipientDB.user_id).filter(AnnotationShareRecipientDB.share_id.in_(share_ids))}
        db.query(AnnotationShareRecipientDB).filter(AnnotationShareRecipientDB.share_id.in_(share_ids)).delete(synchronize_session=False)
        db.query(AnnotationShareDB).filter(AnnotationShareDB.id.in_(share_ids)).delete(synchronize_session=False)
    db.query(AnnotationCopyDB).filter(AnnotationCopyDB.item_id.in_(item_ids)).delete(synchronize_session=False)
    db.query(SharedAnnotationDB).filter(SharedAnnotationDB.id.in_(item_ids)).delete(synchronize_session=False)
    return affected


@app.delete("/api/admin/shared-annotations/{item_id}")
def admin_delete_shared_annotation(item_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Delete the copy and every share of it. Copies users made into their History stay; the original work is not touched."""
    _find_item(db, item_id)
    affected = _delete_items(db, [item_id])
    db.commit()
    _log_activity(admin.id, admin.username, "admin.annotation_delete", ref_id=item_id, details=f"{len(affected)} user(s) lost access")
    return {"message": "Deleted.", "users_lost_access": len(affected)}


def _plan_annotation_share(db: Session, item: SharedAnnotationDB, body: AnnotationShareBody) -> dict:
    """As _plan_share for files: who gets it, who cannot (and why), who can only view."""
    sources, groups, everyone = _collect_recipients(db, body.user_ids, body.group_ids, body.all_users)
    expires_at = _last_day_utc(body.expires_on, "the last day of access")
    recipients, excluded, limited = [], [], []
    for uid in sorted(everyone, key=lambda i: everyone[i].username.lower()):
        u = everyone[uid]
        if _is_admin(u):
            if ("user", None) in sources[uid]:
                excluded.append({"id": uid, "username": u.username, "reason": "The admin sees everything shared."})
            continue
        perms = _permissions(u)
        if "shared.view" not in perms:
            excluded.append({"id": uid, "username": u.username, "reason": _STATE_REASONS.get(_access_state(u), "No permission to see shared items")})
            continue
        via = sorted("chosen" if k == "user" else "all users" if k == "all" else f"group: {groups[g]}" for k, g in sources[uid])
        recipients.append({"id": uid, "username": u.username, "via": via, "sources": sorted(sources[uid], key=lambda s: s[0])})
        if body.can_copy and "annotations.save" not in perms:
            limited.append({"id": uid, "username": u.username, "reason": "cannot copy (account policy)"})
    digest = hashlib.sha256(json.dumps(["annotation", item.id, body.can_copy, expires_at, [[r["id"], r["sources"]] for r in recipients],
                                        [e["id"] for e in excluded]], default=str).encode()).hexdigest()
    return {"recipients": recipients, "excluded": excluded, "limited": limited, "expires_at": expires_at, "fingerprint": digest}


@app.post("/api/admin/shared-annotations/{item_id}/share/preview")
def admin_preview_annotation_share(item_id: int, body: AnnotationShareBody, db: Session = Depends(get_db), _admin: UserDB = Depends(require_admin)):
    return _public_plan(_plan_annotation_share(db, _find_item(db, item_id), body))


@app.post("/api/admin/shared-annotations/{item_id}/share", status_code=201)
def admin_share_annotation(item_id: int, body: AnnotationShareBody, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Send it exactly to the people the preview showed. Users who join later do not get it."""
    item = _find_item(db, item_id)
    plan = _plan_annotation_share(db, item, body)
    if body.fingerprint != plan["fingerprint"]:
        raise HTTPException(status_code=409, detail="The list of recipients changed since the preview. Please look at the new preview and send again.")
    if not plan["recipients"]:
        raise HTTPException(status_code=400, detail="Nobody in this choice can receive it.")
    now = _utc_now()
    share = AnnotationShareDB(item_id=item_id, can_copy=body.can_copy, expires_at=plan["expires_at"], recipient_count=len(plan["recipients"]),
                              created_by=admin.username, created_at=now)
    db.add(share)
    db.flush()
    for r in plan["recipients"]:
        for key, gid in r["sources"]:
            db.add(AnnotationShareRecipientDB(share_id=share.id, user_id=r["id"], source_key=key, group_id=gid, added_at=now))
    db.commit()
    for r in plan["recipients"]:
        _log_activity(r["id"], r["username"], "admin.annotation_share", actor=admin.username, ref_id=item_id,
                      details=f"share #{share.id}: view" + (" + copy" if body.can_copy else "") + (f", until {body.expires_on}" if body.expires_on else ""))
    return {"share_id": share.id, "recipients": len(plan["recipients"]), "excluded": len(plan["excluded"])}


@app.post("/api/admin/annotation-shares/{share_id}/revoke")
def admin_revoke_annotation_share(share_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    share = db.get(AnnotationShareDB, share_id)
    if share is None:
        raise HTTPException(status_code=404, detail="Share not found.")
    if share.revoked_at:
        return {"message": "This share has already ended."}
    share.revoked_at = _utc_now()
    people = {r[0]: r[1] for r in db.query(UserDB.id, UserDB.username).join(AnnotationShareRecipientDB, AnnotationShareRecipientDB.user_id == UserDB.id)
              .filter(AnnotationShareRecipientDB.share_id == share_id)}
    db.commit()
    for uid, name in people.items():
        _log_activity(uid, name, "admin.annotation_unshare", actor=admin.username, ref_id=share.item_id, details=f"share #{share_id} ended")
    return {"message": "Share ended.", "users": len(people)}


@app.delete("/api/admin/shared-annotations/{item_id}/recipients/{user_id}")
def admin_remove_annotation_recipient(item_id: int, user_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    _find_item(db, item_id)
    username = _find_user(db, user_id).username
    share_ids = [r[0] for r in db.query(AnnotationShareDB.id).filter(AnnotationShareDB.item_id == item_id)]
    removed = db.query(AnnotationShareRecipientDB).filter(AnnotationShareRecipientDB.share_id.in_(share_ids),
                                                          AnnotationShareRecipientDB.user_id == user_id).delete(synchronize_session=False) if share_ids else 0
    db.commit()
    if not removed:
        raise HTTPException(status_code=404, detail="This user has no share of this item.")
    _log_activity(user_id, username, "admin.annotation_unshare", actor=admin.username, ref_id=item_id, details="all shares of this item ended for this user")
    return {"message": f"@{username} can no longer see this item."}


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(
    user_id: int,
    body: AdminUserUpdate,
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin_for_account),
):
    target = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    before = (target.is_active, target.email)
    if target.id == admin.id:
        if body.is_active is False:
            raise HTTPException(status_code=400, detail="You cannot disable your own admin account.")
        if body.role is not None and body.role != "admin":
            raise HTTPException(status_code=400, detail="You cannot remove your own admin role.")
    elif body.role == "admin":
        raise HTTPException(status_code=400, detail=ONE_ADMIN_MESSAGE)
    if body.is_active is not None:
        target.is_active = body.is_active
    if target.is_active is not False:
        target.disabled_reason = None
    elif body.disabled_reason is not None:
        target.disabled_reason = body.disabled_reason.strip()[:300] or None
    if body.role is not None:
        if body.role not in ("user", "admin"):
            raise HTTPException(status_code=400, detail="Role must be 'user' or 'admin'")
        target.role = body.role
    if body.email is not None:
        email = body.email.strip().lower()
        if len(email) > 254 or not _EMAIL_RE.match(email):
            raise HTTPException(status_code=400, detail="Please enter a valid email address")
        clash = db.query(UserDB).filter(func.lower(UserDB.email) == email, UserDB.id != user_id).first()
        if clash:
            raise HTTPException(status_code=400, detail="Email already in use")
        target.email = email
    if body.new_password is not None and body.new_password != "":
        if len(body.new_password) < 8 or len(body.new_password.encode("utf-8")) > 72:
            raise HTTPException(status_code=400, detail="Password must be 8-72 bytes")
        target.hashed_password = get_password_hash(body.new_password)
    db.commit()
    db.refresh(target)
    changed = [name for name, differs in (("enabled" if target.is_active else "disabled", target.is_active != before[0]),
                                          ("email", target.email != before[1]), ("password", bool(body.new_password))) if differs]
    if changed:                                     # which settings changed, never their values
        _log_activity(target.id, target.username, "admin.update_user", actor=admin.username, details=", ".join(changed))
    _stop_jobs_without_access(target.id)
    return _admin_user_out(db, target)


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(
    user_id: int,
    confirm_username: str = "",
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin_for_account),
):
    """Delete an account and everything it saved. The caller must repeat the exact username. Disabling keeps the data and is the normal choice."""
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own admin account.")
    target = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if confirm_username != target.username:
        raise HTTPException(status_code=400, detail="Type the exact username to delete this account. Nothing was deleted.")
    ann_ids = [r[0] for r in db.query(AnnotationDB.id).filter(AnnotationDB.user_id == user_id).all()]
    db.query(GroupMemberDB).filter(GroupMemberDB.user_id == user_id).delete()
    db.query(FileShareRecipientDB).filter(FileShareRecipientDB.user_id == user_id).delete()
    db.query(TaskAssignmentDB).filter(TaskAssignmentDB.user_id == user_id).delete()
    db.query(AnnotationShareRecipientDB).filter(AnnotationShareRecipientDB.user_id == user_id).delete()
    db.query(AnnotationCopyDB).filter(AnnotationCopyDB.user_id == user_id).delete()
    _delete_items(db, [r[0] for r in db.query(SharedAnnotationDB.id).filter(SharedAnnotationDB.owner_id == user_id)])     # their work, shared or not
    db.query(RentalLogDB).filter(RentalLogDB.user_id == user_id).delete()
    db.query(RentalRequestDB).filter(RentalRequestDB.user_id == user_id).delete()
    db.query(RentInstallmentDB).filter(RentInstallmentDB.user_id == user_id).delete()
    db.query(JobDB).filter(JobDB.user_id == user_id).delete()
    # Keep the record of what happened, but never attach it to a later account that gets the same number (SQLite can reuse it)
    db.query(ActivityLogDB).filter(ActivityLogDB.user_id == user_id).update({ActivityLogDB.user_id: None}, synchronize_session=False)
    deleted_name = target.username
    db.delete(target)
    db.commit()
    with JOBS_LOCK:
        for job in JOBS.values():
            if job["user_id"] == user_id:
                job["cancel"] = True
    _log_activity(None, deleted_name, "admin.delete_user", actor=admin.username)
    for aid in ann_ids:
        try:
            ner_collection.delete_one({"annotation_id": aid})
        except PyMongoError as e:
            logger.warning(f"Failed deleting Mongo doc for annotation {aid}: {e}")
    return {"message": f"User '{deleted_name}' deleted"}


@app.post("/api/admin/users/{user_id}/rent")
def admin_grant_or_renew_rent(
    user_id: int,
    body: AdminRentGrant,
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin_for_account),
):
    if body.duration_days < 1 or body.duration_days > 3650:
        raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days.")
    target = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if _is_admin(target):
        raise HTTPException(status_code=400, detail="Admin accounts do not use ID rentals.")
    # The form answers the user's pending request: the admin saw what was asked and kept or changed it.
    asked = _pending_requests(db, [target.id]).get(target.id)
    if body.request_id is not None and (asked is None or asked.id != body.request_id):
        raise HTTPException(status_code=409, detail="That request was already answered. Refresh the list and try again.")

    now = datetime.now(timezone.utc)
    was_rented = bool(target.is_rented)
    base_dt = now
    if body.mode == "extend" and target.rent_expires_at:
        old_exp = _parse_iso_dt(target.rent_expires_at)
        if old_exp and old_exp > now:
            base_dt = old_exp
    new_exp = (base_dt + timedelta(days=body.duration_days)).isoformat()

    target.is_rented = True
    target.is_active = True
    target.disabled_reason = None
    target.rent_status = "active"
    target.rent_expires_at = new_exp
    if body.plan_name is not None:
        target.rent_plan_name = body.plan_name.strip()[:60] or f"{body.duration_days} Days"
    elif not target.rent_plan_name:
        target.rent_plan_name = f"{body.duration_days} Days"
    if body.rent_max_analyses is not None:
        target.rent_max_analyses = body.rent_max_analyses if body.rent_max_analyses > 0 else None
    if body.rent_max_chars is not None:
        target.rent_max_chars = body.rent_max_chars if body.rent_max_chars > 0 else None
    if body.reset_usage:
        target.rent_used_analyses = 0
        target.rent_used_chars = 0
        target.rent_used_saves = 0
    change = _set_access(target, body.access_policy, body.access_extras)
    _check_rental_setup(target)
    # The new period is paid for from its start: now for a fresh rental, the old end date for an extension
    total = float(max(0.0, body.rent_amount)) if body.rent_amount is not None else float(target.rent_amount or 0.0)
    _make_schedule(db, target, base_dt, body.duration_days, total, body.installments, body.installment_amounts,
                   bool(body.rent_paid), admin.username, replace=body.mode != "extend")

    action = "renewed" if (was_rented and body.mode == "extend") else "granted"
    details = body.details or f"{action.title()} for {body.duration_days} days ({target.rent_plan_name})"
    if asked is not None:
        # Every pending request of the user is answered by this rental, so none stays waiting
        for r in db.query(RentalRequestDB).filter(RentalRequestDB.user_id == target.id, RentalRequestDB.status == "pending").all():
            r.status = "approved"
            r.admin_note = (body.admin_note or "").strip()[:500] or None
            r.reviewed_by = admin.username
            r.reviewed_at = now.isoformat()
        action = "approved_request"
        asked_text = "as asked" if asked.requested_days == body.duration_days else f"asked {asked.requested_days} days"
        details = body.details or f"Approved request #{asked.id} for {body.duration_days} days ({asked_text}, {target.rent_plan_name})"
    _log_rental(
        db, target, action=action, actor=admin.username,
        duration_days=body.duration_days, amount=target.rent_amount,
        paid=target.rent_paid, expires_at=new_exp, details=details,
    )
    db.commit()
    db.refresh(target)
    if asked is not None:
        _log_activity(target.id, target.username, "admin.request_approved", actor=admin.username, ref_id=asked.id, details=change)
    else:
        _log_activity(target.id, target.username, f"admin.rent_{action}", actor=admin.username, details=change)
    _stop_jobs_without_access(target.id)
    return _admin_user_out(db, target)


@app.patch("/api/admin/users/{user_id}/rent")
def admin_update_rent(
    user_id: int,
    body: AdminRentPatch,
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin_for_account),
):
    target = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if body.action not in (None, "revoke"):
        raise HTTPException(status_code=400, detail="Unknown action.")
    if not target.is_rented:
        raise HTTPException(status_code=400, detail="This account is not a rented ID.")
    if body.action == "revoke":
        # It stays a rented ID: turning it back into a normal account would remove its limits. Only a new rental opens it again.
        target.rent_status = "revoked"
        target.rent_expires_at = None
        for r in db.query(RentInstallmentDB).filter(RentInstallmentDB.user_id == target.id, RentInstallmentDB.status == "due").all():
            r.status, r.note = "cancelled", "The rental was revoked"
        _refresh_dues(db, target)
        _log_rental(db, target, action="revoked", actor=admin.username, details=body.details or "Rental revoked by admin")
        db.commit()
        db.refresh(target)
        _log_activity(target.id, target.username, "admin.rent_revoked", actor=admin.username)
        _stop_jobs_without_access(target.id)
        return _admin_user_out(db, target)

    log_action = "limits_updated"
    planned = db.query(RentInstallmentDB).filter(RentInstallmentDB.user_id == target.id, RentInstallmentDB.status != "cancelled").all()
    if body.rent_amount is not None and planned and payments.to_paise(body.rent_amount) != payments.to_paise(target.rent_amount or 0):
        raise HTTPException(status_code=400, detail="This rental has an installment plan. Use Rent / Renew to give a new amount.")
    if body.rent_paid is not None:
        log_action = "payment_updated"
        if planned:
            _mark_all(db, target, body.rent_paid, admin.username)
        else:
            target.rent_paid = body.rent_paid
    if body.rent_amount is not None and not planned:
        target.rent_amount = float(max(0.0, body.rent_amount))
        log_action = "payment_updated"
    if body.rent_status is not None:
        if body.rent_status not in ("active", "suspended", "expired"):
            raise HTTPException(status_code=400, detail="rent_status must be active, suspended or expired. Use 'revoke' to take the rental away.")
        if body.rent_status == "active":
            end = _parse_iso_dt(target.rent_expires_at)
            if target.rent_status == "revoked" or end is None or end <= datetime.now(timezone.utc):
                raise HTTPException(status_code=400, detail="This rental has ended. Use Rent / Renew to set a new end date.")
        target.rent_status = body.rent_status
    if body.rent_max_analyses is not None:
        target.rent_max_analyses = body.rent_max_analyses if body.rent_max_analyses > 0 else None
    if body.rent_max_chars is not None:
        target.rent_max_chars = body.rent_max_chars if body.rent_max_chars > 0 else None
    if body.reset_usage:
        target.rent_used_analyses = 0
        target.rent_used_chars = 0
        target.rent_used_saves = 0
    if body.rent_max_analyses is not None:
        _check_rental_setup(target)                 # the limit cannot be removed

    _log_rental(
        db, target, action=log_action, actor=admin.username,
        amount=target.rent_amount, paid=target.rent_paid, expires_at=target.rent_expires_at,
        details=body.details or f"Status: {target.rent_status}, Paid: {target.rent_paid}",
    )
    db.commit()
    db.refresh(target)
    _log_activity(target.id, target.username, f"admin.rent_{log_action}", actor=admin.username)
    _stop_jobs_without_access(target.id)
    return _admin_user_out(db, target)


@app.get("/api/admin/rental-requests")
def admin_list_rental_requests(
    status: str = "all",
    db: Session = Depends(get_db),
    _admin: UserDB = Depends(require_admin),
):
    query = db.query(RentalRequestDB)
    if status in ("pending", "approved", "rejected"):
        query = query.filter(RentalRequestDB.status == status)
    reqs = query.order_by(RentalRequestDB.id.desc()).limit(100).all()
    user_ids = list({r.user_id for r in reqs})
    users = {u.id: u for u in db.query(UserDB).filter(UserDB.id.in_(user_ids)).all()} if user_ids else {}
    return {"requests": [_rental_request_to_dict(r, users.get(r.user_id)) for r in reqs]}


@app.post("/api/admin/rental-requests/{req_id}/decide")
def admin_decide_rental_request(
    req_id: int,
    body: AdminRentalDecision,
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin),
):
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="Decision must be 'approved' or 'rejected'")
    if body.duration_days is not None and body.duration_days > 3650:
        raise HTTPException(status_code=400, detail="Duration must be between 1 and 3650 days.")
    req_row = db.query(RentalRequestDB).filter(RentalRequestDB.id == req_id).first()
    if not req_row:
        raise HTTPException(status_code=404, detail="Rental request not found")
    if req_row.status != "pending":
        raise HTTPException(status_code=400, detail=f"Request is already {req_row.status}")
    target = db.query(UserDB).filter(UserDB.id == req_row.user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    _guard_target(admin, target)
    if body.decision == "approved" and _is_admin(target):
        raise HTTPException(status_code=400, detail="Admin accounts do not use ID rentals.")
    now = datetime.now(timezone.utc)
    change = None
    req_row.status = body.decision
    req_row.admin_note = (body.admin_note or "").strip() or None
    req_row.reviewed_by = admin.username
    req_row.reviewed_at = now.isoformat()

    if body.decision == "approved":
        days = body.duration_days if (body.duration_days and body.duration_days > 0) else req_row.requested_days
        base_dt = now
        if target.is_rented and target.rent_status == "active" and target.rent_expires_at:
            old_exp = _parse_iso_dt(target.rent_expires_at)
            if old_exp and old_exp > now:
                base_dt = old_exp
        new_exp = (base_dt + timedelta(days=days)).isoformat()
        target.is_rented = True
        target.is_active = True
        target.disabled_reason = None
        target.rent_status = "active"
        target.rent_expires_at = new_exp
        target.rent_plan_name = (body.plan_name or req_row.plan_name or f"{days} Days").strip()[:60]
        extending = base_dt > now
        _make_schedule(db, target, base_dt, days, float(body.rent_amount if body.rent_amount is not None else req_row.offered_amount or 0.0),
                       body.installments, body.installment_amounts, bool(body.rent_paid), admin.username, replace=not extending)
        max_a = body.rent_max_analyses if body.rent_max_analyses is not None else req_row.requested_max_analyses
        max_c = body.rent_max_chars if body.rent_max_chars is not None else req_row.requested_max_chars
        target.rent_max_analyses = max_a if (max_a and max_a > 0) else None
        target.rent_max_chars = max_c if (max_c and max_c > 0) else None
        change = _set_access(target, body.access_policy, body.access_extras)
        _check_rental_setup(target)
        _log_rental(
            db, target, action="approved_request", actor=admin.username,
            duration_days=days, amount=target.rent_amount, paid=target.rent_paid,
            expires_at=new_exp, details=body.admin_note or f"Approved request #{req_row.id} for {days} days",
        )
    else:
        _log_rental(
            db, target, action="rejected_request", actor=admin.username,
            duration_days=req_row.requested_days, amount=req_row.offered_amount,
            details=body.admin_note or f"Rejected request #{req_row.id}",
        )

    db.commit()
    db.refresh(req_row)
    _log_activity(target.id, target.username, f"admin.request_{body.decision}", actor=admin.username, ref_id=req_row.id, details=change)
    _stop_jobs_without_access(target.id)
    return _rental_request_to_dict(req_row, target)


@app.get("/api/admin/rental-logs")
def admin_list_rental_logs(
    user_id: Optional[int] = None,
    limit: int = 100,
    db: Session = Depends(get_db),
    _admin: UserDB = Depends(require_admin),
):
    limit = max(1, min(limit, 300))
    q = db.query(RentalLogDB)
    if user_id is not None:
        q = q.filter(RentalLogDB.user_id == user_id)
    logs = q.order_by(RentalLogDB.id.desc()).limit(limit).all()
    return {"logs": [_rental_log_to_dict(l) for l in logs]}


@app.get("/api/admin/payments")
def admin_list_payments(
    status: str = "all",
    user_id: Optional[int] = None,
    db: Session = Depends(get_db),
    admin: UserDB = Depends(require_admin),
):
    """Every installment (status: due, overdue, paid, cancelled or all) with the totals collected and still due."""
    q = db.query(RentInstallmentDB)
    if user_id is not None:
        q = q.filter(RentInstallmentDB.user_id == user_id)
    now = _now_s()
    if status in ("due", "paid", "cancelled"):
        q = q.filter(RentInstallmentDB.status == status)
    elif status == "overdue":
        q = q.filter(RentInstallmentDB.status == "due", RentInstallmentDB.seq > 1, RentInstallmentDB.due_at <= now)
    order = RentInstallmentDB.paid_at.desc() if status == "paid" else RentInstallmentDB.due_at.asc()
    rows = q.order_by(order, RentInstallmentDB.id.desc()).limit(300).all()
    users = {u.id: u for u in db.query(UserDB).filter(UserDB.id.in_({r.user_id for r in rows})).all()} if rows else {}
    totals = {}
    for key, cond in (("paid", RentInstallmentDB.status == "paid"), ("due", RentInstallmentDB.status == "due")):
        tq = db.query(func.coalesce(func.sum(RentInstallmentDB.amount_paise), 0), func.count(RentInstallmentDB.id)).filter(cond)
        if user_id is not None:
            tq = tq.filter(RentInstallmentDB.user_id == user_id)
        paise, n = tq.one()
        totals[key] = {"amount": payments.rupees(paise), "count": int(n)}
    oq = db.query(func.count(RentInstallmentDB.id)).filter(RentInstallmentDB.status == "due", RentInstallmentDB.seq > 1, RentInstallmentDB.due_at <= now)
    totals["overdue"] = {"count": int((oq.filter(RentInstallmentDB.user_id == user_id) if user_id is not None else oq).scalar())}
    return {
        "installments": [_installment_to_dict(r, users.get(r.user_id)) for r in rows],
        "totals": totals,
        "payments": payments.public_config(),
        "grace_days": payments.grace_days(),
        "notice_days": payments.notice_days(),
    }


def _admin_installment(db: Session, admin: UserDB, inst_id: int) -> tuple:
    inst = db.query(RentInstallmentDB).filter(RentInstallmentDB.id == inst_id).first()
    if inst is None:
        raise HTTPException(status_code=404, detail="Installment not found.")
    target = db.query(UserDB).filter(UserDB.id == inst.user_id).first()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_target(admin, target)
    return inst, target


@app.post("/api/admin/installments/{inst_id}/mark-paid")
def admin_mark_installment_paid(inst_id: int, body: InstallmentMarkBody, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Paid outside the app (cash, bank transfer, free). The ID opens at once if this was what kept it closed."""
    inst, target = _admin_installment(db, admin, inst_id)
    if inst.status != "due":
        raise HTTPException(status_code=409, detail=f"This installment is {inst.status}.")
    inst.status, inst.paid_at, inst.paid_via, inst.marked_by = "paid", _now_s(), "admin", admin.username
    inst.note = (body.note or "").strip()[:300] or "Marked paid by the admin"
    _refresh_dues(db, target)
    _log_rental(db, target, action="payment_marked", actor=admin.username, amount=payments.rupees(inst.amount_paise), paid=target.rent_paid,
                expires_at=target.rent_expires_at, details=f"{_installment_label(inst.seq, inst.count, inst.amount_paise)} marked paid: {inst.note}")
    db.commit()
    _log_activity(target.id, target.username, "admin.installment_paid", actor=admin.username, ref_id=inst.id)
    db.refresh(inst)
    return _installment_to_dict(inst, target)


@app.post("/api/admin/installments/{inst_id}/mark-unpaid")
def admin_mark_installment_unpaid(inst_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """Undo the admin's own "paid" mark. A payment made online cannot be undone here: refunds are made in the Razorpay dashboard."""
    inst, target = _admin_installment(db, admin, inst_id)
    if inst.status != "paid" or inst.paid_via != "admin":
        raise HTTPException(status_code=409, detail="Only an installment the admin marked paid can be marked unpaid again.")
    inst.status, inst.paid_at, inst.paid_via, inst.marked_by, inst.note = "due", None, None, admin.username, "Marked unpaid by the admin"
    _refresh_dues(db, target)
    _log_rental(db, target, action="payment_unmarked", actor=admin.username, amount=payments.rupees(inst.amount_paise), paid=target.rent_paid,
                expires_at=target.rent_expires_at, details=f"{_installment_label(inst.seq, inst.count, inst.amount_paise)} marked unpaid")
    db.commit()
    _log_activity(target.id, target.username, "admin.installment_unpaid", actor=admin.username, ref_id=inst.id)
    _stop_jobs_without_access(target.id)
    db.refresh(inst)
    return _installment_to_dict(inst, target)


ADMIN_PREVIEW_CHARS = 200


@app.get("/api/admin/annotations")
def admin_list_annotations(
    review_status: str = "all",
    user_id: Optional[int] = None,
    limit: int = 50,
    page: int = 1,
    db: Session = Depends(get_db),
    _admin: UserDB = Depends(require_admin),
):
    limit, page = max(1, min(limit, 200)), max(1, min(page, 1_000_000))
    q = db.query(AnnotationDB)
    if not _is_admin(_admin):                       # a co-admin does not see the texts of the owner or of co-admins
        protected = [u.id for u in db.query(UserDB).filter(or_(UserDB.role == "admin", UserDB.portal_admin == True)).all()  # noqa: E712
                     if _protected_account(u)]
        if protected:
            q = q.filter(AnnotationDB.user_id.notin_(protected))
    if review_status in ("pending", "approved", "rejected"):
        q = q.filter(AnnotationDB.review_status == review_status)
    if user_id is not None:
        q = q.filter(AnnotationDB.user_id == user_id)
    count = q.count()
    rows = q.order_by(AnnotationDB.id.desc()).offset((page - 1) * limit).limit(limit).all()
    uids = list({r.user_id for r in rows if r.user_id is not None})
    users = {u.id: u.username for u in db.query(UserDB).filter(UserDB.id.in_(uids)).all()} if uids else {}
    try:
        progress = {d["annotation_id"]: d.get("checked_percent") for d in
                    ner_collection.find({"annotation_id": {"$in": [r.id for r in rows]}}, {"annotation_id": 1, "checked_percent": 1})}
    except PyMongoError:
        progress = {}                               # the list still works without the progress
    items = []
    for r in rows:
        # A short preview only. Opening the full text is a separate, logged action (admin_open_annotation).
        items.append({
            "id": r.id, "username": users.get(r.user_id, "unknown"),
            "original_text": (r.original_text or "")[:ADMIN_PREVIEW_CHARS],
            "translated_text": (r.translated_text or "")[:ADMIN_PREVIEW_CHARS] or None,
            "source_lang": r.source_lang or "en", "target_lang": r.target_lang or "fr",
            "review_status": r.review_status or "pending",
            "checked_percent": progress.get(r.id),
        })
    return {"items": items, "total": count, "page": page, "pages": max(1, (count + limit - 1) // limit)}


@app.get("/api/admin/annotations/{annotation_id}")
def admin_open_annotation(annotation_id: int, db: Session = Depends(get_db), admin: UserDB = Depends(require_admin)):
    """A user's full saved text, read-only. The log row comes first: if it cannot be saved, the text is not shown."""
    row = db.query(AnnotationDB).filter(AnnotationDB.id == annotation_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Annotation not found")
    owner = db.query(UserDB).filter(UserDB.id == row.user_id).first() if row.user_id is not None else None
    _guard_target(admin, owner)
    try:
        mongo_doc = ner_collection.find_one({"annotation_id": annotation_id})
    except PyMongoError as e:
        logger.error(f"MongoDB read failed ({type(e).__name__})")
        raise HTTPException(status_code=503, detail="NER store unavailable.")
    username = owner.username if owner else "unknown"
    out = {**_build_response(row, mongo_doc).model_dump(), "username": username}
    if not _log_activity(owner.id if owner else None, username, "admin.view_annotation", actor=admin.username, ref_id=annotation_id):
        raise HTTPException(status_code=503, detail="Opening this text could not be recorded, so it is not shown. Please try again.")
    return out
