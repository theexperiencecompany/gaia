"""Docstrings for the artifact tool."""

CREATE_ARTIFACT = """Create a shareable PDF-exportable artifact card (never write HTML/MD/files for these; code/CSVs still go in files).
Gather facts first, then call once:
- `kind`: dashboard, report, plan, comparison, memo, or document.
- `title`: artifact title in user's words.
- `brief`: verbatim source facts/numbers/series/dates/quotes/URLs + key message. Never add computed totals/differences/shares/averages (artifact computes them).
- `interactive`: true only for calculators/simulators/small tools (`kind="document"`).
Returns the link to give the user; on failure fix brief before retrying."""
