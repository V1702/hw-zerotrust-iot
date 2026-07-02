"""STEP 1 / Phase A — ML detector robustness evaluation (offline, evaluate-only).

Phase A.1 attacks the shipped ``zerotrust_ai_v1`` detector in its 80-dim power
feature space with IBM ART and measures where it breaks. Nothing here retrains
or modifies the shipped model — the v1 artifacts under ``models/trained/`` are
read-only evidence. See ``current_state.md`` (STEP 1) for the A.1/A.2/A.3 roadmap.
"""
