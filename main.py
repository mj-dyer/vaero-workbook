"""
Vaero API v0.2
FastAPI -- workbook generation + deal management
"""

import io, re, secrets, tempfile, os, traceback
from datetime import datetime, timezone
import httpx
from fastapi import FastAPI, HTTPException, BackgroundTasks, Request, Depends
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
RESEND_FROM = "Vaero Finance <noreply@vaerofinance.com>"

def _send_email(to: str, subject: str, html: str):
    if not RESEND_API_KEY or not to:
        return
    try:
        httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"},
            json={"from": RESEND_FROM, "to": [to], "subject": subject, "html": html},
            timeout=8
        )
    except Exception as e:
        print(f"[email] send failed: {e}")

def _email_deal_received(to: str, deal_id: str, aircraft: str, loan_amount: int):
    html = f"""
<div style="font-family:sans-serif;max-width:560px;margin:0 auto;color:#1a1a2e;padding:32px 24px">
  <img src="https://dev.vaerofinance.com/vaero_clean_logo_transparent.png" height="48" style="margin-bottom:24px"/>
  <h2 style="font-size:22px;font-weight:600;margin-bottom:8px;color:#071428">Application Received</h2>
  <p style="color:#4a6480;font-size:15px;line-height:1.6;margin-bottom:24px">
    Your financing application for the <strong>{aircraft}</strong> has been received and is under review.
    We're building your complete credit package and will notify you when it's been distributed to qualified lenders.
  </p>
  <div style="background:#f4f6f9;border-radius:8px;padding:16px 20px;margin-bottom:24px">
    <div style="font-size:12px;color:#8a9ab0;text-transform:uppercase;letter-spacing:0.06em;margin-bottom:4px">Application Reference</div>
    <div style="font-size:17px;font-weight:700;color:#071428;font-family:monospace">{deal_id}</div>
  </div>
  <p style="color:#8a9ab0;font-size:12px;line-height:1.6">
    Questions? Reply to this email or contact us at <a href="mailto:originations@vaerofinance.com" style="color:#c8a96e">originations@vaerofinance.com</a>
  </p>
  <div style="border-top:1px solid #e8ecf0;margin-top:32px;padding-top:16px;font-size:11px;color:#b0bcc8">
    Vaero Finance · Aviation Finance Intelligence · <a href="https://vaerofinance.com" style="color:#c8a96e">vaerofinance.com</a>
  </div>
</div>"""
    _send_email(to, f"Application Received — {aircraft}", html)

def _email_deal_distributed(to: str, deal_id: str, aircraft: str, lender_count: int):
    html = f"""
<div style="font-family:sans-serif;max-width:560px;margin:0 auto;color:#1a1a2e;padding:32px 24px">
  <img src="https://dev.vaerofinance.com/vaero_clean_logo_transparent.png" height="48" style="margin-bottom:24px"/>
  <h2 style="font-size:22px;font-weight:600;margin-bottom:8px;color:#071428">Your Deal Is Live</h2>
  <p style="color:#4a6480;font-size:15px;line-height:1.6;margin-bottom:24px">
    Your credit package for the <strong>{aircraft}</strong> has been distributed to <strong>{lender_count} qualified lender{"s" if lender_count != 1 else ""}</strong>.
    Lenders are reviewing your package — you'll hear from us as term sheets come in.
  </p>
  <div style="background:#f4f6f9;border-radius:8px;padding:16px 20px;margin-bottom:24px">
    <div style="font-size:12px;color:#8a9ab0;text-transform:uppercase;letter-spacing:0.06em;margin-bottom:4px">Application Reference</div>
    <div style="font-size:17px;font-weight:700;color:#071428;font-family:monospace">{deal_id}</div>
  </div>
  <p style="color:#4a6480;font-size:14px;line-height:1.6">
    Your identity remains protected. Lenders see your financial profile and aircraft details — not your name — until you choose to engage.
  </p>
  <div style="border-top:1px solid #e8ecf0;margin-top:32px;padding-top:16px;font-size:11px;color:#b0bcc8">
    Vaero Finance · Aviation Finance Intelligence · <a href="https://vaerofinance.com" style="color:#c8a96e">vaerofinance.com</a>
  </div>
</div>"""
    _send_email(to, f"Your Deal Is Live — {lender_count} Lender{"s" if lender_count != 1 else ""} Reviewing", html)

def _email_ioi_received(to: str, deal_id: str, aircraft: str, institution: str):
    html = f"""
<div style="font-family:sans-serif;max-width:560px;margin:0 auto;color:#1a1a2e;padding:32px 24px">
  <img src="https://dev.vaerofinance.com/vaero_clean_logo_transparent.png" height="48" style="margin-bottom:24px"/>
  <h2 style="font-size:22px;font-weight:600;margin-bottom:8px;color:#071428">Term Sheet Received</h2>
  <p style="color:#4a6480;font-size:15px;line-height:1.6;margin-bottom:24px">
    A lender has submitted an Indication of Interest on your <strong>{aircraft}</strong> financing.
    Log in to your Vaero Finance dashboard to review the terms.
  </p>
  <div style="background:#f4f6f9;border-radius:8px;padding:16px 20px;margin-bottom:24px">
    <div style="font-size:12px;color:#8a9ab0;text-transform:uppercase;letter-spacing:0.06em;margin-bottom:4px">Application Reference</div>
    <div style="font-size:17px;font-weight:700;color:#071428;font-family:monospace">{deal_id}</div>
  </div>
  <div style="margin-bottom:24px">
    <a href="https://dev.vaerofinance.com" style="display:inline-block;background:#c8a96e;color:#fff;font-weight:600;font-size:14px;padding:12px 28px;border-radius:4px;text-decoration:none;letter-spacing:0.04em">
      View Term Sheet →
    </a>
  </div>
  <div style="border-top:1px solid #e8ecf0;margin-top:32px;padding-top:16px;font-size:11px;color:#b0bcc8">
    Vaero Finance · Aviation Finance Intelligence · <a href="https://vaerofinance.com" style="color:#c8a96e">vaerofinance.com</a>
  </div>
</div>"""
    _send_email(to, f"Term Sheet Received — {aircraft}", html)

def _email_lender_portal_access(to: str, institution: str, link: str):
    html = f"""
<div style="font-family:sans-serif;max-width:560px;margin:0 auto;color:#1a1a2e;padding:32px 24px">
  <img src="https://dev.vaerofinance.com/vaero_clean_logo_transparent.png" height="48" style="margin-bottom:24px"/>
  <h2 style="font-size:22px;font-weight:600;margin-bottom:8px;color:#071428">Your Vaero Finance Lender Portal Access</h2>
  <p style="color:#4a6480;font-size:15px;line-height:1.6;margin-bottom:24px">
    <strong>{institution}</strong> has been approved on the Vaero Finance platform. Use the link below to access your
    lender portal — no password required.
  </p>
  <div style="margin-bottom:24px">
    <a href="{link}" style="display:inline-block;background:#c8a96e;color:#fff;font-weight:600;font-size:14px;padding:12px 28px;border-radius:4px;text-decoration:none;letter-spacing:0.04em">
      Access Lender Portal →
    </a>
  </div>
  <p style="color:#8a9ab0;font-size:12px;line-height:1.6">
    This link is unique to your institution — please don't share it outside your organization. Contact
    <a href="mailto:originations@vaerofinance.com" style="color:#c8a96e">originations@vaerofinance.com</a> if you need a new link.
  </p>
  <div style="border-top:1px solid #e8ecf0;margin-top:32px;padding-top:16px;font-size:11px;color:#b0bcc8">
    Vaero Finance · Aviation Finance Intelligence · <a href="https://vaerofinance.com" style="color:#c8a96e">vaerofinance.com</a>
  </div>
</div>"""
    _send_email(to, "Your Vaero Finance Lender Portal Access", html)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Any, List, Optional

from generate_workbook import generate_workbook
from generate_memo import generate_memo
from deals_engine import run_analysis
from routing_engine import match_lenders, rank_and_cap, suggest_relaxations, is_deal_time_sensitive, match_existing_client
from deals_store import (
    save_deal, load_deal, list_deals, list_deals_by_user, list_deals_admin,
    update_deal_status, save_ioi, load_iois, generate_deal_id,
    save_ioi_feedback, load_declined_iois, clear_ioi_decline,
    save_lead, mark_lead_converted,
    save_lender_application, list_lenders, get_lender, update_lender, delete_lender,
    record_distributions, get_deal_distributions, get_lender_distribution_stats,
    record_lender_decline, delete_deals_by_borrower_name_prefix,
    save_lender_preapproved,
)
from bio_engine import generate_bio

app = FastAPI(title="Vaero API", version="0.2.0")

ALLOWED_ORIGINS = [
    "https://vaerofinance.com",
    "https://dev.vaerofinance.com",
    "https://lender.vaerofinance.com",
    "https://partner.vaerofinance.com",
    "https://ops.vaerofinance.com",
    "https://aire-logix-brand-preview.vercel.app",
    "https://lender-brand-preview.vercel.app",
    "https://vaero-chat-onboarding.vercel.app",
    "http://localhost:8123",
    "http://localhost:8177",
    "http://localhost:3000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)

@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=429, content={"detail": "Too many requests — please slow down and try again shortly."})

# ── Auth ───────────────────────────────────────────────────────────────────────
# Verifies the Supabase-issued JWT that both the borrower app and lender portal
# attach as "Authorization: Bearer <token>". Supabase signs session tokens with
# an asymmetric key (ES256) identified by a "kid" in the token header — the
# actual public key has to be looked up from Supabase's JWKS endpoint per-token,
# not a single static secret. SUPABASE_JWT_SECRET (the legacy HS256 shared
# secret) is kept as a fallback for any pre-existing HS256 tokens, but new
# tokens all come through as ES256 now. Until the JWKS lookup or the legacy
# secret can verify a token, every request through this dependency fails closed
# (503 if nothing is configured at all, 401 otherwise) rather than silently
# bypassing auth.
import jwt as _pyjwt
from jwt import PyJWKClient

SUPABASE_JWT_SECRET = os.environ.get("SUPABASE_JWT_SECRET", "")
SUPABASE_PROJECT_URL = "https://nubwhrwmxibfrmfitucg.supabase.co"
_jwks_client = PyJWKClient(f"{SUPABASE_PROJECT_URL}/auth/v1/.well-known/jwks.json")

def get_current_user(request: Request) -> dict:
    if not SUPABASE_JWT_SECRET:
        raise HTTPException(status_code=503, detail="Auth not configured on the server")
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed Authorization header")
    token = auth_header[len("Bearer "):]
    try:
        alg = _pyjwt.get_unverified_header(token).get("alg", "")
        if alg == "HS256":
            payload = _pyjwt.decode(
                token,
                SUPABASE_JWT_SECRET,
                algorithms=["HS256"],
                audience="authenticated",
            )
        else:
            signing_key = _jwks_client.get_signing_key_from_jwt(token)
            payload = _pyjwt.decode(
                token,
                signing_key.key,
                algorithms=[alg or "ES256"],
                audience="authenticated",
            )
    except _pyjwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Session expired — please log in again")
    except _pyjwt.PyJWTError as e:
        try:
            unverified = _pyjwt.decode(token, options={"verify_signature": False})
            header = _pyjwt.get_unverified_header(token)
            print(f"[auth] JWT rejected: {type(e).__name__}: {e} | header={header} | "
                  f"iss={unverified.get('iss')} aud={unverified.get('aud')} exp={unverified.get('exp')} "
                  f"sub={unverified.get('sub')}")
        except Exception as decode_err:
            print(f"[auth] JWT rejected: {type(e).__name__}: {e} | could not decode unverified claims: {decode_err}")
        raise HTTPException(status_code=401, detail="Invalid session")
    return payload  # payload["sub"] = Supabase user UUID, payload["email"] = email

# Minimal admin gate -- one operator today, so a plain email allowlist is the
# proportionate choice over a full roles table. Set CT_ADMIN_EMAILS on Railway
# (comma-separated) to whoever should be able to reach /admin/lenders*.
#
# Root cause of the earlier ADMIN_EMAILS mystery (2026-11-21): new Railway
# variables sit in "staged changes" until explicitly applied via the project
# canvas's "Apply changes" banner -- neither a code-triggered deploy nor a
# manual service restart applies pending variable changes on their own.
# Pre-existing variables (ANTHROPIC_API_KEY, DATABASE_URL, SUPABASE_JWT_SECRET)
# worked because they'd been committed long ago; anything added afterward sat
# unapplied indefinitely. Not a platform bug -- just an easy-to-miss step.
_raw_admin_emails = os.environ.get("CT_ADMIN_EMAILS", "")
ADMIN_EMAILS = set(
    e.strip().lower() for e in _raw_admin_emails.split(",") if e.strip()
)

def require_admin(user: dict = Depends(get_current_user)) -> dict:
    email = (user.get("email") or "").strip().lower()
    if not ADMIN_EMAILS or email not in ADMIN_EMAILS:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def generate_lender_portal_token() -> str:
    return secrets.token_urlsafe(32)


def get_current_lender(request: Request) -> dict:
    """Separate from get_current_user entirely -- lender portal access is a
    plain opaque bearer token tied directly to a lender record (magic-link
    auth, no password), not a Supabase JWT. Added 2026-11-23 specifically so
    there's a real, unambiguous lender identity behind every IOI/decline
    instead of a free-typed institution name. O(n) lookup over all lenders
    per request -- fine at current lender-pool scale, revisit with a real
    index if that pool gets large.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed Authorization header")
    token = auth_header[len("Bearer "):]
    lender = next((l for l in list_lenders() if l.get("portalAccessToken") == token), None)
    if not lender:
        raise HTTPException(status_code=401, detail="Invalid or expired access link")
    if lender.get("status") != "approved":
        raise HTTPException(status_code=403, detail="This lender account is not currently approved")
    return lender

class WorkbookRequest(BaseModel):
    analysis: Any

class MemoRequest(BaseModel):
    analysis: Any
    loanPrefs: Optional[dict] = {}
    borrowerProfile: Optional[dict] = None

class DealSubmission(BaseModel):
    personal: dict
    aircraft: dict
    financial: dict
    loanPrefs: dict
    borrowerType: Optional[str] = "individual"
    transactionType: Optional[str] = "purchase"
    aircraftOwnership: Optional[str] = "whole"  # "whole" | "fractional" -- borrower's own stated intent
    profile: Optional[dict] = {}
    pgType: Optional[str] = None
    guarantorType: Optional[str] = None
    principalPGAvailable: Optional[str] = None
    speType: Optional[str] = None  # "personal" | "operating_co" | "separate_entity"
    spe_guarantorType: Optional[str] = None  # "operating_co" | "individual" | "both" -- only when speType=="separate_entity"
    specSheet: Optional[dict] = None  # {base64: str, filename: str}
    documentsSummary: Optional[list] = None  # [{categoryId, label, uploaded: bool}] -- which document categories the borrower actually uploaded something to, for lender-facing pre-engagement visibility
    existingBankRelationships: Optional[List[str]] = None  # institution names the borrower self-reported a primary banking relationship with -- matched against the live lender pool at match-time in routing_engine.py, not frozen here
    submittedDate: Optional[str] = None  # client-computed local date (YYYY-MM-DD) — server has no reliable way to know the borrower's timezone

class StatusUpdate(BaseModel):
    status: str


class Section11Request(BaseModel):
    raw_response: str          # Full spreading prompt response text
    deal_id: Optional[str] = None  # If provided, updates existing deal
    borrower_name: Optional[str] = None


class IOIFeedback(BaseModel):
    institution: str
    reasons: list = []


class IOIReconsider(BaseModel):
    institution: str


class IOISubmission(BaseModel):
    institution: str
    officerName: str
    officerEmail: str
    officerTitle: Optional[str] = ""
    officerPhone: Optional[str] = ""
    # "fixed" or "floating" — a real structured type instead of inferring it
    # from the index string. Defaults to "fixed" for pre-existing call sites
    # (upload-based IOI placeholder) that don't send this yet.
    rateType: Optional[str] = "fixed"
    allInRate: float
    spread: Optional[int] = None
    index: Optional[str] = "SOFR OIS"
    term: int
    structure: Optional[str] = "Balloon"
    maxLtv: Optional[float] = None
    recourse: Optional[str] = "Full Recourse"
    prepay: Optional[str] = ""
    conditions: Optional[list] = []
    notes: Optional[str] = ""
    expiryDate: Optional[str] = ""
    ackNonBinding: Optional[bool] = True
    ackNonCirc: Optional[bool] = True
    ackIdentity: Optional[bool] = True


@app.get("/")
def health():
    return {"status": "ok", "service": "Vaero API", "version": "0.2.0"}


@app.post("/workbook")
def generate(req: WorkbookRequest, lender: dict = Depends(get_current_lender)):
    try:
        analysis = req.analysis
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name
        generate_workbook(analysis, tmp_path)
        with open(tmp_path, "rb") as f:
            content = f.read()
        os.unlink(tmp_path)
        borrower = re.sub(r"[^\x00-\x7F]", "", analysis.get("borrowerName", "Deal"))
        borrower = re.sub(r"[^a-zA-Z0-9]", "_", borrower).strip("_")
        borrower = re.sub(r"_+", "_", borrower) or "Deal"
        date = re.sub(r"[^a-zA-Z0-9-]", "", analysis.get("analysisDate", "draft"))
        filename = f"Vaero_UW_Workbook_{borrower}_{date}.xlsx"
        return StreamingResponse(
            io.BytesIO(content),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/memo")
def generate_credit_memo(req: MemoRequest, lender: dict = Depends(get_current_lender)):
    try:
        analysis = req.analysis
        content = generate_memo(
            analysis=analysis,
            loan_prefs=req.loanPrefs or {},
            borrower_profile=req.borrowerProfile or {},
        )
        borrower = re.sub(r"[^\x00-\x7F]", "", analysis.get("borrowerName", "Deal"))
        borrower = re.sub(r"[^a-zA-Z0-9]", "_", borrower).strip("_")
        borrower = re.sub(r"_+", "_", borrower) or "Deal"
        date = re.sub(r"[^a-zA-Z0-9-]", "", analysis.get("analysisDate", "draft"))
        filename = f"Vaero_Credit_Memo_{borrower}_{date}.docx"
        return StreamingResponse(
            io.BytesIO(content),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/deals")
@limiter.limit("10/hour")
def submit_deal(request: Request, submission: DealSubmission, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    try:
        data = submission.dict()
        print(f"[/deals] keys={list(data.keys())}")

        deal_id = generate_deal_id()
        data["applicationId"] = deal_id
        print(f"[/deals] id={deal_id}")

        analysis = run_analysis(data)

        aircraft = data.get("aircraft", {})
        personal = data.get("personal", {})

        # Inject fields not derived by the analysis engine
        if aircraft.get("hangarIdent"):
            analysis.setdefault("aircraft", {})["hangarIdent"] = aircraft["hangarIdent"]
        # baseCity is passive/display-only -- never used for routing, so a
        # misspelling is harmless. baseState is the authoritative dropdown
        # value the routing engine actually gates geography on when no
        # airport code was given. baseCityState (legacy combined free-text
        # field) is kept for deals submitted before this split existed.
        if aircraft.get("baseCity"):
            analysis.setdefault("aircraft", {})["baseCity"] = aircraft["baseCity"]
        if aircraft.get("baseState"):
            analysis.setdefault("aircraft", {})["baseState"] = aircraft["baseState"]
        if aircraft.get("baseCityState"):
            analysis.setdefault("aircraft", {})["baseCityState"] = aircraft["baseCityState"]
        # run_analysis() only extracts firstName/lastName/email out of `personal`
        # for its own borrower-name/email fields -- phone and mailing address
        # are never derived by the engine, so merge them into deal["profile"]
        # (the same object Control Tower's Profile tab already reads) here.
        data.setdefault("profile", {}).update({
            "phone": personal.get("phone", ""),
            "street": personal.get("street", ""),
            "suite": personal.get("suite", ""),
            "city": personal.get("city", ""),
            "state": personal.get("state", ""),
            "zip": personal.get("zip", ""),
            "contactName": personal.get("contactName", ""),
            "contactTitle": personal.get("contactTitle", ""),
            "existingBankRelationships": data.get("existingBankRelationships") or [],
        })
        if data.get("borrowerType") == "private_company":
            corp_financial = data.get("financial", {})
            data["profile"]["entityName"] = corp_financial.get("entityName", "")
            data["profile"]["stateOfFormation"] = corp_financial.get("stateOfFormation", "")
            data["profile"]["yearsInOperation"] = corp_financial.get("yearsInOperation", "")
            data["profile"]["financialStatementQuality"] = corp_financial.get("financialStatementQuality", "")
            data["profile"]["taxReturnsProvided"] = bool(corp_financial.get("taxReturnsProvided", False))
            data["profile"]["docsChecklist"] = corp_financial.get("docsChecklist", {})

        # The corporate (private_company) wizard path never asks the
        # individual-borrower pgType question ("full_pg" vs "non_recourse")
        # -- it captures recourse structure via spe_guarantorType (who is
        # guaranteeing the transaction: the operating company, an
        # individual, or both). Titling structure (operating company vs.
        # a separate holding entity) doesn't affect this -- it's a
        # closing-document detail, not a lender-fit question -- so it's
        # deliberately not asked or read here. Every path the wizard
        # currently exposes has SOME real obligor beyond the aircraft;
        # there's no true non-recourse/asset-only option yet. Leaving
        # pgType unset here (the old behavior) silently defaulted every
        # corporate deal to "non_recourse", excluding it from every
        # full-recourse-only lender regardless of what the borrower
        # actually indicated.
        if data.get("borrowerType") == "private_company":
            spe_guarantor = data.get("spe_guarantorType", "")
            if spe_guarantor in ("operating_co", "individual", "both"):
                data["pgType"] = "full_pg"

        deal = {
            "dealId": deal_id,
            "applicationId": deal_id,
            "status": "select_lender_pool",
            "stage": "select_lender_pool",
            "ioiCount": 0,
            # Prefer the borrower's own local date over the server's UTC clock —
            # a naive datetime.now() on a UTC-hosted server reads as "tomorrow"
            # for any US-timezone borrower submitting in the evening.
            "receivedDate": data.get("submittedDate") or analysis["analysisDate"],
            "borrowerName": analysis["borrowerName"],
            "borrowerEmail": personal.get("email", ""),
            "borrowerUserId": user["sub"],
            "aircraft": (str(aircraft.get("year","")) + " " + str(aircraft.get("make","")) + " " + str(aircraft.get("model",""))).strip(),
            "aircraftSub": (
                str(aircraft.get("engineProgram","No program")) + " · " +
                (str(aircraft.get("registration","")).strip() or "N-reg") + " · " +
                "{:,}".format(int(str(aircraft.get("aftt","0")).replace(",","") or 0)) + " AFTT"
            ),
            "loanAmount": analysis["transaction"]["loanAmount"],
            "ltv": analysis["transaction"]["ltv"],
            "gdscr": analysis.get("gdscr", {}).get("gdscr", 0),
            "nwCoverage": analysis["balanceSheet"]["netWorthCoverage"],
            "flagCount": len(analysis["flags"]),
            "criticalFlags": len([f for f in analysis["flags"] if f.get("severity") == "CRITICAL"]),
            "aircraftBase": " — ".join(filter(None, [
                aircraft.get("hangarIdent", ""),
                ", ".join(filter(None, [aircraft.get("baseCity", ""), aircraft.get("baseState", "")])) or aircraft.get("baseCityState", ""),
            ])),
            "dealType": data.get("borrowerType", "individual"),
            "analysis": analysis,
            "transactionType": data.get("transactionType", "purchase"),
            "borrowerType": data.get("borrowerType", "individual"),
            "aircraftOwnership": data.get("aircraftOwnership", "whole"),
            "profile": data.get("profile", {}),
            "loanPrefs": data.get("loanPrefs", {}),
            "documentsSummary": data.get("documentsSummary") or [],
            "pgType": data.get("pgType") or "",
            "guarantorType": data.get("guarantorType") or "",
            "principalPGAvailable": data.get("principalPGAvailable") or "",
        }

        if submission.specSheet and submission.specSheet.get("base64"):
            deal["specSheet"] = submission.specSheet

        save_deal(deal)
        print(f"[/deals] saved {deal_id}")

        # Mark any pre-account lead for this email as converted, so follow-up
        # logic knows not to nudge someone who already finished. Never let a
        # lead-matching issue break a real submission.
        try:
            if personal.get("email"):
                mark_lead_converted(personal["email"], deal_id)
        except Exception as lead_err:
            print(f"[/deals] lead conversion mark failed (non-fatal): {lead_err}")

        # Fire bio research immediately in the background — ready before underwriter opens the deal
        background_tasks.add_task(
            generate_bio,
            deal_id,
            analysis["borrowerName"],
            data.get("borrowerType", "individual"),
            data.get("profile", {}),
            analysis,
        )

        # Confirmation email to borrower
        borrower_email = personal.get("email", "")
        print(f"[email] borrower_email={borrower_email!r}")
        if borrower_email:
            background_tasks.add_task(
                _email_deal_received,
                borrower_email,
                deal_id,
                deal["aircraft"],
                analysis["transaction"]["loanAmount"],
            )
            print(f"[email] deal_received queued for {borrower_email}")

        return {
            "success": True,
            "dealId": deal_id,
            "applicationId": deal_id,
            "status": "select_lender_pool",
            "gdscr": analysis.get("gdscr", {}).get("gdscr", 0),
            "loanAmount": analysis["transaction"]["loanAmount"],
            "aircraft": deal["aircraft"],
            # Prefer the borrower's own local date over the server's UTC clock —
            # a naive datetime.now() on a UTC-hosted server reads as "tomorrow"
            # for any US-timezone borrower submitting in the evening.
            "receivedDate": data.get("submittedDate") or analysis["analysisDate"],
        }

    except Exception as e:
        err = traceback.format_exc()
        print(f"[/deals] ERROR:\n{err}")
        raise HTTPException(status_code=500, detail=str(e))


class LeadCapture(BaseModel):
    email: str
    firstName: Optional[str] = ""
    lastName: Optional[str] = ""
    # Whatever the wizard's opening-sequence state looks like at the moment
    # Personal Info is completed -- deliberately untyped/opaque, same reason
    # IOI/deal data is stored as a JSON blob rather than a rigid schema: this
    # is a pre-account capture and the wizard's early steps can evolve
    # without needing a matching backend change every time.
    openingAnswers: Optional[dict] = {}


@app.post("/leads")
@limiter.limit("20/hour")
def capture_lead(request: Request, lead: LeadCapture):
    email = (lead.email or "").strip()
    if "@" not in email:
        raise HTTPException(status_code=400, detail="Valid email required")
    try:
        save_lead(email, lead.dict())
        return {"success": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Lender onboarding ──────────────────────────────────────────────────────────

class LenderContact(BaseModel):
    name: str
    title: str
    email: str
    phones: Optional[List[str]] = []


class LenderApplication(BaseModel):
    institutionName: str
    # national_bank | regional_bank | community_bank | credit_union | non_bank_lender | private_bank | other
    institutionType: Optional[str] = ""
    institutionAssetSize: Optional[str] = ""  # bracket, e.g. "under_1b" | "1b_10b" | "10b_50b" | "50b_250b" | "over_250b"
    institutionAddressLine1: Optional[str] = ""
    institutionAddressLine2: Optional[str] = ""
    institutionCity: Optional[str] = ""
    institutionState: Optional[str] = ""
    institutionZip: Optional[str] = ""
    contacts: List[LenderContact] = []
    structureAppetite: Optional[list] = []  # subset of balloon | interest_only | fully_amortizing
    rateTypePreference: Optional[str] = "both"  # fixed | floating | both
    recoursePreference: Optional[str] = ""  # full | limited | non_recourse
    # clean_only | flagged_with_offset | higher_risk_story -- self-reported, data-only
    # for now (shown in Control Tower, not yet consumed by routing_engine.py; credit-
    # tier/GDSCR-based matching was discussed and explicitly tabled 2026-11-22 --
    # too many potential miscalculation points for too little gained, per Matt).
    # Wire into routing as a real gate only if/when that decision gets revisited.
    creditAppetite: Optional[str] = ""
    aircraftCategoryAppetite: Optional[list] = []  # piston | turboprop | vlj | light_jet | midsize_jet | super_mid_jet | large_jet | ultra_long_range
    fractionalShareAppetite: Optional[bool] = False  # distinct from whole-aircraft category appetite -- fractional is a different collateral/legal structure
    maxAircraftAgeOrigination: Optional[float] = None
    conditionAppetite: Optional[list] = []  # new | pre_owned
    constructionFinancingAppetite: Optional[bool] = False  # only meaningful when conditionAppetite includes "new"
    maxTermYears: Optional[float] = None
    borrowerTypeAppetite: Optional[list] = []  # individual | trust | llc | corporate
    citizenshipRestriction: Optional[str] = ""  # us_only | open_non_us
    loanPurposeAppetite: Optional[list] = []  # purchase | refinance | cash_out
    prepaymentPreferences: Optional[list] = []  # subset of negotiable | step_down | yield_maintenance | lockout
    originationPosture: Optional[list] = []  # subset of leads_only | leads_and_syndicates | does_not_lead
    participationAppetite: Optional[bool] = False  # open to participating in deals led by another institution
    typicalTimeToClose: Optional[str] = ""  # 1_2_weeks | 2_4_weeks | 30_45_days | 45_60_days
    timeSensitiveDealsAppetite: Optional[bool] = False  # willingness to be routed rush/time-sensitive deals, separate from baseline speed
    maxLtv: Optional[float] = None
    dealSizeMin: Optional[float] = None
    dealSizeMax: Optional[float] = None
    fullyAmortizingMaxDealSize: Optional[float] = None  # only meaningful when structureAppetite includes "fully_amortizing"
    thirdPartyCharterAppetite: Optional[bool] = False  # opt-in; maxCharterPct only meaningful when true
    maxCharterPct: Optional[float] = None  # Part 135 3rd party charter appetite, 0-100
    charterOperatorFinancingAppetite: Optional[bool] = False  # open to deals where repayment source is primarily charter income
    geographyScope: Optional[str] = "national"  # national | regional
    geographyStates: Optional[List[str]] = []  # used when geographyScope == "regional"
    internationalAppetite: Optional[bool] = False
    internationalCountries: Optional[List[str]] = []
    billingContactName: Optional[str] = ""
    billingEmail: Optional[str] = ""
    billingAddressLine1: Optional[str] = ""
    billingAddressLine2: Optional[str] = ""
    billingCity: Optional[str] = ""
    billingState: Optional[str] = ""
    billingZip: Optional[str] = ""
    tosAccepted: bool = False
    tosVersion: Optional[str] = ""


@app.get("/lenders/public-names")
def get_public_lender_names():
    """Public, unauthenticated, read-only -- institution names of approved
    lenders ONLY (no other lender data), for the borrower wizard's existing-
    banking-relationship typeahead. Deliberately mixed client-side with a
    long static list of non-pool banks so a borrower can never tell which
    names returned here are actually in the pool."""
    names = [l.get("institutionName", "") for l in list_lenders() if l.get("status") == "approved"]
    return {"names": [n for n in names if n]}


@app.post("/lender-applications")
@limiter.limit("10/hour")
def submit_lender_application(request: Request, application: LenderApplication):
    if not application.contacts or "@" not in application.contacts[0].email:
        raise HTTPException(status_code=400, detail="At least one contact with a valid email is required")
    if not application.tosAccepted:
        raise HTTPException(status_code=400, detail="Terms of Service acceptance is required")
    try:
        lender_id = save_lender_application(application.dict())
        return {"success": True, "lenderId": lender_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class LenderUpdate(BaseModel):
    status: Optional[str] = None  # pending | approved | declined | inactive
    institutionName: Optional[str] = None
    institutionType: Optional[str] = None
    institutionAssetSize: Optional[str] = None
    institutionAddressLine1: Optional[str] = None
    institutionAddressLine2: Optional[str] = None
    institutionCity: Optional[str] = None
    institutionState: Optional[str] = None
    institutionZip: Optional[str] = None
    contacts: Optional[List[LenderContact]] = None
    structureAppetite: Optional[list] = None
    rateTypePreference: Optional[str] = None
    recoursePreference: Optional[str] = None
    creditAppetite: Optional[str] = None
    priorityWeight: Optional[int] = None
    pinned: Optional[bool] = None
    existingClientPreferenceNote: Optional[str] = None  # admin-only reference note, e.g. "known to prefer existing clients" -- informational, does not drive any matching/routing logic
    aircraftCategoryAppetite: Optional[list] = None
    fractionalShareAppetite: Optional[bool] = None
    maxAircraftAgeOrigination: Optional[float] = None
    conditionAppetite: Optional[list] = None
    constructionFinancingAppetite: Optional[bool] = None
    maxTermYears: Optional[float] = None
    borrowerTypeAppetite: Optional[list] = None
    citizenshipRestriction: Optional[str] = None
    loanPurposeAppetite: Optional[list] = None
    prepaymentPreferences: Optional[list] = None
    originationPosture: Optional[list] = None
    participationAppetite: Optional[bool] = None
    typicalTimeToClose: Optional[str] = None
    timeSensitiveDealsAppetite: Optional[bool] = None
    maxLtv: Optional[float] = None
    dealSizeMin: Optional[float] = None
    dealSizeMax: Optional[float] = None
    fullyAmortizingMaxDealSize: Optional[float] = None  # only meaningful when structureAppetite includes "fully_amortizing"
    thirdPartyCharterAppetite: Optional[bool] = None
    maxCharterPct: Optional[float] = None
    charterOperatorFinancingAppetite: Optional[bool] = None
    geographyScope: Optional[str] = None
    geographyStates: Optional[List[str]] = None
    internationalAppetite: Optional[bool] = None
    internationalCountries: Optional[List[str]] = None
    billingContactName: Optional[str] = None
    billingEmail: Optional[str] = None
    billingAddressLine1: Optional[str] = None
    billingAddressLine2: Optional[str] = None
    billingCity: Optional[str] = None
    billingState: Optional[str] = None
    billingZip: Optional[str] = None
    notes: Optional[str] = None  # internal only -- never sent back to the applicant


@app.get("/admin/deals/{deal_id}")
def admin_get_deal(deal_id: str, user: dict = Depends(require_admin)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    result = dict(deal)
    result["analysis"] = _strip_internal_rating(result.get("analysis"))
    return result


@app.get("/admin/deals/{deal_id}/iois")
def admin_get_iois(deal_id: str, user: dict = Depends(require_admin)):
    """Admin-facing equivalent of GET /deals/{deal_id}/ioi (which is gated to
    the borrower's own auth) -- lets Control Tower show actual submitted IOI
    terms, not just the count."""
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    iois = load_iois(deal_id)
    return {"dealId": deal_id, "iois": iois, "count": len(iois)}


@app.get("/admin/deals/{deal_id}/distributions")
def admin_get_deal_distributions(deal_id: str, user: dict = Depends(require_admin)):
    """Who did this deal actually go to -- lets Control Tower show the real
    recipient list instead of forcing the admin to re-scan the full matched/
    excluded lender table to figure out who was actually distributed to."""
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    dist = get_deal_distributions(deal_id)
    lenders_by_id = {l["lenderId"]: l for l in list_lenders()}
    enriched = [
        {
            "lenderId": d["lenderId"],
            "distributedAt": d["distributedAt"],
            "institutionName": lenders_by_id.get(d["lenderId"], {}).get("institutionName", "(unknown lender)"),
        }
        for d in dist
    ]
    return {"dealId": deal_id, "distributions": enriched, "count": len(enriched)}


@app.post("/admin/deals/delete-test-batch")
def admin_delete_test_batch(user: dict = Depends(require_admin)):
    """Permanently deletes every deal whose borrowerName starts with
    "TEST — " (the convention used by seed-routing-test-batch and the
    routing-test fixtures). Irreversible -- admin-only, intended for
    clearing fixture data before a demo."""
    deleted = delete_deals_by_borrower_name_prefix("TEST — ")
    return {"deletedCount": len(deleted), "deletedDealIds": deleted}


@app.post("/admin/deals/seed-routing-test-batch")
def admin_seed_routing_test_batch(user: dict = Depends(require_admin)):
    """One-off: runs the 25 fixed scenarios in generate_test_deals.py through
    the exact same run_analysis/save_deal path real submissions use, so the
    routing engine can be exercised against realistic, fully-processed deal
    records rather than hand-built dicts. Safe to call more than once -- each
    call creates a fresh batch of 25 with new deal IDs; existing test deals
    aren't touched or deduplicated. Borrower names are prefixed "TEST —" and
    emails are @test.example, matching the convention already used for the
    test lender records, so these are easy to find and delete afterward via
    the normal admin/deals tooling.
    """
    from generate_test_deals import SCENARIOS
    created = []
    errors = []
    for scenario in SCENARIOS:
        data = dict(scenario)
        label = data.pop("_label", "")
        try:
            deal_id = generate_deal_id()
            data["applicationId"] = deal_id
            analysis = run_analysis(data)
            aircraft = data.get("aircraft", {})
            personal = data.get("personal", {})
            if aircraft.get("hangarIdent"):
                analysis.setdefault("aircraft", {})["hangarIdent"] = aircraft["hangarIdent"]
            deal = {
                "dealId": deal_id,
                "applicationId": deal_id,
                "status": "select_lender_pool",
                "stage": "select_lender_pool",
                "ioiCount": 0,
                "receivedDate": analysis["analysisDate"],
                "borrowerName": "TEST — " + analysis["borrowerName"],
                "borrowerEmail": personal.get("email", ""),
                "borrowerUserId": "routing-test-fixture",
                "aircraft": (str(aircraft.get("year", "")) + " " + str(aircraft.get("make", "")) + " " + str(aircraft.get("model", ""))).strip(),
                "aircraftSub": label,
                "loanAmount": analysis["transaction"]["loanAmount"],
                "ltv": analysis["transaction"]["ltv"],
                "gdscr": analysis.get("gdscr", {}).get("gdscr", 0),
                "nwCoverage": analysis["balanceSheet"]["netWorthCoverage"],
                "flagCount": len(analysis["flags"]),
                "criticalFlags": len([f for f in analysis["flags"] if f.get("severity") == "CRITICAL"]),
                "aircraftBase": aircraft.get("hangarIdent", ""),
                "dealType": data.get("borrowerType", "individual"),
                "analysis": analysis,
                "transactionType": data.get("transactionType", "purchase"),
                "borrowerType": data.get("borrowerType", "individual"),
                "aircraftOwnership": data.get("aircraftOwnership", "whole"),
                "profile": data.get("profile", {}),
                "loanPrefs": data.get("loanPrefs", {}),
                "pgType": data.get("pgType") or "",
                "guarantorType": data.get("guarantorType") or "",
                "principalPGAvailable": data.get("principalPGAvailable") or "",
            }
            save_deal(deal)
            created.append({"dealId": deal_id, "label": label})
        except Exception as e:
            errors.append({"label": label, "error": str(e)})
    return {"created": created, "createdCount": len(created), "errors": errors}


@app.get("/admin/deals/{deal_id}/matched-lenders")
def admin_get_matched_lenders(deal_id: str, user: dict = Depends(require_admin)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    analysis = deal.get("analysis") or {}
    aircraft = analysis.get("aircraft") or {}
    transaction = analysis.get("transaction") or {}
    pg_type = deal.get("pgType", "")
    all_lenders = list_lenders()
    # "Plumbing" built 2026-11-23, per Matt -- not a routing priority yet,
    # but the borrower's own stated intent (aircraftOwnership) now actually
    # reaches match_fractional() instead of being hardcoded False.
    is_fractional_share = deal.get("aircraftOwnership") == "fractional"
    existing_bank_relationships = (deal.get("profile") or {}).get("existingBankRelationships") or []
    result = match_lenders(
        aircraft, pg_type, all_lenders, is_fractional_share=is_fractional_share,
        loan_amount=transaction.get("loanAmount"), deal_ltv_fraction=transaction.get("ltv"),
        existing_bank_relationships=existing_bank_relationships,
    )
    lenders_by_id = {l.get("lenderId"): l for l in all_lenders}
    # Derived directly from the borrower's own stated closing/delivery date --
    # no separate "is this urgent" question needed. See is_deal_time_sensitive's
    # docstring; confirmed 30-day threshold with Matt 2026-11-23.
    deal_time_sensitive = is_deal_time_sensitive(
        aircraft.get("aircraftCondition"), aircraft.get("anticipatedClosingDate"), aircraft.get("anticipatedDeliveryDate"),
    )
    result["ranking"] = rank_and_cap(result["matchedLenders"], lenders_by_id, cap=8, deal_time_sensitive=deal_time_sensitive)
    result["dealTimeSensitive"] = deal_time_sensitive
    # Only worth computing when matches are thin -- a healthy match count
    # doesn't need a "how to get more lenders" suggestion.
    if len(result["matchedLenders"]) < 3:
        result["relaxations"] = suggest_relaxations(
            aircraft, pg_type, transaction.get("loanAmount"), transaction.get("ltv"),
            all_lenders, is_fractional_share=is_fractional_share,
            existing_bank_relationships=existing_bank_relationships,
        )
    else:
        result["relaxations"] = None
    result["dealId"] = deal_id
    result["pgType"] = pg_type
    return result


class DistributeRequest(BaseModel):
    lenderIds: List[str]


@app.post("/admin/deals/{deal_id}/distribute")
def admin_distribute_deal(deal_id: str, body: DistributeRequest, user: dict = Depends(require_admin)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    if not body.lenderIds:
        raise HTTPException(status_code=400, detail="lenderIds must be non-empty")
    record_distributions(deal_id, body.lenderIds)
    update_deal_status(deal_id, "package_distributed")
    return {"success": True, "dealId": deal_id, "distributedTo": body.lenderIds, "count": len(body.lenderIds)}


@app.get("/admin/lenders/{lender_id}/distributions")
def admin_get_lender_distributions(lender_id: str, since_days: int = 30, user: dict = Depends(require_admin)):
    lender = get_lender(lender_id)
    if lender is None:
        raise HTTPException(status_code=404, detail=f"Lender {lender_id} not found")
    stats = get_lender_distribution_stats(lender_id, institution_name=lender.get("institutionName", ""), since_days=since_days)
    stats["lenderId"] = lender_id
    return stats


@app.get("/admin/deals")
def admin_list_deals(user: dict = Depends(require_admin)):
    # Unlike GET /deals, never redacts identity -- there's no lender here to
    # protect it from. The no-synthetic-score house policy still applies
    # (_strip_internal_rating), since that's a platform-wide decision, not
    # something specific to the borrower/lender-facing redaction logic.
    try:
        deals = list_deals_admin()
        queue = []
        for d in deals:
            analysis = _strip_internal_rating(d.get("analysis"))
            queue.append({
                "id": d.get("dealId"),
                "borrowerName": d.get("borrowerName", ""),
                "stage": d.get("status", "under_review"),
                "receivedDate": d.get("receivedDate", ""),
                "aircraft": d.get("aircraft", ""),
                "aircraftSub": d.get("aircraftSub", ""),
                "loanAmount": d.get("loanAmount", 0),
                "ltv": d.get("ltv", 0),
                "gdscr": d.get("gdscr", 0),
                "nwCoverage": d.get("nwCoverage", 0),
                "flagCount": d.get("flagCount", 0),
                "criticalFlags": d.get("criticalFlags", 0),
                "ioiCount": d.get("ioiCount", 0),
                "createdAt": d.get("_createdAt"),
                "updatedAt": d.get("_updatedAt"),
                "analysis": analysis,
                # Control Tower's DealDetail renders straight from this list
                # response (no separate per-deal fetch) -- these were missing
                # entirely, so every tab reading d.profile/d.loanPrefs/etc.
                # (Contact Info, Profile, Collateral's borrower-structure
                # card) silently rendered against {} regardless of what was
                # actually submitted.
                "profile": d.get("profile", {}),
                "borrowerProfile": d.get("borrowerProfile", {}),
                "loanPrefs": d.get("loanPrefs", {}),
                "pgType": d.get("pgType", ""),
                "guarantorType": d.get("guarantorType", ""),
                "principalPGAvailable": d.get("principalPGAvailable", ""),
                "borrowerType": d.get("borrowerType", "individual"),
                "aircraftBase": d.get("aircraftBase", ""),
                "hasSpecSheet": bool(d.get("specSheet")),
            })
        return {"deals": queue, "count": len(queue)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/admin/lenders")
def admin_list_lenders(user: dict = Depends(require_admin)):
    return {"lenders": list_lenders()}


@app.get("/admin/lenders/{lender_id}")
def admin_get_lender(lender_id: str, user: dict = Depends(require_admin)):
    lender = get_lender(lender_id)
    if lender is None:
        raise HTTPException(status_code=404, detail=f"Lender {lender_id} not found")
    return lender


@app.patch("/admin/lenders/{lender_id}")
def admin_update_lender(lender_id: str, update: LenderUpdate, background_tasks: BackgroundTasks, user: dict = Depends(require_admin)):
    updates = update.dict(exclude_unset=True)
    if "status" in updates and updates["status"] not in ("pending", "approved", "declined", "inactive"):
        raise HTTPException(status_code=400, detail="Invalid status")
    existing = get_lender(lender_id)
    newly_approved = (
        existing is not None and existing.get("status") != "approved"
        and updates.get("status") == "approved"
    )
    if newly_approved and not existing.get("portalAccessToken"):
        updates["portalAccessToken"] = generate_lender_portal_token()
    lender = update_lender(lender_id, updates)
    if lender is None:
        raise HTTPException(status_code=404, detail=f"Lender {lender_id} not found")
    if newly_approved and lender.get("portalAccessToken"):
        contacts = lender.get("contacts") or []
        contact_email = contacts[0].get("email") if contacts else None
        if contact_email:
            link = f"https://lender.vaerofinance.com/?token={lender['portalAccessToken']}"
            background_tasks.add_task(_email_lender_portal_access, contact_email, lender.get("institutionName", ""), link)
    return lender


@app.delete("/admin/lenders/{lender_id}")
def admin_delete_lender(lender_id: str, user: dict = Depends(require_admin)):
    """Permanently removes a lender record -- unlike status changes
    (approve/decline/inactive), this cannot be undone."""
    deleted = delete_lender(lender_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Lender {lender_id} not found")
    return {"success": True, "lenderId": lender_id}


@app.post("/admin/lenders/seed-demo-lenders")
def admin_seed_demo_lenders(user: dict = Depends(require_admin)):
    """One-off: creates the 12 fabricated, pre-approved demo lenders in
    generate_demo_lenders.py for sales/investor demos. Each is written
    directly at status="approved" with a portal access token already set
    (no welcome email is sent). Safe to call more than once -- each call
    creates a fresh set of 12 with new lender IDs; existing lenders aren't
    touched or deduplicated."""
    from generate_demo_lenders import DEMO_LENDERS
    created = []
    for data in DEMO_LENDERS:
        lender_id = save_lender_preapproved(dict(data))
        created.append({"lenderId": lender_id, "institutionName": data["institutionName"]})
    return {"createdCount": len(created), "created": created}


@app.post("/admin/lenders/{lender_id}/resend-access")
def admin_resend_lender_access(lender_id: str, background_tasks: BackgroundTasks, user: dict = Depends(require_admin)):
    """Generates a portal access token if one doesn't exist, re-sends the
    welcome email, and returns the link directly -- so Matt can copy it in
    Control Tower for testing without needing to check email at all."""
    lender = get_lender(lender_id)
    if lender is None:
        raise HTTPException(status_code=404, detail=f"Lender {lender_id} not found")
    token = lender.get("portalAccessToken")
    if not token:
        token = generate_lender_portal_token()
        lender = update_lender(lender_id, {"portalAccessToken": token})
    link = f"https://lender.vaerofinance.com/?token={token}"
    contacts = lender.get("contacts") or []
    contact_email = contacts[0].get("email") if contacts else None
    if contact_email:
        background_tasks.add_task(_email_lender_portal_access, contact_email, lender.get("institutionName", ""), link)
    return {"success": True, "lenderId": lender_id, "accessLink": link, "emailedTo": contact_email}


# A deal's identity stays withheld from lenders until the borrower has
# actually chosen to engage one ("two-way match") — patch_status is the
# only thing that moves a deal into one of these two statuses.
IDENTITY_REVEALED_STATUSES = {"lender_selected", "closed"}

def _redact_analysis_identity(analysis):
    """Returns a copy of `analysis` with the real borrower/entity identity
    scrubbed out of every string field that contains it, for lender-facing
    responses on deals that haven't reached a two-way match yet."""
    if not analysis:
        return analysis
    real_name = (analysis.get("borrowerName") or "").strip()
    placeholder = "Borrower — Identity Withheld"
    if not real_name or real_name == "Borrower":
        redacted = dict(analysis)
        redacted["borrowerEmail"] = ""
        return redacted

    def scrub(value):
        if isinstance(value, str):
            return value.replace(real_name, placeholder) if real_name in value else value
        if isinstance(value, dict):
            return {k: scrub(v) for k, v in value.items()}
        if isinstance(value, list):
            return [scrub(v) for v in value]
        return value

    redacted = scrub(analysis)
    redacted["borrowerEmail"] = ""
    # incomeNormalization.entityName can hold a borrower-entered entity
    # name distinct from borrowerName (e.g. a separate holding entity) --
    # the generic substring scrub above only catches it when the two
    # strings happen to match, so force it explicitly rather than rely on
    # that coincidence. This is what reached the UW Workbook's Revenue &
    # EBITDA tab unredacted.
    if isinstance(redacted.get("incomeNormalization"), dict) and redacted["incomeNormalization"].get("entityName"):
        redacted["incomeNormalization"] = dict(redacted["incomeNormalization"])
        redacted["incomeNormalization"]["entityName"] = placeholder
    return redacted


def _strip_internal_rating(analysis):
    """Removes the internal composite rating/band/disposition from riskRating
    before returning analysis to lenders. Vaero's positioning is facts-only —
    lenders see the underlying metrics and flags, never a derived score.
    Applied unconditionally, unlike identity redaction — this isn't a
    pre-IOI/post-IOI distinction, it never goes to lenders."""
    if not analysis or "riskRating" not in analysis:
        return analysis
    stripped = dict(analysis)
    risk_rating = dict(stripped["riskRating"])
    risk_rating.pop("rating", None)
    risk_rating.pop("band", None)
    risk_rating.pop("disposition", None)
    stripped["riskRating"] = risk_rating
    return stripped


@app.get("/deals")
def get_deals(lender: dict = Depends(get_current_lender)):
    try:
        deals = list_deals()
        queue = []
        for d in deals:
            analysis = d.get("analysis")
            if d.get("status") not in IDENTITY_REVEALED_STATUSES:
                analysis = _redact_analysis_identity(analysis)
            analysis = _strip_internal_rating(analysis)
            existing_relationships = (d.get("profile") or {}).get("existingBankRelationships") or []
            queue.append({
                "id": d.get("dealId"),
                "anonId": _anon_id(d.get("dealId", "")),
                "stage": d.get("status", "under_review"),
                "receivedDate": d.get("receivedDate", ""),
                "aircraft": d.get("aircraft", ""),
                "aircraftSub": d.get("aircraftSub", ""),
                "loanAmount": d.get("loanAmount", 0),
                "ltv": d.get("ltv", 0),
                "gdscr": d.get("gdscr", 0),
                "nwCoverage": d.get("nwCoverage", 0),
                "flagCount": d.get("flagCount", 0),
                "criticalFlags": d.get("criticalFlags", 0),
                "ioiCount": d.get("ioiCount", 0),
                "analysis": analysis,
                # Never reveals WHICH institution the borrower named -- from
                # this lender's own perspective it's only ever "your
                # institution," so no identity leak either way.
                "existingClientRelationship": match_existing_client(lender.get("institutionName"), existing_relationships),
            })
        return {"deals": queue, "count": len(queue)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/deals/mine")
def get_my_deal(user: dict = Depends(get_current_user)):
    try:
        deals = list_deals_by_user(user["sub"])
        if not deals:
            raise HTTPException(status_code=404, detail="No application found for this account.")
        match = deals[0]  # most recent — list_deals_by_user is already ordered by created_at DESC
        analysis = match.get("analysis", {})
        return {
            "id": match["dealId"],
            "applicationId": match["dealId"],
            "name": match.get("borrowerName", ""),
            "email": match.get("borrowerEmail", ""),
            "loanAmount": match.get("loanAmount", 0),
            "purchasePrice": analysis.get("transaction", {}).get("purchasePrice", 0),
            "termMonths": analysis.get("transaction", {}).get("termMonths", 60),
            "illustrativeRate": analysis.get("transaction", {}).get("illustrativeRate", 6.50),
            "gdscr": analysis.get("gdscr", {}).get("gdscr", 0),
            "ioiCount": match.get("ioiCount", 0),
            "status": match.get("status", "under_review"),
            "submittedDate": match.get("receivedDate", ""),
            "aircraft": analysis.get("aircraft", {}),
            "documents": [],
            "contact": {
                "name": "Vaero Finance Team",
                "title": "Originations",
                "email": "originations@vaerofinance.com",
                "phone": "(612) 555-0100",
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/deals/{deal_id}")
def get_deal(deal_id: str, lender: dict = Depends(get_current_lender)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    result = dict(deal)
    result["anonId"] = _anon_id(deal_id)
    result["hasSpecSheet"] = bool(result.get("specSheet"))
    result.pop("borrowerEmail", None)
    result.pop("specSheet", None)
    if result.get("status") not in IDENTITY_REVEALED_STATUSES:
        result["analysis"] = _redact_analysis_identity(result.get("analysis"))
        # borrowerProfile.narrative is a free-text, AI-researched bio (built
        # from a borrower-supplied website/LinkedIn URL) -- the literal
        # name-substitution _redact_analysis_identity does for `analysis`
        # isn't reliable for prose that can identify the borrower without
        # ever repeating their name, so suppress it outright pre-IOI rather
        # than attempt a partial redaction.
        if isinstance(result.get("borrowerProfile"), dict):
            result["borrowerProfile"] = {k: v for k, v in result["borrowerProfile"].items() if k != "narrative"}
    result["analysis"] = _strip_internal_rating(result.get("analysis"))
    # The raw existingBankRelationships list names every institution the
    # borrower reported, not just this lender's -- never send that as-is.
    # Only the computed yes/no, scoped to THIS lender's own institution,
    # ever reaches a lender.
    existing_relationships = (result.get("profile") or {}).get("existingBankRelationships") or []
    if "profile" in result and isinstance(result["profile"], dict):
        result["profile"] = {k: v for k, v in result["profile"].items() if k != "existingBankRelationships"}
    result["existingClientRelationship"] = match_existing_client(lender.get("institutionName"), existing_relationships)
    return result


@app.get("/deals/{deal_id}/spec")
def get_deal_spec(deal_id: str, lender: dict = Depends(get_current_lender)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    spec = deal.get("specSheet")
    if not spec:
        raise HTTPException(status_code=404, detail="No spec sheet on file for this deal")
    return spec


@app.get("/admin/deals/{deal_id}/spec")
def admin_get_deal_spec(deal_id: str, user: dict = Depends(require_admin)):
    """Admin equivalent of GET /deals/{deal_id}/spec -- the lender-only route
    rejects an admin bearer token outright, so Control Tower's Collateral
    tab needs its own path to the same spec sheet."""
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    spec = deal.get("specSheet")
    if not spec:
        raise HTTPException(status_code=404, detail="No spec sheet on file for this deal")
    return spec


@app.patch("/deals/{deal_id}/status")
def patch_status(deal_id: str, update: StatusUpdate, user: dict = Depends(get_current_user)):
    valid = [
        "application_submitted", "under_review", "select_lender_pool",
        "package_distributed", "ioi_received", "lender_selected", "closed", "passed", "archived"
    ]
    if update.status not in valid:
        raise HTTPException(status_code=400, detail=f"Invalid status: {update.status}")
    deal = update_deal_status(deal_id, update.status)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    return {"success": True, "dealId": deal_id, "status": update.status}


@app.post("/deals/{deal_id}/distribute")
def distribute_deal(deal_id: str, payload: dict, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    try:
        deal["lenderSelections"] = payload.get("lenderSelections", [])
        deal["distributedAt"] = datetime.now(timezone.utc).isoformat()
        deal["status"] = "package_distributed"
        save_deal(deal)
        distributed_count = len([s for s in deal["lenderSelections"] if s.get("tag") != "exclude"])
        borrower_email = deal.get("borrowerEmail", "")
        if borrower_email:
            background_tasks.add_task(
                _email_deal_distributed,
                borrower_email,
                deal_id,
                deal.get("aircraft", "your aircraft"),
                distributed_count,
            )
        return {"success": True, "dealId": deal_id, "status": "package_distributed",
                "distributedCount": distributed_count}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/deals/{deal_id}")
def archive_deal(deal_id: str, user: dict = Depends(get_current_user)):
    """Archive a deal — removes from active queue, preserves record."""
    deal = update_deal_status(deal_id, "archived")
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    return {"success": True, "deal_id": deal_id, "stage": "archived"}


@app.post("/deals/{deal_id}/ioi")
def submit_ioi(deal_id: str, ioi: IOISubmission, background_tasks: BackgroundTasks, lender: dict = Depends(get_current_lender)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    try:
        ioi_data = ioi.dict()
        # institution/lenderId come from the authenticated lender record, not
        # whatever the client typed -- fixes the fragile name-matching this
        # used to rely on entirely, at the source.
        ioi_data["institution"] = lender.get("institutionName", "")
        ioi_data["lenderId"] = lender.get("lenderId", "")
        ioi_id = save_ioi(deal_id, ioi_data)
        borrower_email = deal.get("borrowerEmail", "")
        if borrower_email:
            background_tasks.add_task(
                _email_ioi_received,
                borrower_email,
                deal_id,
                deal.get("aircraft", "your aircraft"),
                ioi_data.get("institution", "A lender"),
            )
        return {"success": True, "ioiId": ioi_id, "dealId": deal_id, "refNum": f"IOI-{ioi_id}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/deals/{deal_id}/ioi/mine")
def get_my_ioi(deal_id: str, lender: dict = Depends(get_current_lender)):
    """Lets a lender review the IOI they themselves submitted on this deal --
    deliberately scoped to only their own lenderId, never the full list
    (a lender should never see another institution's terms)."""
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    lender_id = lender.get("lenderId", "")
    mine = [i for i in load_iois(deal_id) if i.get("lenderId") == lender_id]
    return {"dealId": deal_id, "ioi": mine[-1] if mine else None}


@app.get("/lender/me")
def get_lender_me(lender: dict = Depends(get_current_lender)):
    """Lets the portal know who's logged in -- institution name, contact
    info, appetite -- without needing a password-based session anywhere."""
    safe = dict(lender)
    safe.pop("portalAccessToken", None)
    return safe


@app.post("/deals/{deal_id}/decline")
def decline_deal(deal_id: str, lender: dict = Depends(get_current_lender)):
    """Real per-lender decline -- deliberately does NOT touch the deal's own
    status field (that's what the older 'Pass on Deal' -> PATCH /status
    action did, which meant one lender passing marked the whole deal passed
    for every lender on a multi-lender distribution). Idempotent."""
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    record_lender_decline(deal_id, lender.get("lenderId", ""))
    return {"success": True, "dealId": deal_id}


@app.get("/deals/{deal_id}/ioi")
def get_iois(deal_id: str, user: dict = Depends(get_current_user)):
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    iois = load_iois(deal_id)
    return {"dealId": deal_id, "iois": iois, "count": len(iois)}


@app.post("/deals/{deal_id}/ioi/feedback")
def submit_ioi_feedback(deal_id: str, feedback: IOIFeedback, user: dict = Depends(get_current_user)):
    result = save_ioi_feedback(deal_id, feedback.institution, feedback.reasons)
    if not result:
        raise HTTPException(status_code=404, detail="IOI not found for this institution")
    return {"success": True, "dealId": deal_id}


@app.post("/deals/{deal_id}/ioi/reconsider")
def reconsider_ioi(deal_id: str, body: IOIReconsider, user: dict = Depends(get_current_user)):
    result = clear_ioi_decline(deal_id, body.institution)
    return {"success": result, "dealId": deal_id, "institution": body.institution}


@app.get("/iois/declined")
def get_declined_iois(institution: str, user: dict = Depends(get_current_user)):
    items = load_declined_iois(institution)
    return {"institution": institution, "declined": items, "count": len(items)}


@app.post("/admin/generate-bio/{deal_id}")
@limiter.limit("20/hour")
async def admin_generate_bio(request: Request, deal_id: str, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    """Re-trigger borrower bio research for an existing deal. Useful for debugging and demo deals."""
    deal = load_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail=f"Deal {deal_id} not found")
    analysis = deal.get("analysis", {})
    borrower_name = analysis.get("borrowerName", "Unknown")
    borrower_type = deal.get("borrowerType", "individual")
    profile_data = deal.get("profile", {})
    background_tasks.add_task(generate_bio, deal_id, borrower_name, borrower_type, profile_data, analysis)
    return {"status": "queued", "dealId": deal_id, "borrowerName": borrower_name}


def _anon_id(deal_id: str) -> str:
    parts = deal_id.split("-")
    if len(parts) >= 3:
        return f"DEAL-{parts[-1][:4]}"
    return f"DEAL-{deal_id[-4:]}"


# ── Document Extraction ───────────────────────────────────────────────────────

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"

class ExtractionRequest(BaseModel):
    documents: list
    borrowerType: Optional[str] = "individual"

# System prompt for extraction — instructs Claude to act as a financial analyst
EXTRACTION_SYSTEM = """You are a senior aviation finance credit analyst extracting structured data from borrower financial documents. 
Extract numbers exactly as they appear. Follow these rules precisely:
- Use the LOWER of two tax years as qualifying income (conservative year governs)
- Exclude LP passive K-1 income (Limited Partner with no management role)
- Do NOT add back depreciation, Section 179, or any non-cash deductions
- Real estate K-1s: use net income after depreciation, not gross
- Margin loans and pledged amounts reduce net liquid assets
- Irrevocable trust assets are excluded unless borrower has direct access
- Return ONLY valid JSON, no markdown, no explanation"""

# Single unified extraction prompt — send ALL documents at once for best results
CORPORATE_PROMPT = """Analyze all uploaded corporate financial documents and extract the following data.
Return ONLY a JSON object with exactly this structure:

{
  "entityName": "",
  "entityType": "",
  "fiscalYears": [2023, 2024],
  "governingYear": 2023,
  "financialStatementQuality": "audited",
  "revenue": {
    "year1": 0,
    "year2": 0,
    "qualifying": 0
  },
  "ebitda": {
    "year1": 0,
    "year2": 0,
    "qualifying": 0,
    "margin": 0.0,
    "aircraftDAIncluded": false,
    "aircraftDAAmount": 0
  },
  "netIncome": {
    "year1": 0,
    "year2": 0
  },
  "debtStack": {
    "totalDebt": 0,
    "seniorDebt": 0,
    "existingAnnualDS": 0,
    "debtToEbitda": 0.0
  },
  "balanceSheet": {
    "totalAssets": 0,
    "totalCurrentAssets": 0,
    "totalLiabilities": 0,
    "totalCurrentLiabilities": 0,
    "entityNetWorth": 0,
    "currentRatio": 0.0,
    "leverageRatio": 0.0
  },
  "guarantors": [
    {
      "name": "",
      "ownershipPct": 0.0,
      "netWorth": 0,
      "liquidAssets": 0,
      "guaranteeType": "Full"
    }
  ],
  "revenueConcentrationFlag": false,
  "charterRevenueExcluded": false,
  "charterRevenueAmount": 0,
  "registration": "",
  "dataConfidence": "high"
}

Rules:
- PRIORITY: Read entity-level financial statements (income statement, balance sheet). Ignore personal financial statements of guarantors for entity fields.
- Use the LOWER of two fiscal years as qualifying EBITDA (conservative year governs)
- EBITDA = net income + interest expense + depreciation + amortization. For S-Corps, there is no income tax line — do not add back taxes.
- One-time/non-recurring charges should be excluded from EBITDA (use normalized/adjusted EBITDA if shown)
- Do NOT add back aircraft D&A — it is a real operating cost
- revenue: read Total Net Revenue or Total Revenue from the income statement — not personal income
- ebitda.year1/year2: read from EBITDA reconciliation table if present, otherwise compute from financials
- balanceSheet: read from the entity balance sheet — Total Assets will be tens or hundreds of millions for a corporate borrower, not thousands
- totalCurrentAssets: read the Current Assets subtotal from the balance sheet
- totalCurrentLiabilities: read the Current Liabilities subtotal
- entityNetWorth: read Total Shareholders Equity or Total Equity from the balance sheet
- debtStack.totalDebt: sum of all interest-bearing debt (revolving credit, term loans, notes payable) — NOT accounts payable
- debtStack.existingAnnualDS: annual principal + interest payments on existing debt only (exclude proposed aircraft loan)
- guarantors: read from personal financial statements or guarantor schedules if present
- financialStatementQuality: "audited" | "reviewed" | "compiled" | "management" based on CPA opinion or lack thereof
- currentRatio = totalCurrentAssets / totalCurrentLiabilities
- leverageRatio = totalLiabilities / totalAssets
- debtToEbitda = totalDebt / qualifying EBITDA
- Use 0 for any field not found in the documents"""

UNIFIED_PROMPT = """Analyze all uploaded financial documents and extract the following data.
Return ONLY a JSON object with exactly this structure:

{
  "borrowerName": "",
  "taxYears": [2023, 2024],
  "governingYear": 2023,
  "qualifyingIncome": 0,
  "agi": 0,
  "federalTaxesPaid": 0,
  "k1Detail": [
    {
      "entityName": "",
      "entityType": "LLC",
      "ownershipPct": 0,
      "participationType": "Member-Manager",
      "year1Box1": 0,
      "year2Box1": 0,
      "year1Distributions": 0,
      "year2Distributions": 0,
      "qualifyingIncome": 0,
      "excluded": false,
      "exclusionReason": ""
    }
  ],
  "wagesYear1": 0,
  "wagesYear2": 0,
  "interestIncome": 0,
  "dividendIncome": 0,
  "otherIncome": 0,
  "totalLiquidAssets": 0,
  "cashAndChecking": 0,
  "brokerageAccounts": 0,
  "retirementAccounts": 0,
  "liquidDetail": [
    {
      "institution": "",
      "accountType": "",
      "balance": 0,
      "pledged": false,
      "marginLoanBalance": 0,
      "note": ""
    }
  ],
  "marginLoans": 0,
  "pledgedAmounts": 0,
  "locBalance": 0,
  "netLiquidAssets": 0,
  "totalAssets": 0,
  "totalLiabilities": 0,
  "mortgageBalances": 0,
  "otherLiabilities": 0,
  "netWorth": 0,
  "debtDetail": [
    {
      "creditor": "",
      "accountType": "",
      "balance": 0,
      "monthlyPayment": 0,
      "annualPayment": 0,
      "note": ""
    }
  ],
  "trustStructures": [
    {
      "trustName": "",
      "trustType": "revocable",
      "liquidAssets": 0,
      "borrowerHasAccess": false,
      "note": ""
    }
  ],
  "existingAnnualDebtService": 0,
  "monthlyLivingExpenses": 0,
  "registration": "",
  "dataConfidence": "high"
}

Rules:
- governingYear = the LOWER-income of the two tax years provided (the same conservative year used for qualifyingIncome below) -- agi and federalTaxesPaid must both come from this same year's return, never a different year
- qualifyingIncome = sum of all qualifying K-1 Box 1 income from the LOWER year + wages lower year + interest + dividends
- agi = Adjusted Gross Income from Form 1040 Line 11 for the governing year
- federalTaxesPaid = total federal income taxes paid in cash for the governing year (estimated payments + withholding minus any refund received)
- k1Detail.entityType = legal entity type: "LLC", "S-Corp", "Partnership", "C-Corp", or other as stated
- k1Detail.ownershipPct = borrower's ownership percentage in the entity (0-100)
- k1Detail.year1Distributions / year2Distributions = actual cash distributions received from K-1 Schedule M-2 or Box 19/16D
- liquidDetail = one entry per account from personal financial statement or brokerage statements; marginLoanBalance is the outstanding loan against that account
- debtDetail = one entry per creditor/loan found anywhere in the documents (mortgages, auto, student, personal loans, LOCs, margin loans)
- trustStructures = any trust entity mentioned; borrowerHasAccess=true if borrower is trustee or has discretionary withdrawal rights
- Exclude LP passive K-1s (set excluded: true, qualifyingIncome: 0)
- Do NOT add back depreciation or Section 179
- netLiquidAssets = totalLiquidAssets - marginLoans - pledgedAmounts - locBalance
- existingAnnualDebtService = sum of all recurring debt payments visible in statements (mortgages, loans, LOCs) annualized
- netWorth = totalAssets - totalLiabilities
- Use 0 for any numeric field not found in the documents; use [] for arrays with no data found"""



# ── Section 11 JSON Integration ───────────────────────────────────────────────

def _extract_section11_json(raw_text: str) -> Optional[dict]:
    """
    Extract and parse the Section 11 JSON block from spreading prompt output.
    The block is the last ```json ... ``` fenced code block in the response.
    """
    import json as _json, re as _re

    # Find all ```json blocks and take the last one
    pattern = r"```json\s*([\s\S]*?)```"
    matches = _re.findall(pattern, raw_text)
    if not matches:
        # Try without json tag
        pattern2 = r"```\s*(\{[\s\S]*?\})\s*```"
        matches = _re.findall(pattern2, raw_text)
    if not matches:
        return None

    json_str = matches[-1].strip()
    try:
        return _json.loads(json_str)
    except _json.JSONDecodeError as e:
        print(f"[Section11] JSON parse error: {e}")
        # Try cleaning common issues
        json_str = _re.sub(r",\s*}", "}", json_str)
        json_str = _re.sub(r",\s*]", "]", json_str)
        try:
            return _json.loads(json_str)
        except:
            return None


def _map_section11_to_analysis(s11: dict) -> dict:
    """
    Map Section 11 JSON (v1.8 schema) to the analysis format
    expected by the lender portal and workbook generator.
    Handles both individual and corporate deal types.
    """
    deal_type = s11.get("meta", {}).get("deal_type", "individual")
    dp = s11.get("dealParameters", {})
    col = s11.get("collateral", {})
    flags = s11.get("flags", [])
    lr = s11.get("lenderRouting", [])
    rs = s11.get("repayment_sources", {})
    ind = s11.get("individual") or {}
    corp = s11.get("corporate") or {}

    # Build analysis dict in engine-compatible format
    analysis = {
        "analysisDate": s11.get("meta", {}).get("analysis_date", ""),
        "applicationId": s11.get("meta", {}).get("deal_id", ""),
        "borrowerName": dp.get("borrower_name", s11.get("meta", {}).get("borrower_last_name", "")),
        "dealType": deal_type,

        "aircraft": {
            "description": f"{dp.get('aircraft_year','')} {dp.get('aircraft_make','')} {dp.get('aircraft_model','')}".strip(),
            "serialNumber": dp.get("aircraft_sn", col.get("sn", "")),
            "registration": dp.get("aircraft_registration", col.get("registration", "")),
            "aftt": col.get("aftt", 0),
            "engineProgram": col.get("engine_program", ""),
            "year": dp.get("aircraft_year", col.get("year", 0)),
            "make": dp.get("aircraft_make", col.get("make", "")),
            "model": dp.get("aircraft_model", col.get("model", "")),
            "hangarIdent": dp.get("aircraft_hangar_ident", ""),
        },

        "collateral": {
            "year": col.get("year", dp.get("aircraft_year", 0)),
            "make": col.get("make", dp.get("aircraft_make", "")),
            "model": col.get("model", dp.get("aircraft_model", "")),
            "sn": col.get("sn", dp.get("aircraft_sn", "")),
            "registration": col.get("registration", dp.get("aircraft_registration", "")),
            "aftt": col.get("aftt", 0),
            "engine_program": col.get("engine_program", ""),
            "fmv_curve": col.get("fmv_curve", col.get("fmv_used", 0)),
            "fmv_purchase_price": col.get("fmv_purchase_price", dp.get("purchase_price", 0)),
            "fmv_used": col.get("fmv_used", col.get("fmv_curve", 0)),
            "estimatedFMV": col.get("fmv_curve", col.get("fmv_used", 0)),
            "ltv_on_curve_fmv": round(col.get("ltv_on_curve_fmv", 0) * 100, 1) if col.get("ltv_on_curve_fmv", 0) < 1 else col.get("ltv_on_curve_fmv", 0),
            "ltv_on_purchase_price": round(dp.get("ltv", 0) * 100, 1) if dp.get("ltv", 0) < 1 else dp.get("ltv", 0),
            "curveName": col.get("curve_name", "Vaero Curve"),
        },

        "transaction": {
            "purchasePrice": dp.get("purchase_price", 0),
            "loanAmount": dp.get("loan_amount", 0),
            "ltv": dp.get("ltv", 0),
            "ltvVsFMV": col.get("ltv_on_curve_fmv", 0),
            "fmv": col.get("fmv_curve", col.get("fmv_used", 0)),
            "illustrativeRate": dp.get("rate", 0),
            "rateNote": f"SOFR OIS + spread. 30/360 basis. Not a lender commitment.",
            "termMonths": dp.get("term_months", 120),
            "monthlyPayment": dp.get("monthly_payment", 0),
            "annualAircraftDS": dp.get("annual_debt_service_aircraft", (dp.get("monthly_payment", 0) * 12)),
            "existingAnnualDS": (
                ind.get("existingAnnualDebtService", 0) or
                corp.get("debtStack", {}).get("existingAnnualDS", 0)
            ),
            "totalProFormaDS": (
                dp.get("annual_debt_service_aircraft", dp.get("monthly_payment", 0) * 12) +
                (ind.get("existingAnnualDebtService", 0) or
                 corp.get("debtStack", {}).get("existingAnnualDS", 0))
            ),
        },

        "flags": [
            {
                "severity": f.get("severity", ""),
                "title": f.get("title", ""),
                "detail": f.get("risk", ""),
                "mitigant": f.get("mitigant", ""),
                "action": f.get("net_assessment", ""),
            }
            for f in flags
        ],

        "lenderRouting": lr,
        "repaymentSources": {
            "primary": rs.get("primary", ""),
            "primaryBasis": rs.get("primary_justification", ""),
            "secondary": rs.get("secondary", ""),
            "secondaryAssessment": rs.get("secondary_assessment", ""),
            "dualSourceConfidence": rs.get("dual_source_confidence", ""),
        },
        "executiveSummary": s11.get("executive_summary", ""),
        "dataNeeded": s11.get("data_needed", []),
        "section11Raw": s11,  # Preserve full schema for future use
    }

    # Individual branch
    if deal_type == "individual" and ind:
        liq = ind.get("liquidity", {})
        ratios = ind.get("ratios", {})
        analysis["incomeNormalization"] = {
            "qualifyingIncome": ind.get("qualifyingIncome", 0),
            "qualifyingYear": ind.get("governingYear"),
            "taxYears": ind.get("taxYears", []),
            "afterTaxQualifyingIncome": ind.get("qualifyingIncome", 0) * 0.64,
            "k1Detail": [
                {
                    "entityName": k.get("entity", ""),
                    "participationType": k.get("participation", ""),
                    "year1Box1": k.get("year_1_box1", 0),
                    "year2Box1": k.get("year_2_box1", 0),
                    "qualifyingIncome": k.get("normalized", 0),
                    "excluded": k.get("excluded", False),
                    "exclusionReason": k.get("treatment", ""),
                }
                for k in ind.get("k1Detail", [])
            ],
            "year1Total": ind.get("qualifyingIncome", 0),
            "year2Total": ind.get("qualifyingIncome", 0),
        }
        analysis["gdscr"] = {
            "gdscr": ratios.get("gdscr_pro_forma", 0),
            "assessment": _gdscr_label(ratios.get("gdscr_pro_forma", 0)),
            "afterTaxIncome": ind.get("qualifyingIncome", 0) * 0.64,
            "totalAnnualDS": analysis["transaction"]["totalProFormaDS"],
        }
        analysis["balanceSheet"] = {
            "tier1NetLiquid": ind.get("netLiquidAssets", liq.get("eligible", 0)),
            "tier1GrossLiquid": ind.get("totalLiquidAssets", liq.get("gross", 0)),
            "marginLoanAdjustment": ind.get("marginLoans", 0),
            "grossTotalAssets": ind.get("totalAssets", 0),
            "totalLiabilities": ind.get("totalLiabilities", 0),
            "statedNetWorth": ind.get("netWorth", 0),
            "liquidityRatio": ratios.get("liquidity_ratio", 0),
            "liquidityAssessment": _liquidity_label(ratios.get("liquidity_ratio", 0)),
            "netWorthCoverage": ratios.get("net_worth_ratio", 0),
            "leverageRatio": ratios.get("leverage_ratio", 0),
            "tier1Assets": [
                {
                    "description": a.get("account_type", ""),
                    "value": a.get("gross_value", 0),
                    "encumbrance": a.get("margin_balance", 0) + a.get("pledged_amount", 0),
                    "net": a.get("net_eligible", 0),
                }
                for a in liq.get("accounts", [])
            ],
            "entityGuaranteeLiquidity": {"adjustmentApplied": False},
        }
        analysis["guarantors"] = [
            {
                "name": g.get("party", ""),
                "type": g.get("role", ""),
                "netWorth": 0,
                "liquidAssets": 0,
                "guaranteeType": g.get("status", ""),
            }
            for g in ind.get("guarantor_package", [])
        ]

    # Corporate branch
    elif deal_type in ("corporate", "company") and corp:
        ebitda = corp.get("ebitda", {})
        ratios = corp.get("ratios", {})
        bs = corp.get("balanceSheet", {})
        debt = corp.get("debtStack", {})
        analysis["incomeNormalization"] = {
            "qualifyingIncome": ebitda.get("qualifying", 0),
            "qualifyingYear": corp.get("governingYear"),
            "taxYears": corp.get("fiscalYears", []),
            "year1Total": ebitda.get("year1", 0),
            "year2Total": ebitda.get("year2", 0),
            "k1Detail": [],
            "note": f"Corporate deal — EBITDA basis. Entity: {corp.get('entityName','')}",
        }
        analysis["gdscr"] = {
            "gdscr": ratios.get("dscr_pro_forma", 0),
            "assessment": _gdscr_label(ratios.get("dscr_pro_forma", 0)),
            "afterTaxIncome": ebitda.get("qualifying", 0),
            "totalAnnualDS": analysis["transaction"]["totalProFormaDS"],
        }
        analysis["balanceSheet"] = {
            "tier1NetLiquid": bs.get("totalCurrentAssets", 0),
            "tier1GrossLiquid": bs.get("totalCurrentAssets", 0),
            "grossTotalAssets": bs.get("totalAssets", 0),
            "totalLiabilities": bs.get("totalLiabilities", 0),
            "statedNetWorth": bs.get("entityNetWorth", 0),
            "liquidityRatio": bs.get("currentRatio", 0),
            "liquidityAssessment": _liquidity_label(bs.get("currentRatio", 0)),
            "netWorthCoverage": bs.get("entityNetWorth", 0) / analysis["transaction"]["loanAmount"]
                                if analysis["transaction"]["loanAmount"] else 0,
            "leverageRatio": bs.get("leverageRatio", 0),
            "tier1Assets": [],
            "entityGuaranteeLiquidity": {"adjustmentApplied": False},
        }
        analysis["guarantors"] = [
            {
                "name": g.get("name", ""),
                "type": g.get("type", ""),
                "netWorth": g.get("netWorth", 0),
                "liquidAssets": g.get("liquidAssets", 0),
                "guaranteeType": g.get("guaranteeType", "Full"),
            }
            for g in corp.get("guarantors", [])
        ]

    return analysis


def _gdscr_label(g: float) -> str:
    if g >= 2.0: return "Strong"
    if g >= 1.5: return "Adequate"
    if g >= 1.25: return "Marginal"
    return "Below threshold"


def _liquidity_label(r: float) -> str:
    if r >= 2.0: return "Strong"
    if r >= 1.0: return "Adequate"
    if r >= 0.5: return "Marginal"
    return "Critical"


@app.post("/ingest-section11")
async def ingest_section11(req: Section11Request, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    """
    Receive raw spreading prompt output, extract Section 11 JSON,
    map to analysis format, and store/update the deal.
    """
    try:
        # Extract JSON block from spreading prompt response
        s11 = _extract_section11_json(req.raw_response)
        if not s11:
            raise HTTPException(status_code=422, detail="No valid JSON block found in response")

        print(f"[/ingest-section11] deal_type={s11.get('meta',{}).get('deal_type')} "
              f"borrower={s11.get('meta',{}).get('borrower_last_name')}")

        # Map to engine-compatible analysis format
        analysis = _map_section11_to_analysis(s11)

        # If deal_id provided, update existing deal; otherwise create new
        deal_id = req.deal_id or s11.get("meta", {}).get("deal_id") or generate_deal_id()
        analysis["applicationId"] = deal_id

        dp = s11.get("dealParameters", {})
        col = s11.get("collateral", {})
        flags = analysis.get("flags", [])

        deal = {
            "dealId": deal_id,
            "applicationId": deal_id,
            "status": "select_lender_pool",
            "stage": "select_lender_pool",
            "ioiCount": 0,
            "receivedDate": s11.get("meta", {}).get("analysis_date", ""),
            "borrowerName": analysis.get("borrowerName", req.borrower_name or ""),
            "borrowerEmail": "",
            "aircraft": f"{dp.get('aircraft_year','')} {dp.get('aircraft_make','')} {dp.get('aircraft_model','')}".strip(),
            "aircraftSub": (
                col.get("engine_program", "") + " · " +
                (col.get("registration", "") or "N-reg") + " · " +
                f"{col.get('aftt', 0):,} AFTT"
            ),
            "loanAmount": dp.get("loan_amount", 0),
            "ltv": dp.get("ltv", 0),
            "gdscr": analysis.get("gdscr", {}).get("gdscr", 0),
            "nwCoverage": analysis.get("balanceSheet", {}).get("netWorthCoverage", 0),
            "flagCount": len(flags),
            "criticalFlags": len([f for f in flags if f.get("severity") == "CRITICAL"]),
            "analysis": analysis,
            "transactionType": "purchase",
        }

        save_deal(deal)
        print(f"[/ingest-section11] Saved deal {deal_id}")

        background_tasks.add_task(
            generate_bio,
            deal_id,
            analysis.get("borrowerName", req.borrower_name or ""),
            s11.get("meta", {}).get("deal_type", "individual"),
            {},
            analysis,
        )

        return {
            "success": True,
            "dealId": deal_id,
            "gdscr": analysis.get("gdscr", {}).get("gdscr", 0),
            "borrowerName": analysis.get("borrowerName", ""),
            "aircraft": deal["aircraft"],
        }

    except HTTPException:
        raise
    except Exception as e:
        err = traceback.format_exc()
        print(f"[/ingest-section11] ERROR:\n{err}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/extract")
@limiter.limit("30/hour")
async def extract_documents(request: Request, req: ExtractionRequest):
    if not ANTHROPIC_API_KEY:
        raise HTTPException(status_code=500, detail="ANTHROPIC_API_KEY not configured")

    try:
        import json as _json

        docs = req.documents
        if not docs:
            return {"success": True, "summary": _empty_summary(), "raw": {}}

        print(f"[/extract] Processing {len(docs)} documents")

        # Build content blocks — send ALL documents to Claude in one call
        # This gives Claude full context to cross-reference and apply methodology
        content_blocks = []

        for doc in docs:
            base64_data = doc.get("base64", "")
            media_type = doc.get("mediaType", "application/pdf")
            filename = doc.get("filename", "")
            doc_type = doc.get("type", "other")

            if not base64_data:
                continue

            print(f"[/extract] Adding {filename} ({doc_type})")

            fname_lower = filename.lower()
            if "pdf" in media_type.lower() or fname_lower.endswith(".pdf"):
                content_blocks.append({
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": base64_data
                    }
                })
            elif fname_lower.endswith(".docx") or "wordprocessingml" in media_type.lower() or "msword" in media_type.lower():
                # Extract text from docx and send as plain text
                try:
                    import base64 as _b64, io
                    from docx import Document as _DocxDoc
                    raw_bytes = _b64.b64decode(base64_data)
                    doc_obj = _DocxDoc(io.BytesIO(raw_bytes))
                    docx_text = "\n".join(p.text for p in doc_obj.paragraphs if p.text.strip())
                    # Also extract tables
                    for table in doc_obj.tables:
                        for row in table.rows:
                            row_text = "  |  ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                            if row_text:
                                docx_text += "\n" + row_text
                    print(f"[/extract] Extracted {len(docx_text)} chars from {filename}")
                    content_blocks.append({
                        "type": "text",
                        "text": f"=== DOCUMENT: {filename} ({doc_type}) ===\n{docx_text}\n=== END {filename} ==="
                    })
                except Exception as docx_err:
                    print(f"[/extract] DOCX extraction failed for {filename}: {docx_err}")
                    content_blocks.append({
                        "type": "text",
                        "text": f"[Could not extract text from {filename} — {docx_err}]"
                    })
            else:
                # Unknown file type — add filename note
                content_blocks.append({
                    "type": "text",
                    "text": f"[File uploaded: {filename} — type: {doc_type}. Format not supported for extraction.]"
                })

        # Add the extraction prompt
        is_corporate = req.borrowerType in ("private_company", "corporate", "company")
        selected_prompt = CORPORATE_PROMPT if is_corporate else UNIFIED_PROMPT
        print(f"[/extract] Using {'CORPORATE' if is_corporate else 'INDIVIDUAL'} extraction prompt")
        content_blocks.append({
            "type": "text",
            "text": selected_prompt
        })

        payload = {
            "model": "claude-sonnet-4-6",
            "max_tokens": 4000,
            "system": EXTRACTION_SYSTEM,
            "messages": [{
                "role": "user",
                "content": content_blocks
            }]
        }

        print(f"[/extract] Calling Claude API with {len(content_blocks)-1} document(s)")

        async with httpx.AsyncClient() as client:
            response = await client.post(
                ANTHROPIC_URL,
                headers={
                    "x-api-key": ANTHROPIC_API_KEY,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json"
                },
                json=payload,
                timeout=120.0
            )

        if response.status_code != 200:
            print(f"[/extract] Claude API error {response.status_code}: {response.text[:300]}")
            return {"success": False, "summary": _empty_summary(), "error": f"Claude API error {response.status_code}"}

        raw_response = response.json()
        text = ""
        for block in raw_response.get("content", []):
            if block.get("type") == "text":
                text += block.get("text", "")

        # Clean JSON
        text = text.strip()
        if text.startswith("```"):
            import re
            text = re.sub(r"```[a-z]*", "", text).replace("```", "").strip()

        print(f"[/extract] Raw response: {text[:500]}")

        extracted = _json.loads(text)
        print(f"[/extract] Extraction successful — qualifyingIncome={extracted.get('qualifyingIncome')}, netWorth={extracted.get('netWorth')}")

        summary = _build_summary(extracted)
        print(f"[/extract] Summary: {summary}")

        return {
            "success": True,
            "raw": extracted,
            "summary": summary
        }

    except Exception as e:
        err = traceback.format_exc()
        print(f"[/extract] ERROR:\n{err}")
        return {"success": False, "summary": _empty_summary(), "error": str(e)}



def _empty_summary() -> dict:
    return {
        "recurringCash": "0",
        "totalAssets": "0",
        "liquidAssets": "0",
        "existingDebt": "0",
        "contingentLiabilities": "0",
        "netWorth": "0",
        "documentSourced": False
    }


def _build_summary(extracted: dict) -> dict:
    """
    Map extracted fields to engine-ready financial summary format.
    Handles both individual (HNWI) and corporate extraction results.
    """
    # Detect which schema was returned
    is_corporate = "ebitda" in extracted or "entityName" in extracted

    if is_corporate:
        ebitda = extracted.get("ebitda", {}) or {}
        bs = extracted.get("balanceSheet", {}) or {}
        debt = extracted.get("debtStack", {}) or {}
        qualifying = ebitda.get("qualifying", 0) or 0
        total_assets = bs.get("totalAssets", 0) or 0
        total_liabilities = bs.get("totalLiabilities", 0) or 0
        net_worth = bs.get("entityNetWorth", 0) or (total_assets - total_liabilities)
        existing_ds = debt.get("existingAnnualDS", 0) or 0
        # For corporate, use current assets as proxy for liquid assets
        liquid_assets = bs.get("totalCurrentAssets", 0) or 0
        contingent = 0

        return {
            "recurringCash": str(int(qualifying)),
            "totalAssets": str(int(total_assets)),
            "liquidAssets": str(int(liquid_assets)),
            "existingDebt": str(int(existing_ds)),
            "contingentLiabilities": str(int(contingent)),
            "netWorth": str(int(net_worth)),
            "governingYear": extracted.get("governingYear"),
            "taxYears": extracted.get("fiscalYears", []),
            "k1Detail": [],
            "registration": extracted.get("registration", ""),
            "documentSourced": True,
            "dataConfidence": extracted.get("dataConfidence", "high"),
            # Corporate-specific fields passed through for engine
            "ebitda": ebitda,
            "revenue": extracted.get("revenue", {}),
            "debtStack": debt,
            "corporateBalanceSheet": bs,
            "guarantors": extracted.get("guarantors", []),
            "entityName": extracted.get("entityName", ""),
            "entityType": extracted.get("entityType", ""),
            "financialStatementQuality": extracted.get("financialStatementQuality", ""),
            "isCorporate": True,
        }
    else:
        # Individual / HNWI path
        qualifying = extracted.get("qualifyingIncome", 0) or 0
        net_liquid = extracted.get("netLiquidAssets", 0) or 0
        total_assets = extracted.get("totalAssets", 0) or 0
        total_liabilities = extracted.get("totalLiabilities", 0) or 0
        net_worth = extracted.get("netWorth", 0) or (total_assets - total_liabilities)
        existing_ds = extracted.get("existingAnnualDebtService", 0) or 0
        contingent = (extracted.get("marginLoans", 0) or 0) + (extracted.get("locBalance", 0) or 0)

        if not net_liquid:
            gross_liquid = extracted.get("totalLiquidAssets", 0) or 0
            margin = extracted.get("marginLoans", 0) or 0
            pledged = extracted.get("pledgedAmounts", 0) or 0
            loc = extracted.get("locBalance", 0) or 0
            net_liquid = max(0, gross_liquid - margin - pledged - loc)

        return {
            "recurringCash": str(int(qualifying)),
            "totalAssets": str(int(total_assets or net_liquid)),
            "liquidAssets": str(int(net_liquid)),
            "existingDebt": str(int(existing_ds)),
            "contingentLiabilities": str(int(contingent)),
            "netWorth": str(int(net_worth)),
            "governingYear": extracted.get("governingYear"),
            "taxYears": extracted.get("taxYears", []),
            "k1Detail": extracted.get("k1Detail", []),
            "registration": extracted.get("registration", ""),
            "documentSourced": True,
            "dataConfidence": extracted.get("dataConfidence", "high"),
            "isCorporate": False,
            "agi": str(int(extracted.get("agi", 0) or 0)),
            "federalTaxesPaid": str(int(extracted.get("federalTaxesPaid", 0) or 0)),
        }


@app.post("/parse-spec")
@limiter.limit("30/hour")
async def parse_spec(request: Request, req: dict):
    """Parse aircraft spec sheet PDF and return structured fields."""
    if not ANTHROPIC_API_KEY:
        raise HTTPException(status_code=500, detail="ANTHROPIC_API_KEY not configured")

    base64_data = req.get("base64", "")
    if not base64_data:
        raise HTTPException(status_code=400, detail="No base64 data provided")

    import json as _json, re as _re

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                ANTHROPIC_URL,
                headers={
                    "x-api-key": ANTHROPIC_API_KEY,
                    "anthropic-version": "2023-06-01",
                    "anthropic-beta": "pdfs-2024-09-25",
                    "content-type": "application/json"
                },
                json={
                    "model": "claude-sonnet-4-6",
                    "max_tokens": 500,
                    "messages": [{
                        "role": "user",
                        "content": [
                            {
                                "type": "document",
                                "source": {
                                    "type": "base64",
                                    "media_type": "application/pdf",
                                    "data": base64_data
                                }
                            },
                            {
                                "type": "text",
                                "text": (
                                "Extract aircraft specification data from this spec sheet. "
                                "Return ONLY valid JSON with exactly these fields:\n"
                                "{\n"
                                "  \"year\": 2019,\n"
                                "  \"make\": \"Bombardier\",\n"
                                "  \"model\": \"Challenger 350\",\n"
                                "  \"serialNumber\": \"20632\",\n"
                                "  \"registration\": \"N599JF\",\n"
                                "  \"totalAirframeHours\": 2424,\n"
                                "  \"engineProgram\": \"JSSI Essential Select Plus\",\n"
                                "  \"engineProgramTier\": \"independent\"\n"
                                "}\n"
                                "For year: look for an explicit model year first. If not stated, "
                                "derive it from dates in this priority order: "
                                "(1) Entry into Service date — use this year if present. "
                                "(2) Certificate of Airworthiness date — use only if no EIS date found. "
                                "Entry into Service is preferred because it reflects when the aircraft "
                                "entered the market and is the correct basis for pricing. "
                                "For example: EIS March 2020 → year = 2020. CoA October 2019 with EIS March 2020 → year = 2020. "
                                "Do not leave year null if any delivery, EIS, or airworthiness date is present. "
                                "For engineProgram: look for engine maintenance program enrollment on the ENGINES "
                                "specifically (not APU, not airframe/avionics programs like ProParts). "
                                "Return the exact program name as listed on the sheet (whatever spacing/wording the "
                                "sheet itself uses — do not normalize it), or null if not found. This field is for "
                                "display only; do not use it for pricing — that's what engineProgramTier is for. "
                                "For engineProgramTier: classify the SAME engine program into exactly one of these "
                                "canonical tiers, based on the engine family (visible from make/model — PW500 family "
                                "covers Citation Excel/XLS/XLS+/XLS Gen2; HTF7000 covers Challenger 300/350/3500; "
                                "BR710 covers G450/G550/G650 and other large Gulfstreams):\n"
                                "  \"premium\" — top OEM tier: PW500 Power Advantage Plus/PA+/ESP Gold/ESP-G; "
                                "HTF7000 MSP Gold/MSP-G/CMSP Gold; BR710 CorporateCare Enhanced/RRCC Enhanced/RRCC-E.\n"
                                "  \"baseline\" — standard OEM tier: PW500 Power Advantage/ESP (not Plus/Gold); "
                                "HTF7000 MSP/CMSP (not Gold); BR710 CorporateCare/RRCC (not Enhanced).\n"
                                "  \"smartparts\" — Bombardier's own alternative to Honeywell MSP (Smart Parts Plus, "
                                "Dependability Plus). Only applies to HTF7000/Challenger aircraft.\n"
                                "  \"independent\" — third-party/multi-make coverage, not OEM-specific: JSSI (any "
                                "variant), Engine Assurance Program/EAP, N1 Smart Engine/AvGuard, Vector VMAX, "
                                "Aerodynamics SA, Propulsion International, eJet Services.\n"
                                "  \"off_program\" — explicitly not enrolled in any engine program.\n"
                                "  \"unknown\" — engine program field not found on the sheet, or enrollment is "
                                "mentioned but the specific program/tier isn't identifiable from the text.\n"
                                "Use null for any other field not found. No markdown, no explanation, just JSON."
                                )
                            }
                        ]
                    }]
                },
                timeout=60.0
            )

        if response.status_code != 200:
            body = response.text[:300]
            print(f"[/parse-spec] Claude API {response.status_code}: {body}")
            raise HTTPException(status_code=502, detail=f"Claude API error {response.status_code}: {body}")

        raw = response.json()
        text = ""
        for block in raw.get("content", []):
            if block.get("type") == "text":
                text += block.get("text", "")

        # Strip markdown fences, then extract the JSON object
        text = _re.sub(r"```[a-z]*", "", text).replace("```", "").strip()
        match = _re.search(r'\{.*\}', text, _re.DOTALL)
        if match:
            text = match.group(0)
        parsed = _json.loads(text)
        print(f"[/parse-spec] Parsed: {parsed}")
        return {"success": True, "data": parsed}

    except HTTPException:
        raise
    except Exception as e:
        err = traceback.format_exc()
        print(f"[/parse-spec] ERROR: {err}")
        raise HTTPException(status_code=500, detail=str(e))
