"""Accuracy survey: PDFs from many producers whose right answer is known in advance.

    python -m survey                    build if needed, then run both generated sets
    python -m survey --set tuning       one set
    python -m survey --fix              fixed copies of the tuning set, attacked afterwards
    python -m survey --set final --final-run    the one last run, totals only
    python -m survey --set locked --final-run          the one run of the locked set
    python -m survey --set locked --final-run --fix    its fixed copies, attacked afterwards
    python -m survey --public           false alarms on official public documents
    python -m survey --help             everything else

Every file is made from a description that already states the answer, so no
detector takes part in deciding what is right. The producers live in their own
virtual environment under the cache, never in the project's.
"""

import os
from pathlib import Path

CACHE = Path(
    os.environ.get("TRUEREDACT_SURVEY_CACHE", Path.home() / ".cache/trueredact-survey")
)
