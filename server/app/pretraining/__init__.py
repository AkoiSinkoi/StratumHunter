"""Pre-training layer: observations, fitting and system proposals.

This package is deliberately separate from the API.  It answers a different
question than the static predicate does:

* the predicate says "this body *could* host Stratum Tectonicas";
* the pre-training layer records what was actually found there and re-derives
  the windows from those observations.

Everything here works offline on JSON Lines files.  Only :mod:`app.pretraining.propose`
talks to Spansh, and it is meant to run on the machine that has outbound access.
"""

from app.pretraining.models import Observation

__all__ = ["Observation"]
