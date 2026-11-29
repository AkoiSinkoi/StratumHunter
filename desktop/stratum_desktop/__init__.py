"""Stratum Hunter desktop app.

The app answers one question: *given a start and an end system, which systems
reachable with the ship's jump range are worth a stop, and which planet in them
is the most likely host of Stratum Tectonicas?*

It ships two data sources and one trainable scorer:

* the public Spansh API (default, nothing to download);
* a local SQLite built from a Spansh dump (fast, works offline);
* a logistic scorer whose weights are refitted from the commander's own
  counts of finds per system.
"""

__version__ = "0.2.5"
