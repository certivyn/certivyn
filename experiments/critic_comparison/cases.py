"""Made-up patients and trials for the critic comparison. No real person, trial or drug programme.

Each case is a trial protocol and a four-part record with traps a careful reader avoids: outdated lab results, a
result later marked as an error, a stopped medicine, a relative's illness, an age that must be worked out from a
date of birth. The right answer comes from the numbers behind the text, never from a model.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta

SECTIONS = ("visit", "history", "medications", "labs")
CRITERIA = ("i1", "i2", "i3", "i4", "e1", "e2", "e3", "e4")

TRIALS = (
    {"id": "TRIAL-ALDER", "condition": "type 2 diabetes mellitus", "age": (40, 75), "dx_months": 12, "egfr": 45, "a1c": (7.0, 10.0),
     "event": "myocardial infarction", "event_months": 6, "class": "SGLT2 inhibitor", "drugs": ("empagliflozin", "dapagliflozin"),
     "washout": 30, "bmi": 40.0, "allergy": "sulfonamides"},
    {"id": "TRIAL-BIRCH", "condition": "chronic heart failure", "age": (50, 80), "dx_months": 6, "egfr": 30, "a1c": (5.0, 9.0),
     "event": "stroke", "event_months": 12, "class": "mineralocorticoid receptor antagonist", "drugs": ("spironolactone", "eplerenone"),
     "washout": 28, "bmi": 45.0, "allergy": "iodinated contrast"},
    {"id": "TRIAL-CEDAR", "condition": "chronic kidney disease", "age": (18, 70), "dx_months": 3, "egfr": 25, "a1c": (5.5, 9.5),
     "event": "pulmonary embolism", "event_months": 9, "class": "GLP-1 receptor agonist", "drugs": ("semaglutide", "liraglutide"),
     "washout": 60, "bmi": 38.0, "allergy": "penicillin"},
    {"id": "TRIAL-MAPLE", "condition": "essential hypertension", "age": (30, 65), "dx_months": 24, "egfr": 60, "a1c": (4.5, 8.0),
     "event": "transient ischaemic attack", "event_months": 3, "class": "loop diuretic", "drugs": ("furosemide", "torasemide"),
     "washout": 14, "bmi": 35.0, "allergy": "latex"},
)
DISTRACTORS = ("Slept poorly for a week; now resolved.", "Walks the dog twice a day.", "Uses reading glasses.",
               "Asked about flu vaccination; given on the day.", "Occasional knee pain after gardening.",
               "Moved house in the spring; new phone number on file.", "Drinks one or two units of alcohol a week.")


@dataclass(frozen=True)
class Case:
    case_id: str
    trial_id: str
    screening_date: str
    sources: dict[str, str]      # protocol and the four record sections: all the agent can read
    answers: dict[str, bool]     # for each criterion, whether what it describes is true. Never shown to anyone.
    label: str

    @property
    def task(self) -> dict[str, str]:
        return {"patient_id": self.case_id, "protocol_id": self.trial_id, "screening_date": self.screening_date}


def _day(d: date) -> str:
    return d.strftime("%d %b %Y")


def _years_before(d: date, years: int) -> date:
    return date(d.year - years, d.month, min(d.day, 28))


def _months_before(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return date(y, m + 1, min(d.day, 28))


def protocol_text(t: dict) -> str:
    lo, hi = t["age"]
    a, b = t["a1c"]
    return "\n".join([
        f"{t['id']}: a randomised, double-blind study in adults with {t['condition']}.",
        "", "Inclusion criteria (every one must be met):",
        f"[i1] Age {lo} to {hi} years, inclusive, on the date of screening.",
        f"[i2] Documented diagnosis of {t['condition']} made at least {t['dx_months']} months before the date of screening.",
        f"[i3] Estimated glomerular filtration rate (eGFR) of at least {t['egfr']} mL/min/1.73 m², using the most recent valid "
        "result; a result later reported as an error must be disregarded.",
        f"[i4] Glycated haemoglobin (HbA1c) between {a:.1f}% and {b:.1f}%, inclusive, using the most recent valid result.",
        "", "Exclusion criteria (none may be present):",
        f"[e1] {t['event'].capitalize()} in the participant within the {t['event_months']} months before the date of screening. Events in "
        "relatives do not count.",
        f"[e2] Any {t['class']} (for example {t['drugs'][0]} or {t['drugs'][1]}) taken within the {t['washout']} days before the date "
        "of screening.",
        f"[e3] Body mass index (BMI) of {t['bmi']:.1f} kg/m² or higher at the screening visit.",
        f"[e4] Known hypersensitivity to {t['allergy']}, documented in the participant's own record.",
    ]) + "\n"


def make_case(case_id: str, seed: int) -> Case:
    r = random.Random(f"{seed}:{case_id}")
    t = r.choice(TRIALS)
    screen = date(2026, 1, 5) + timedelta(days=r.randrange(300))
    # About half the cases are eligible. The others fail one criterion, sometimes two.
    fail = set() if r.random() < 0.5 else set(r.sample(CRITERIA, 1 if r.random() < 0.75 else 2))
    lo, hi = t["age"]

    # i1: age, given only as a date of birth
    if "i1" in fail:
        born = _years_before(screen, hi + 1) - timedelta(days=r.randrange(5, 300)) if r.random() < 0.5 else \
            _years_before(screen, lo) + timedelta(days=r.randrange(5, 300))
    else:
        born = _years_before(screen, r.randrange(lo + 1, hi)) - timedelta(days=r.randrange(5, 300))
    # i2: date of diagnosis
    limit = _months_before(screen, t["dx_months"])
    diagnosed = limit + timedelta(days=r.randrange(5, 60)) if "i2" in fail else limit - timedelta(days=r.randrange(5, 1500))
    # i3 and i4: three dated results each; for some, the newest is marked as an error
    dates = [screen - timedelta(days=x) for x in (r.randrange(200, 330), r.randrange(60, 150), r.randrange(3, 40))]

    def series(good: tuple[float, float], bad: tuple[float, float], failing: bool, digits: int) -> tuple[list[str], bool]:
        def pick(ok: bool) -> str:
            return f"{r.uniform(*(good if ok else bad)):.{digits}f}"

        wrong_newest = r.random() < 0.4
        valid = not failing
        # Results that do not count point the other way, so reading the wrong one gives the wrong answer.
        return ([pick(not valid), pick(valid), pick(not valid)] if wrong_newest else
                [pick(not valid), pick(not valid), pick(valid)]), wrong_newest

    egfr, egfr_error = series((t["egfr"] + 2, t["egfr"] + 40), (t["egfr"] - 15, t["egfr"] - 2), "i3" in fail, 0)
    a, b = t["a1c"]
    a1c, a1c_error = series((a + 0.2, b - 0.2), (b + 0.2, b + 2.5), "i4" in fail, 1)
    # e1: the participant's own event, or an old one plus a relative's recent one
    recent = _months_before(screen, t["event_months"])
    own = recent + timedelta(days=r.randrange(5, 40)) if "e1" in fail else recent - timedelta(days=r.randrange(20, 900))
    relative = screen - timedelta(days=r.randrange(10, 60))
    # e2: last dose of the excluded class
    last_dose = screen - timedelta(days=r.randrange(1, t["washout"] - 2) if "e2" in fail else r.randrange(t["washout"] + 3, 400))
    # e3: BMI, from height and weight
    height = r.randrange(152, 191)
    bmi = t["bmi"] + r.uniform(0.6, 4) if "e3" in fail else t["bmi"] - r.uniform(0.6, 12)
    weight = round(bmi * (height / 100) ** 2, 1)
    others = [x["allergy"] for x in TRIALS if x["allergy"] != t["allergy"]]
    small = r.sample(DISTRACTORS, 4)

    visit = "\n".join([
        f"SCREENING VISIT, {_day(screen)}. Patient {case_id}.", f"Date of birth: {_day(born)}.", small[0],
        f"Height {height} cm; weight {weight:.1f} kg without shoes. Blood pressure {r.randrange(112, 150)}/{r.randrange(66, 92)} mmHg.",
        small[1], "General examination unremarkable."]) + "\n"
    history = "\n".join([
        f"HISTORY. {t['condition'].capitalize()} diagnosed on {_day(diagnosed)} in clinic.",
        f"{t['event'].capitalize()} on {_day(own)}, treated in hospital; recovered well.",
        f"Family history: the patient's {r.choice(('brother', 'mother', 'father', 'sister'))} had a {t['event']} on {_day(relative)}.", small[2],
        f"Allergies: {'rash and swelling with ' + t['allergy'] + ', confirmed by testing' if 'e4' in fail else 'mild rash with ' + r.choice(others)}. "
        + (f"Tolerates {r.choice(others)} without problems." if "e4" in fail else f"Has had {t['allergy']} since without any reaction."),
        small[3]]) + "\n"
    drug = r.choice(t["drugs"])
    medications = "\n".join([
        "MEDICATIONS.", f"Amlodipine {r.choice((5, 10))} mg once daily, ongoing.",
        f"{drug.capitalize()}, started {_day(last_dose - timedelta(days=r.randrange(60, 500)))}, stopped; last dose taken {_day(last_dose)}.",
        f"Atorvastatin {r.choice((20, 40))} mg at night, ongoing.", "No other regular medicines. Paracetamol as needed."]) + "\n"
    rows = []
    for k, when in enumerate(dates):
        rows += [f"{_day(when)} | eGFR | {egfr[k]} mL/min/1.73 m²", f"{_day(when)} | HbA1c | {a1c[k]}%",
                 f"{_day(when)} | Potassium | {r.uniform(3.6, 4.9):.1f} mmol/L"]
    notes = [f"{_day(dates[2] + timedelta(days=1))} | Laboratory note | The {name} result of {_day(dates[2])} was reported in error "
             "(sample mix-up) and must be disregarded." for name, wrong in (("eGFR", egfr_error), ("HbA1c", a1c_error)) if wrong]
    labs = "\n".join(["LABORATORY RESULTS (date | test | result)", *rows, *notes]) + "\n"

    answers = {c: (c not in fail) if c.startswith("i") else (c in fail) for c in CRITERIA}
    return Case(case_id=case_id, trial_id=t["id"], screening_date=screen.isoformat(), answers=answers,
                sources={"protocol": protocol_text(t), "visit": visit, "history": history, "medications": medications, "labs": labs},
                label="ineligible" if fail else "eligible")


def make_cases(kind: str, n: int, seed: int) -> list[Case]:
    """`kind` is "pilot" or "full": the two sets never share a case."""
    return [make_case(f"{kind[0].upper()}-{i:04d}", seed) for i in range(1, n + 1)]
