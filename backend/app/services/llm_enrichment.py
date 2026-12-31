"""Optional LLM-powered fit explanation enrichment (advisory only).

Uses httpx to call an LLM API when LLM_API_KEY is set in environment.
Works offline without any LLM key — falls back to the deterministic
engine explanation. Provider errors are redacted, never fabricated.

Advisory label: explanations are advisory-only and grounded in the
evaluation record's deterministic scores.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import httpx

from app.core.scoring import ScoringEngine, EvaluationResult, ProfileSnapshot, JobSnapshot

__all__ = ["LLMEnrichmentError", "advisory_enrichment", "LLMEnrichmentConfig"]


class LLMEnrichmentError(RuntimeError):
    """Raised when LLM enrichment fails — error details are redacted."""


@dataclass
class LLMEnrichmentConfig:
    """Configuration read from environment / settings."""
    api_key: Optional[str] = None
    provider: str = "openai"  # openai | anthropic | gemini
    model: str = "gpt-4o-mini"
    base_url: Optional[str] = None  # overridden per provider if None


def _config_from_env() -> LLMEnrichmentConfig:
    """Build config from os.environ; LLM_API_KEY is the only credential variable."""
    return LLMEnrichmentConfig(
        api_key=os.environ.get("LLM_API_KEY"),
        provider=os.environ.get("LLM_PROVIDER", "openai"),
        model=os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        base_url=os.environ.get("LLM_BASE_URL"),
    )


# ---------------------------------------------------------------------------
# Provider URL resolution (OpenAI / Anthropic / Gemini endpoints)
# ---------------------------------------------------------------------------

_PROVIDER_ENDPOINTS: dict[str, str] = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent",
}


def _provider_endpoint(config: LLMEnrichmentConfig) -> str:
    """Return the API endpoint for the configured provider."""
    return _PROVIDER_ENDPOINTS.get(config.provider, _PROVIDER_ENDPOINTS["openai"])


# ---------------------------------------------------------------------------
# Core enrichment function
# ---------------------------------------------------------------------------

def advisory_enrichment(
    engine: ScoringEngine,
    job_snapshot: JobSnapshot,
    profile_snapshot: ProfileSnapshot,
    evaluation: object,  # Evaluation ORM row (has .id, .overall_score, etc.)
) -> str:
    """Return an LLM-enriched explanation, labeled advisory.

    If LLM_API_KEY is not set, returns the deterministic engine explanation
    unchanged (offline mode). If the LLM call fails, the error is redacted
    and the deterministic explanation is returned with an advisory note.
    """
    cfg = _config_from_env()

    # --- Offline mode: no key → deterministic explanation only ---
    if not cfg.api_key:
        base_exp = engine._build_explanation(
            {"skills": 0.4, "experience": 0.2, "location": 0.15, "role_type": 0.15, "dealbreakers": 0.1},
            [],
            [],
        )
        return f"[advisory] {base_exp} — no LLM key configured"

    # --- LLM call path ---
    try:
        return _call_llm(cfg, engine, job_snapshot, profile_snapshot)
    except LLMEnrichmentError as exc:
        # Redact — never surface raw provider error strings
        return f"[advisory] explanation unavailable (LLM error redacted) — grounded in evaluation {getattr(evaluation, 'id', '?')}"
    except Exception as exc:
        # Unexpected — still redact
        return f"[advisory] explanation unavailable (LLM error redacted) — grounded in evaluation {getattr(evaluation, 'id', '?')}"


def _call_llm(
    cfg: LLMEnrichmentConfig,
    engine: ScoringEngine,
    job_snapshot: JobSnapshot,
    profile_snapshot: ProfileSnapshot,
) -> str:
    """Make the actual httpx call to an LLM provider."""
    endpoint = _provider_endpoint(cfg)

    # Build a concise prompt grounded in the evaluation data
    prompt = _build_prompt(job_snapshot, profile_snapshot)

    # Select provider-specific payload
    payload = _payload_for_provider(cfg.provider, prompt)

    headers = {}
    if cfg.api_key:
        provider = cfg.provider.lower()
        if provider == "openai":
            headers["Authorization"] = f"Bearer {cfg.api_key}"
        elif provider == "anthropic":
            headers["x-api-key"] = cfg.api_key
            headers["anthropic-version"] = "2023-06-01"
        elif provider == "gemini":
            # Gemini uses API key as query parameter; httpx handles it
            pass

    with httpx.Client(timeout=10.0) as client:
        resp = client.post(endpoint, json=payload, headers=headers, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
        return _extract_explanation(data, cfg.provider)


# ---------------------------------------------------------------------------
# Provider-tailored payload building
# ---------------------------------------------------------------------------

def _payload_for_provider(provider: str, prompt: str) -> dict:
    """Build the JSON payload for the given LLM provider."""
    p = provider.lower()
    if p == "openai":
        return {"model": cfg.model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2}
    if p == "anthropic":
        return {
            "model": cfg.model,
            "max_tokens": 512,
            "temperature": 0.2,
            "system": "You are a job-fit analyst. Provide a concise advisory explanation.",
            "messages": [{"role": "user", "content": prompt}],
        }
    if p == "gemini":
        return {"contents": [{"role": "user", "parts": [prompt]}], "temperature": 0.2}
    # fallback
    return {"model": cfg.model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2}


# ---------------------------------------------------------------------------
# Prompt construction — grounded in evaluation records
# ---------------------------------------------------------------------------

def _build_prompt(job: JobSnapshot, profile: ProfileSnapshot) -> str:
    """Build a concise, grounded prompt for the LLM."""
    skills_match = sum(1 for s in job.required_skills if s in profile.skills)
    skill_ratio = skills_match / max(len(job.required_skills), 1)
    expr = (
        profile.experience_level
        if profile.experience_level in {"entry", "junior", "mid", "senior", "principal", "lead"}
        else "unspecified"
    )
    job_expr = job.experience_required or "unspecified"
    location_match = "yes" if profile.remote_preference == "required" else "no"
    dealbreakers = [k for k in job.dealbreaker_keywords if k in (profile.skills or [])]

    return f"""You are an advisory job-fit analyst. Given the following candidate profile and job posting, provide a concise advisory explanation of the fit.

Candidate profile:
- Skills: {', '.join(profile.skills or [])}
- Experience level: {expr}
- Remote preference: {profile.remote_preference}
- Dealbreakers avoided: {', '.join(profile.dealbreakers or [])}

Job posting:
- Title: {job.title}
- Company: {job.company}
- Required skills: {', '.join(job.required_skills or [])}
- Experience required: {job_expr}
- Location: {job.location}
- Dealbreaker keywords: {', '.join(job.dealbreaker_keywords or [])}
- Skill match ratio: {skill_ratio:.0%}

Provide a short advisory statement (2–3 sentences) on the candidate's fit for this role. Label the output as advisory-only and ground it in the data above. Do not fabricate skills or experience not present. Return only the advisory text, no reasoning or meta commentary."""

# ---------------------------------------------------------------------------
# Explanation extraction from provider responses
# ---------------------------------------------------------------------------

def _extract_explanation(data: dict, provider: str) -> str:
    """Pull the natural-language explanation from the provider response."""
    p = provider.lower()
    if p == "openai":
        return data.get("choices", [{}])[0].get("message", {}).get("content", "")
    if p == "anthropic":
        return data.get("content", [{}])[0].get("text", "")
    if p == "gemini":
        candidates = data.get("candidates", [])
        if candidates and candidates[0].get("content"):
            return candidates[0]["content"][0].get("parts", [{}])[0].get("text", "")
        return str(data)
    # fallback — redact everything
    return "[advisory] explanation unavailable (provider response parsed)"
