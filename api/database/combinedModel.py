"""The HTS tables of the database."""
import os
from datetime import datetime, timezone
from typing import Dict, List, Optional

from dotenv import load_dotenv
from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, Computed, DateTime, String
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlmodel import Field, SQLModel, UniqueConstraint

load_dotenv()
public_schema = os.getenv("PUBLIC_SCHEMA", "public")


# ------------------------------------------------------------
# public.document
# ------------------------------------------------------------
class Document(SQLModel, table=True):
    __tablename__ = "document"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    source_name: str = Field(nullable=False)
    source_type: str = Field(nullable=False)
    created_at: datetime = Field(
        nullable=False,
        default_factory=lambda: datetime.now(timezone.utc)
    )
    meta: Optional[Dict] = Field(default=None, sa_column=Column(JSONB))
    parent_doc_id: Optional[int] = Field(
        default=None,
        foreign_key=f"{public_schema}.document.id"
    )


# ------------------------------------------------------------
# public.node (with generated columns)
# ------------------------------------------------------------
class Node(SQLModel, table=True):
    __tablename__ = "node"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    level: Optional[str] = Field(default=None, max_length=50)
    hts_code: Optional[str] = Field(default=None, max_length=20)
    text: Optional[str] = Field(default=None)
    chapter_no: Optional[int] = None
    level_id: Optional[str] = Field(default=None, max_length=255)
    extra_metadata: Optional[Dict] = Field(
        default=None,
        sa_column=Column("metadata", JSONB)   # <-- renamed field, but DB column remains "metadata"
    )
    # Generated columns
    hts_code_clean: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String(20),
            Computed("regexp_replace(hts_code, '\\.', '', 'g')", persisted=True)
        )
    )
    search_vector: Optional[str] = Field(
        default=None,
        sa_column=Column(
            TSVECTOR,
            Computed("to_tsvector('english', COALESCE(text, ''))", persisted=True)
        )
    )
    enriched_text: Optional[str] = None
    embedding: Optional[List[float]] = Field(
        default=None,
        sa_column=Column(Vector(384))
    )
    document_id: int = Field(
        default=1,
        foreign_key=f"{public_schema}.document.id"
    )

# ------------------------------------------------------------
# public.hts_notes
# ------------------------------------------------------------
class HtsNotes(SQLModel, table=True):
    __tablename__ = "hts_notes"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    level: str = Field(nullable=False, max_length=20)
    level_id: int = Field(nullable=False)
    label: Optional[str] = None
    text: str = Field(nullable=False)
    section_id: Optional[int] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    search_vector: Optional[str] = Field(
        default=None,
        sa_column=Column(TSVECTOR, Computed("to_tsvector('english', COALESCE(text, ''))", persisted=True))
    )
    document_id: int = Field(
        default=1,
        foreign_key=f"{public_schema}.document.id"
    )

# ------------------------------------------------------------
# public.conferences
# ------------------------------------------------------------
class Conference(SQLModel, table=True):
    __tablename__ = "conferences"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(nullable=False, max_length=100)
    full_name: Optional[str] = None
    status: Optional[str] = Field(default="active", max_length=20)
    created_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

# ------------------------------------------------------------
# public.conference_country_relations
# ------------------------------------------------------------
class ConferenceCountryRelation(SQLModel, table=True):
    __tablename__ = "conference_country_relations"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key=f"{public_schema}.document.id")
    conference_id: int = Field(foreign_key=f"{public_schema}.conferences.id")
    country_id: int = Field(foreign_key=f"{public_schema}.country_master.id")
    created_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

# ------------------------------------------------------------
# public.program_country_conf_relations
# ------------------------------------------------------------
class ProgramCountryConfRelation(SQLModel, table=True):
    __tablename__ = "program_country_conf_relations"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key=f"{public_schema}.document.id")
    country_id: int = Field(foreign_key=f"{public_schema}.country_master.id")
    program_id: int = Field(foreign_key=f"{public_schema}.country_programs.id")
    spi_symbol: str = Field(nullable=False, max_length=10)
    status: Optional[str] = Field(default="confirmed", max_length=20)
    source_gn_number: Optional[int] = None
    eligibility_type: Optional[str] = Field(default="direct", max_length=20)
    conference_id: Optional[int] = Field(
        default=None,
        foreign_key=f"{public_schema}.conferences.id"
    )
    notes: Optional[str] = None
    created_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    updated_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

# ------------------------------------------------------------
# public.hts_feedback
# ------------------------------------------------------------
class HtsFeedback(SQLModel, table=True):
    __tablename__ = "hts_feedback"
    __table_args__ = {"schema": public_schema}

    id: str = Field(primary_key=True, max_length=50)
    description: str = Field(nullable=False)
    wrong_code: Optional[str] = Field(default=None, max_length=20)
    correct_code: str = Field(nullable=False, max_length=20)
    correct_chapter: Optional[str] = Field(default=None, max_length=5)
    failure_reason: Optional[str] = Field(default="F1_MATERIAL_CHAPTER", max_length=30)
    failure_reason_text: Optional[str] = None
    failure_detail: Optional[str] = None
    few_shot_example: Optional[str] = None
    product_name: Optional[str] = Field(default=None, max_length=200)
    head_noun: Optional[str] = Field(default=None, max_length=100)
    material: Optional[str] = Field(default=None, max_length=200)
    country: Optional[str] = Field(default=None, max_length=100)
    session_id: Optional[str] = Field(default=None, max_length=100)
    confidence: Optional[int] = Field(default=1)
    times_applied: Optional[int] = Field(default=0)
    embedding: Optional[List[float]] = Field(
        default=None,
        sa_column=Column(Vector(1024))
    )
    example_descriptions: Optional[List[str]] = Field(
        default=[],
        sa_column=Column(JSONB)
    )
    created_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True))
    )
    last_seen: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True))
    )
    applied_to_training: Optional[bool] = Field(default=False)
    applied_at: Optional[datetime] = None



# ------------------------------------------------------------
# public.country_master
# ------------------------------------------------------------
class CountryMaster(SQLModel, table=True):
    __tablename__ = "country_master"
    __table_args__ = {"schema": public_schema}

    id: int = Field(primary_key=True)  # not auto-increment (as per table)
    country: str = Field(nullable=False)
    gen3c_3a: Optional[str] = None
    gen3c_2a: Optional[str] = None
    gen3c_numeric: Optional[str] = None
    iso_3a: Optional[str] = None
    iso_2a: Optional[str] = None
    iso_3166_2: Optional[str] = None
    un_numeric: Optional[str] = None
    full_country_name: Optional[str] = None
    flag_code_hex: Optional[str] = None
    currency_id: Optional[int] = None

# ------------------------------------------------------------
# public.country_programs
# ------------------------------------------------------------
class CountryProgram(SQLModel, table=True):
    __tablename__ = "country_programs"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    spi_symbol: str = Field(nullable=False, max_length=40, unique=True)
    program_name: str = Field(nullable=False)
    gn_number: Optional[int] = None
    status: Optional[str] = Field(default="active", max_length=20)

# ------------------------------------------------------------
# public.hts_positive_feedback
# ------------------------------------------------------------
class HtsPositiveFeedback(SQLModel, table=True):
    __tablename__ = "hts_positive_feedback"
    __table_args__ = {"schema": public_schema}

    id: Optional[int] = Field(default=None, primary_key=True)
    query: str = Field(nullable=False)
    hts_code: str = Field(nullable=False, max_length=20)
    country: Optional[str] = Field(default=None, max_length=50)
    session_id: Optional[str] = Field(default=None, max_length=100)
    confidence_signal: Optional[int] = Field(default=1)
    created_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    # Add the unique constraint as a table argument (optional – SQLModel can handle via `sa_args`)
    __table_args__ = (
        UniqueConstraint('query', 'hts_code', 'country', name='hts_positive_feedback_query_hts_code_country_key'),
        {"schema": public_schema}
    )


# ------------------------------------------------------------
# public.gn_content_chunks
# ------------------------------------------------------------
class GnContentChunk(SQLModel, table=True):
    __tablename__ = "gn_content_chunks"
    __table_args__ = {"schema": public_schema}
 
    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key=f"{public_schema}.document.id")
    gn_number: Optional[int] = None  # empty for chapter notes and the rules of interpretation
    source: Optional[str] = None     # "GN 11", "Chapter 85", "GRI"
    source_subdivision: Optional[str] = None
    raw_text: str = Field(nullable=False)
    summary: Optional[str] = None
    applicable_hts_scope: Optional[str] = None
    structured_payload: Optional[Dict] = Field(default=None, sa_column=Column(JSONB))
 
 
# ------------------------------------------------------------
# public.gn_tags
# ------------------------------------------------------------
class GnTag(SQLModel, table=True):
    __tablename__ = "gn_tags"
    __table_args__ = {"schema": public_schema}
 
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(nullable=False, max_length=50, unique=True)
    description: Optional[str] = None
 
 
# ------------------------------------------------------------
# public.gn_chunk_tags
# ------------------------------------------------------------
class GnChunkTag(SQLModel, table=True):
    __tablename__ = "gn_chunk_tags"
    __table_args__ = {"schema": public_schema}
 
    chunk_id: int = Field(
        foreign_key=f"{public_schema}.gn_content_chunks.id", primary_key=True
    )
    tag_id: int = Field(
        foreign_key=f"{public_schema}.gn_tags.id", primary_key=True
    )
 

# ------------------------------------------------------------
# public.country_aliases
# ------------------------------------------------------------
class CountryAlias(SQLModel, table=True):
    __tablename__ = "country_aliases"
    __table_args__ = {"schema": public_schema}
 
    id: Optional[int] = Field(default=None, primary_key=True)
    alias_name: str = Field(nullable=False, max_length=200, unique=True)
    country_id: int = Field(foreign_key=f"{public_schema}.country_master.id")
    source: Optional[str] = Field(default="manual", max_length=50)
    notes: Optional[str] = None
    created_at: Optional[datetime] = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
