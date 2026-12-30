"""
AidFlow AI - AI Service
Prompt management and integration with Groq.
"""

from app.utils.groq_client import call_groq


def generate_checklist(scheme_name: str, eligibility_summary: str) -> list[dict]:
    """Generate a step-by-step checklist for a scheme application."""
    
    system_prompt = """
    You are an expert government scheme advisor.
    Based on the scheme details, generate a step-by-step checklist for a citizen applying for it.

    Output MUST be a JSON object with an "items" array of step objects.
    Each object in "items" must have:
    - "title": A short, clear action item (max 10 words)
    - "description": A slightly longer explanation (optional, max 20 words)
    - "due_date_offset_days": Estimated number of days from today this should be done (integer)

    Example:
    {
        "items": [
            {
                "title": "Gather required documents",
                "description": "Collect Aadhaar card and income certificate",
                "due_date_offset_days": 2
            }
        ]
    }
    """
    
    user_prompt = f"Scheme: {scheme_name}\nEligibility & Requirements: {eligibility_summary}"
    
    result = call_groq(system_prompt, user_prompt, temperature=0.3, max_tokens=1024)
    
    if isinstance(result, dict):
        if isinstance(result.get("items"), list):
            return result["items"]
        if len(result.keys()) == 1:
            key = list(result.keys())[0]
            if isinstance(result[key], list):
                return result[key]
            
    if isinstance(result, list):
        return result
        
    # Fallback empty list if parsing failed completely
    return []
