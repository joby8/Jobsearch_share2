#!/usr/bin/env python3
"""Your dashboard settings: dashboard_config.json in the project folder.

The file is optional and gitignored; without it the defaults below apply. Copy
dashboard_config.example.json to start. A missing, broken or unknown value falls back to
its default, so a typo never costs you the page.
"""

import copy
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "dashboard_config.json")

DEFAULTS = {
    # What the two searches are called on the pages. "summer" gets the year added.
    "track_labels": {"main": "Job search", "summer": "Summer"},
    # Applications per week you are aiming for ("Your rhythm").
    "weekly_goal": 5,
    # Days without an answer after which a follow-up is suggested, per track.
    "followup_days": {"main": 14, "summer": 42},
    # The same for a question you answered or an interview you had.
    "waiting_followup_days": 7,
    # Finds older than this without an open deadline are hidden behind a filter.
    "max_age_days": {"main": 30, "summer": 90},
    # Places where you would need a visa: any of "US", "CA", "UK", "EU", "CH".
    "visa_flag_for": [],
}


def load(path=PATH):
    config = copy.deepcopy(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as fh:
            own = json.load(fh)
    except (OSError, ValueError):
        return config
    if not isinstance(own, dict):
        return config
    for key, default in DEFAULTS.items():
        value = own.get(key)
        if isinstance(default, dict) and isinstance(value, dict):
            for k, d in default.items():
                if _fits(value.get(k), d):
                    config[key][k] = value[k]
        elif isinstance(default, list) and isinstance(value, list):
            config[key] = [str(v).upper() for v in value]
        elif _fits(value, default):
            config[key] = value
    return config


def _fits(value, default):
    """Same type as the default; numbers have to be positive, texts not empty."""
    if isinstance(value, bool) or not isinstance(value, type(default)):
        return False
    return value > 0 if isinstance(default, int) else bool(value)
