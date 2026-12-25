"""Item description -> HTS code, and HTS code + country -> duty."""
import json
import logging
import random
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Dict, Optional

import pycountry
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..services import classifier, llm, rulings
from ..services.embedding_service import embed_query
from ..services.indices import IndexManager
from ..services.tariff import NOT_INCLUDED, calculate, resolve_country
from .login import login

logger = logging.getLogger(__name__)
MAP = json.loads(Path(__file__).with_name("map.json").read_text(encoding="utf-8"))


def live_schedule():
    if not IndexManager.refresh():
        raise HTTPException(status_code=503, detail="No schedule is live yet. Make one live on the update page.")


# the login comes first: without it nothing is read
router = APIRouter(tags=["HTS"], dependencies=[Depends(login("APP_PASSWORD", "HTS")), Depends(live_schedule)])


class ClassifyRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class CodeRequest(BaseModel):
    parent_code: str


class DutyRequest(BaseModel):
    hts_code: str
    country: str
    entry_date: Optional[date] = None        # default: today
    claim_preference: bool = True            # trade agreement or program rate, if one applies
    customs_value: Optional[Decimal] = Field(default=None, ge=0)          # USD
    quantities: Dict[str, Annotated[Decimal, Field(ge=0)]] = {}          # by rate unit, e.g. {"kg": 120}


@router.post("/classify_and_suggest")
def classify_and_suggest(req: ClassifyRequest):
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Describe the item first.")
    try:
        return IndexManager.once(req.message, llm.MODEL + classifier.PROMPT, lambda: classifier.classify(
            req.message, IndexManager.hts_json_map, llm.ask, lambda text: IndexManager.headings(embed_query(text)), IndexManager.notes))
    except (llm.QuotaExceeded, RuntimeError) as e:  # the daily quota is used up, or the model is busy
        logger.warning("Classified without the model: %s", e)
        return classifier.without_model(IndexManager.headings(embed_query(req.message)), IndexManager.hts_json_map)
    except Exception as e:
        logger.exception("Classification failed")
        raise HTTPException(status_code=503, detail=f"The item could not be classified: {str(e)[:200]}")
    finally:
        llm.send_traces()


@router.post("/build_question")
def build_question(req: CodeRequest):
    """The next lines below a code, in the official wording, or the code itself when it is final."""
    code = req.parent_code.strip()
    if code not in IndexManager.hts_json_map:
        raise HTTPException(status_code=404, detail=f"Code {code} not found")
    codes = classifier.children(classifier.digits(code), IndexManager.hts_json_map)
    if not codes:
        return {"is_final": True, "final_code": code, "description": classifier.full_text(code, IndexManager.hts_json_map)}
    return {"is_final": False, "question": "Which of these describes the item?",
            "options": classifier.choices(codes, IndexManager.hts_json_map)}


@router.post("/get_final_duty")
def get_final_duty(req: DutyRequest):
    code, country = req.hts_code.strip(), req.country.strip()
    entry = IndexManager.hts_json_map.get(code)
    if not entry:
        raise HTTPException(status_code=404, detail=f"Code {code} not found")

    on = req.entry_date or date.today()
    since = datetime.strptime(IndexManager.schedule["effective"], "%m/%d/%Y").date()
    if on < since:
        raise HTTPException(status_code=422, detail=f"The loaded rates are in force since {since}. Earlier entries need that date's schedule.")

    general, special, column2 = IndexManager.get_rates_with_traversal(code)
    if general == "N/A":
        raise HTTPException(status_code=422, detail=f"{code} has no rate of its own. Use the 8 or 10 digit code.")

    duty = calculate(
        code, country, (general, special, column2), IndexManager.hts_json_map,
        IndexManager.countries, IndexManager.schedule,
        on=on, claim_preference=req.claim_preference,
        customs_value=req.customs_value, quantities=req.quantities,
    )
    return {
        "hts_code": code,
        "description": entry["description"],
        "country": country,
        "country_code": duty["alpha2"],
        "duty_rate": duty["label"],
        "duty_rate_num": duty["percent"],     # None when the rate is not a pure percentage
        "duty_amount": duty["duty_amount"],   # USD, None while missing_inputs is not empty
        "missing_inputs": duty["missing_inputs"],
        "program": duty["program"],
        "base_rate": duty["base"],
        "rates": {"general": general, "special": special or "N/A", "column2": column2 or "N/A"},
        "chapter99": duty["extras"],
        "section_232": duty["section_232"],   # other totals, each with what the goods must be
        "section_232_in_total": duty["in_total"],
        "schedule": f"{IndexManager.schedule['release']}, in force since {IndexManager.schedule['effective']}",
        "warnings": duty["warnings"],
        "not_included": NOT_INCLUDED,
    }


@router.get("/get_countries")
def get_countries():
    return {"countries": sorted(c.name for c in pycountry.countries),
            "schedule": f"{IndexManager.schedule['release']}, in force since {IndexManager.schedule['effective']}"}


@router.get("/examples")
def examples():
    """For the opening screen: products Customs ruled on, each from another country, with the duty of today."""
    codes = {classifier.digits(c): c for c in IndexManager.hts_json_map}
    full = [c for c in codes if len(c) == 10]
    shown, found = rulings.shipments(), {}
    for r in random.sample(shown, len(shown)):
        code, country = codes.get(r["code"]), resolve_country(r["origin"], IndexManager.countries)
        if len(r["code"]) != 10 or not code or country in found or country not in MAP["centers"]:
            continue
        duty = calculate(code, r["origin"], IndexManager.get_rates_with_traversal(code), IndexManager.hts_json_map, IndexManager.countries,
                         IndexManager.schedule, on=date.today(), claim_preference=False)
        if duty["percent"] is None or duty["section_232"] or duty["warnings"] or duty["program"] != "MFN":  # only totals that need no further facts
            continue
        found[country] = {"product": r["subject"], "ruling": f"{r['id']}, {r['year']}", "code": code, "from": r["origin"], "at": MAP["centers"][country], "duty": duty["percent"],
                          # how many codes are left at each step, and what the schedule calls it
                          "levels": [{"code": codes.get(r["code"][:n], r["code"][:n]), "left": sum(c.startswith(r["code"][:n]) for c in full),
                                      "text": IndexManager.hts_json_map.get(codes.get(r["code"][:n]), {}).get("description", "").rstrip(":")} for n in (2, 4, 8, 10) if n == 2 or r["code"][:n] in codes],
                          "parts": [f"Normal rate, {duty['base']}" if d is None else f"Extra duty {d['code']}, " + (f"{d['rate']}%" if d["how"] == "add" else f"at least {d['rate']}% in total")
                                    for d in (None, *duty["extras"])]}
        if len(found) == 8:
            break
    return {"map": MAP, "examples": list(found.values()), "rulings": rulings.count(), "notes": len(IndexManager.notes), "codes": len(full)}
