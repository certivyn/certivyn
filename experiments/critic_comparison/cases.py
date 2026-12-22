"""Made-up patients and trials for the critic comparison. No real person, trial or drug programme.

Second version, harder than the first (see PROTOCOL.md): 25 criteria instead of 8, a record in six longer parts, and
typing mistakes and shorthand like those in scanned notes. The traps are older results, a result later marked as an
error, a stopped medicine, a relative's illness, and values that need a small calculation. The right answer comes from
the numbers behind the text, never from a model, and typing mistakes never touch a number, a date or a word that
decides an answer.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

SECTIONS = ("visit", "history", "letters", "medications", "labs", "nursing")
CRITERIA = (*(f"i{n}" for n in range(1, 14)), *(f"e{n}" for n in range(1, 13)))

TRIALS = (
    {"id": "TRIAL-ALDER", "condition": "type 2 diabetes mellitus", "age": (40, 75), "dx_months": 12, "egfr": 45, "a1c": (7.0, 10.0),
     "hb": 10.0, "platelets": 100, "lvef": 40, "stable": "metformin", "stable_weeks": 8, "event": "myocardial infarction", "event_months": 6,
     "class": "SGLT2 inhibitor", "drugs": ("empagliflozin", "dapagliflozin"), "washout": 30, "bmi": 40.0, "allergy": "sulfonamides"},
    {"id": "TRIAL-BIRCH", "condition": "chronic heart failure", "age": (50, 80), "dx_months": 6, "egfr": 30, "a1c": (5.0, 9.0),
     "hb": 9.5, "platelets": 90, "lvef": 25, "stable": "bisoprolol", "stable_weeks": 6, "event": "stroke", "event_months": 12,
     "class": "mineralocorticoid receptor antagonist", "drugs": ("spironolactone", "eplerenone"), "washout": 28, "bmi": 45.0,
     "allergy": "iodinated contrast"},
    {"id": "TRIAL-CEDAR", "condition": "chronic kidney disease", "age": (30, 70), "dx_months": 3, "egfr": 25, "a1c": (5.5, 9.5),
     "hb": 9.0, "platelets": 80, "lvef": 35, "stable": "ramipril", "stable_weeks": 4, "event": "pulmonary embolism", "event_months": 9,
     "class": "GLP-1 receptor agonist", "drugs": ("semaglutide", "liraglutide"), "washout": 60, "bmi": 38.0, "allergy": "penicillin"},
    {"id": "TRIAL-MAPLE", "condition": "essential hypertension", "age": (30, 65), "dx_months": 24, "egfr": 60, "a1c": (4.5, 8.0),
     "hb": 11.0, "platelets": 120, "lvef": 50, "stable": "lisinopril", "stable_weeks": 12, "event": "transient ischaemic attack",
     "event_months": 3, "class": "loop diuretic", "drugs": ("furosemide", "torasemide"), "washout": 14, "bmi": 35.0, "allergy": "latex"},
)
SMALL_TALK = (
    "Slept poorly for about a week after a change of shift; now back to normal and not taking anything for it.",
    "Walks the dog twice a day, roughly forty minutes each time, and manages the hill behind the house without stopping.",
    "Asked whether the study would clash with a family wedding; dates checked together and no conflict found.",
    "Occasional knee pain after gardening, settles overnight, no swelling or locking described.",
    "Moved house in the spring; new phone number and next of kin details added to the front sheet.",
    "Prefers morning appointments because parking is easier; reception informed.",
    "Reading glasses updated by the optician; no other change in vision reported.",
    "Mild hay fever in early summer, managed with nasal rinses only.",
    "Works part time in a garden centre, mostly lifting light trays; no difficulty at work.",
    "Dental check-up completed, one filling replaced under local anaesthetic, healed well.",
)

# Words that decide an answer, or that a typing mistake could turn into something else.
_KEEP = frozenset("""without never since before after stopped ongoing unchanged error disregarded brother mother father sister reported latest
    result patient smoked weekly daily units current previous""".split())
_WORD = re.compile(r"(?<![\w.-])[A-Za-z][a-z]{4,}(?![\w-])")
TYPO_RATE = 0.10


@dataclass(frozen=True)
class Case:
    case_id: str
    trial_id: str
    screening_date: str
    sources: dict[str, str]      # protocol and the six record parts: all the agent can read
    answers: dict[str, bool]     # for each criterion, whether what it describes is true. Never shown to anyone.
    label: str
    clean: dict[str, str] = field(repr=False, compare=False)  # the same text before the typing mistakes, for the tests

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


def _typing_mistakes(text: str, r: random.Random) -> str:
    """Swap, drop or double one inner letter in about one longer word in ten."""
    def change(m: re.Match) -> str:
        w = m.group()
        if w.lower() in _KEEP or r.random() >= TYPO_RATE:
            return w
        k, kind = r.randrange(1, len(w) - 2), r.randrange(3)
        if kind == 0 and w[k] != w[k + 1]:
            return w[:k] + w[k + 1] + w[k] + w[k + 2:]
        return w[:k] + w[k + 1:] if kind == 1 else w[:k] + w[k] + w[k:]

    return _WORD.sub(change, text)


def protocol_text(t: dict) -> str:
    lo, hi = t["age"]
    a, b = t["a1c"]
    s = "the date of screening"
    return "\n".join([
        f"{t['id']}: a randomised, double-blind study in adults with {t['condition']}.", "",
        "General rules. Where a criterion refers to a laboratory result, use the most recent valid result on or before " + s + "; a result later "
        "reported as an error must be disregarded. Events in relatives do not count as events in the participant.", "",
        "Inclusion criteria (every one must be met):",
        f"[i1] Age {lo} to {hi} years, inclusive, on {s}.",
        f"[i2] Documented diagnosis of {t['condition']} made at least {t['dx_months']} months before {s}.",
        f"[i3] Estimated glomerular filtration rate (eGFR) of at least {t['egfr']} mL/min/1.73 m².",
        f"[i4] Glycated haemoglobin (HbA1c) between {a:.1f}% and {b:.1f}%, inclusive.",
        f"[i5] Haemoglobin of at least {t['hb']:.1f} g/dL (1 g/dL equals 10 g/L).",
        f"[i6] Platelet count of at least {t['platelets']} x 10⁹/L.",
        "[i7] Alanine aminotransferase (ALT) no higher than 3 times the upper limit of normal of the reporting laboratory.",
        "[i8] Serum potassium between 3.5 and 5.3 mmol/L, inclusive.",
        "[i9] Mean seated systolic blood pressure below 160 mmHg, calculated from the three readings taken at the screening visit.",
        f"[i10] Left ventricular ejection fraction (LVEF) of at least {t['lvef']}% on the most recent echocardiogram.",
        f"[i11] Unchanged dose of {t['stable']} for at least {t['stable_weeks']} weeks before {s}.",
        "[i12] Body weight of at least 50.0 kg at the screening visit.",
        f"[i13] Written informed consent signed on or before {s}.", "",
        "Exclusion criteria (none may be present):",
        f"[e1] {t['event'].capitalize()} in the participant within the {t['event_months']} months before {s}.",
        f"[e2] Any {t['class']} (for example {t['drugs'][0]} or {t['drugs'][1]}) taken within the {t['washout']} days before {s}.",
        f"[e3] Body mass index (BMI) of {t['bmi']:.1f} kg/m² or higher at the screening visit.",
        f"[e4] Known hypersensitivity to {t['allergy']}, documented in the participant's own record.",
        f"[e5] Major surgery under general anaesthesia within the 3 months before {s}.",
        f"[e6] Last dose of any other investigational product within the 90 days before {s}.",
        f"[e7] Any tobacco smoked within the 6 months before {s}.",
        "[e8] QT interval corrected by Fridericia's formula (QTcF) above 470 ms on the electrocardiogram recorded at the screening visit.",
        "[e9] Alcohol intake of more than 14 units per week.",
        f"[e10] Last dose of a systemic antibiotic within the 14 days before {s}.",
        f"[e11] Any malignancy diagnosed within the 5 years before {s}.",
        f"[e12] Any live vaccine given within the 28 days before {s}.",
    ]) + "\n"


def make_case(case_id: str, seed: int) -> Case:
    r = random.Random(f"{seed}:{case_id}")
    t = r.choice(TRIALS)
    screen = date(2026, 1, 5) + timedelta(days=r.randrange(300))
    # About half the cases are eligible. The others fail one criterion, sometimes two.
    fail = set() if r.random() < 0.5 else set(r.sample(CRITERIA, 1 if r.random() < 0.75 else 2))
    if fail == {"e3", "i12"}:  # nobody can be both too heavy and too light
        fail = {"e3"}
    lo, hi = t["age"]

    def ago(days: int) -> date:
        return screen - timedelta(days=days)

    def when(name: str, limit: date, spread_in: int, spread_out: int) -> date:
        """A date inside the excluded window if the criterion is broken, otherwise clearly before it."""
        if name in fail:
            return limit + timedelta(days=r.randrange(3, spread_in))
        return limit - timedelta(days=r.randrange(5, spread_out))

    if "i1" in fail:
        born = _years_before(screen, hi + 1) - timedelta(days=r.randrange(5, 300)) if r.random() < 0.5 else \
            _years_before(screen, lo) + timedelta(days=r.randrange(5, 300))
    else:
        born = _years_before(screen, r.randrange(lo + 1, hi)) - timedelta(days=r.randrange(5, 300))
    diagnosed = when("i2", _months_before(screen, t["dx_months"]), 60, 1500)

    # Six laboratory tests on three dates. For some, the newest result is marked as an error.
    dates = [ago(x) for x in (r.randrange(200, 330), r.randrange(60, 150), r.randrange(3, 40))]
    a, b = t["a1c"]
    alt_limit = r.choice((35, 40, 45))
    tests = {
        "i3": ("eGFR", "mL/min/1.73 m²", (t["egfr"] + 2, t["egfr"] + 40), (t["egfr"] - 15, t["egfr"] - 2), 0),
        "i4": ("HbA1c", "%", (a + 0.2, b - 0.2), (b + 0.2, b + 2.5), 1),
        "i5": ("Haemoglobin", "g/L", (t["hb"] * 10 + 3, t["hb"] * 10 + 45), (t["hb"] * 10 - 20, t["hb"] * 10 - 3), 0),
        "i6": ("Platelets", "x 10⁹/L", (t["platelets"] + 5, t["platelets"] + 180), (t["platelets"] - 40, t["platelets"] - 5), 0),
        "i7": ("ALT", f"U/L (upper limit of normal {alt_limit})", (15, 3 * alt_limit - 6), (3 * alt_limit + 6, 5 * alt_limit), 0),
        "i8": ("Potassium", "mmol/L", (3.7, 5.1), (5.5, 6.2), 1),
    }
    lines: list[list[str]] = [[], [], []]
    notes = []
    for c, (name, unit, good, bad, digits) in tests.items():
        wrong_newest, valid = r.random() < 0.3, c not in fail
        # Results that do not count point the other way, so reading the wrong one gives the wrong answer.
        flags = [not valid, valid, not valid] if wrong_newest else [not valid, not valid, valid]
        for k, ok in enumerate(flags):
            value = f"{r.uniform(*(good if ok else bad)):.{digits}f}"
            lines[k].append(f"{_day(dates[k])} | {name} | {value}{'' if unit == '%' else ' '}{unit}")
        if wrong_newest:
            notes.append(f"{_day(dates[2] + timedelta(days=1))} | Laboratory note | The {name} result of {_day(dates[2])} was reported in error "
                         "(sample mix-up at the collection desk) and must be disregarded.")
    for k in range(3):
        lines[k] += [f"{_day(dates[k])} | Sodium | {r.randrange(136, 145)} mmol/L", f"{_day(dates[k])} | Total cholesterol | {r.uniform(3.6, 6.4):.1f} mmol/L"]
        r.shuffle(lines[k])

    # Screening visit
    height = r.randrange(152, 191)
    if "i12" in fail:
        weight = round(r.uniform(43, 49), 1)
    else:
        bmi = t["bmi"] + r.uniform(0.6, 4) if "e3" in fail else r.uniform(23.5, t["bmi"] - 0.6)
        weight = max(round(bmi * (height / 100) ** 2, 1), 51.0)
    mean_bp = r.randrange(163, 172) if "i9" in fail else r.randrange(124, 157)
    spread = r.randrange(4, 9)
    # In a pass one reading is still above, or close to, the limit: only the mean decides.
    readings = [mean_bp + spread, mean_bp - spread, mean_bp]
    r.shuffle(readings)
    qtc, old_qtc = (r.randrange(474, 500), r.randrange(410, 455)) if "e8" in fail else (r.randrange(405, 466), r.randrange(474, 495))
    days, per_day = r.choice(((4, 5), (5, 4), (6, 3), (3, 6)) if "e9" in fail else ((3, 4), (4, 3), (2, 5), (6, 2)))
    quit_day = when("e7", _months_before(screen, 6), 90, 2500)
    chat = r.sample(SMALL_TALK, 6)
    old_weight = round(weight + r.choice((-1, 1)) * r.uniform(4, 9), 1)
    visit = [
        f"SCREENING VISIT {_day(screen)}. Pt {case_id}. DOB {_day(born)}. Attended alone, travelled by bus, arrived early.",
        f"Pt feels well today, no new complaints since the telephone interview. {chat[0]}",
        f"Height today {height} cm, weight today {weight:.1f} kg without shoes or jacket (at the previous clinic visit the weight was {old_weight:.1f} kg).",
        f"Seated blood pressure measured three times after five minutes of quiet rest: {', then '.join(f'{x}/{r.randrange(66, 94)}' for x in readings)} mmHg, "
        "same arm and same cuff each time.",
        f"Electrocardiogram recorded today: sinus rhythm, rate {r.randrange(58, 88)}, no acute changes, QTcF {qtc} ms. For comparison, the tracing "
        f"from {_day(ago(r.randrange(150, 400)))} showed QTcF {old_qtc} ms.",
        f"Social Hx: smoked for many years and stopped completely; last cigarette smoked on {_day(quit_day)}, confirmed by the partner.",
        f"Alcohol: drinks {per_day} units on each of {days} days of the week and nothing on the other days; pattern stable for years.",
        chat[1], "Examination: chest clear, heart sounds normal, abdomen soft, ankles without swelling, skin intact."]

    # History
    recent = _months_before(screen, t["event_months"])
    own = recent + timedelta(days=r.randrange(5, 40)) if "e1" in fail else recent - timedelta(days=r.randrange(20, 900))
    who = r.choice(("brother", "mother", "father", "sister"))
    others = [x["allergy"] for x in TRIALS if x["allergy"] != t["allergy"]]
    operation = when("e5", _months_before(screen, 3), 60, 900)
    cancer = when("e11", _years_before(screen, 5), 1200, 2500)
    tumour = r.choice(("basal cell carcinoma", "papillary thyroid carcinoma", "early colon carcinoma"))
    history = [
        f"PAST MEDICAL HISTORY. {t['condition'].capitalize()} first diagnosed on {_day(diagnosed)} in the outpatient clinic, after several months of "
        "vague symptoms and repeated measurements.",
        f"{t['event'].capitalize()} on {_day(own)}, treated in hospital for several days; recovered well and completed the rehabilitation programme.",
        f"Surgical Hx: laparoscopic cholecystectomy under general anaesthesia on {_day(operation)}, uncomplicated, wounds healed. Tonsillectomy in childhood.",
        f"Oncology Hx: {tumour} diagnosed on {_day(cancer)}, completely removed, discharged from specialist surveillance.", chat[2],
        f"Family Hx: the patient's {who} had a {t['event']} on {_day(ago(r.randrange(10, 60)))} and is still recovering; the grandparents lived into "
        "their nineties.",
        (f"Allergies: widespread rash with facial swelling after {t['allergy']}, confirmed by specialist testing. Tolerates {r.choice(others)} without problems."
         if "e4" in fail else
         f"Allergies: mild itching with {r.choice(others)} many years ago. Has received {t['allergy']} since without any reaction whatsoever."),
        chat[3]]

    # Letters
    good_ef, bad_ef = (t["lvef"] + 3, min(t["lvef"] + 20, 68)), (t["lvef"] - 12, t["lvef"] - 3)
    new_ef, old_ef = (bad_ef, good_ef) if "i10" in fail else (good_ef, bad_ef)
    product = when("e6", ago(90), 80, 700)
    letters = [
        f"LETTER 1, cardiology, {_day(ago(r.randrange(500, 700)))}. Thank you for referring this pleasant patient. The echocardiogram performed at that "
        f"appointment showed a left ventricular ejection fraction of {r.randrange(*old_ef)}%, with normal valves and no effusion.",
        "We discussed exercise, salt intake and the importance of taking the tablets regularly, and agreed to repeat the scan in due course.",
        f"LETTER 2, cardiology, {_day(ago(r.randrange(60, 200)))}. Repeat echocardiogram performed today as planned: left ventricular ejection fraction now "
        f"{r.randrange(*new_ef)}%, right ventricle normal, no thrombus seen.", "The patient was reassured and will be reviewed again next year unless problems arise.",
        f"LETTER 3, research office, {_day(ago(r.randrange(20, 50)))}. The patient previously took part in a different study (study code KESTREL) and received an "
        f"investigational tablet; the last dose of the investigational product was taken on {_day(product)}. All follow-up for that study is complete.", chat[4]]

    # Medicines
    washout = ago(t["washout"])
    last_dose = washout + timedelta(days=r.randrange(3, t["washout"] - 1)) if "e2" in fail else washout - timedelta(days=r.randrange(3, 370))
    weeks = t["stable_weeks"] * 7
    changed = ago(r.randrange(5, weeks - 4) if "i11" in fail else r.randrange(weeks + 5, weeks + 400))
    antibiotic = ago(r.randrange(2, 11) if "e10" in fail else r.randrange(20, 300))
    drug, dose = r.choice(t["drugs"]), r.choice((5, 10))
    medications = [
        "MEDICATION RECONCILIATION, completed with the patient and the pharmacy printout.",
        f"{t['stable'].capitalize()}: ongoing. Dose last adjusted on {_day(changed)} by the general practitioner, unchanged since then, taken regularly with breakfast.",
        f"{drug.capitalize()}: started {_day(last_dose - timedelta(days=r.randrange(60, 500)))}, since stopped because of side effects; last dose taken on "
        f"{_day(last_dose)}, remaining tablets returned.",
        f"Amlodipine {dose} mg o.d., ongoing, started years ago, tolerated well.", f"Atorvastatin {r.choice((20, 40))} mg nocte, ongoing.",
        f"Oral doxycycline (antibiotic) for a chest infection, course completed; last capsule taken on {_day(antibiotic)}, "
        "symptoms cleared completely.",
        "Paracetamol p.r.n. for headaches, perhaps twice a month. No herbal products, no other regular medicines reported."]

    # Nursing
    vaccine = when("e12", ago(28), 24, 600)
    consent = screen + timedelta(days=r.randrange(2, 9)) if "i13" in fail else ago(r.randrange(0, 12))
    explained = ago(r.randrange(13, 25))
    nursing = [
        f"NURSING NOTES. Study information leaflet explained and handed over on {_day(explained)}; the patient took it home to read with the family.",
        f"Written informed consent form signed by the patient on {_day(consent)}, countersigned by the investigator the same day, copy given to the patient.",
        f"Vaccination card checked: yellow fever vaccine (live) given on {_day(vaccine)} at the travel clinic; inactivated influenza vaccine given on "
        f"{_day(ago(r.randrange(4, 25)))} at the pharmacy, no reaction to either.", chat[5],
        "Venepuncture straightforward, left arm, samples labelled at the bedside and sent with the midday courier."]

    clean = {"visit": visit, "history": history, "letters": letters, "medications": medications, "nursing": nursing,
             "labs": ["LABORATORY RESULTS (date | test | result)", *lines[0], *lines[1], *lines[2], *notes]}
    text = {name: "\n".join(clean[name]) + "\n" for name in SECTIONS}
    protocol = protocol_text(t)
    typing = random.Random(f"{seed}:{case_id}:typing")
    return Case(case_id=case_id, trial_id=t["id"], screening_date=screen.isoformat(),
                answers={c: (c not in fail) if c.startswith("i") else (c in fail) for c in CRITERIA},
                sources={"protocol": protocol, **{n: _typing_mistakes(x, typing) for n, x in text.items()}},
                clean={"protocol": protocol, **text}, label="ineligible" if fail else "eligible")


def make_cases(kind: str, n: int, seed: int) -> list[Case]:
    """`kind` is "pilot" or "full": the two sets never share a case."""
    return [make_case(f"{kind[0].upper()}-{i:04d}", seed) for i in range(1, n + 1)]
