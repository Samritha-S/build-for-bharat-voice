"""Run the rule-based NLU parser on 10 sample utterances and print a summary table."""

import sys
from pathlib import Path

# Allow running directly from repo root without manually setting PYTHONPATH
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.nlu.parser import parse_utterance

SAMPLES: list[tuple[str, str]] = [
    ("hi-IN", "Ramesh ko 200 rupaye udhaar"),
    ("hi-IN", "रमेश ने डेढ़ सौ रुपये दिए"),
    ("ta-IN", "ரமேஷ்க்கு இருநூறு ரூபாய் கடன்"),
    ("ta-IN", "ரமேஷ் எவ்வளவு பாக்கி"),
    ("en-IN", "Ramesh owes 500"),
    ("en-IN", "how much does Ramesh owe"),
    ("en-IN", "Ramesh 200"),
    ("en-IN", "Rakesh paid 100"),
    ("hi-IN", "aaj ka total"),
    ("en-IN", "hello there"),
]


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    header = (
        f"{'Lang':<6} | {'Utterance':<34} | {'Intent':<14} | "
        f"{'Name':<10} | {'Amount':<6} | {'Missing':<10} | {'Conf':<4}"
    )
    print(header)
    print("-" * len(header))
    for lang, text in SAMPLES:
        res = parse_utterance(text, language=lang)
        name = str(res.slots.get("name") or "-")
        amount = str(res.slots.get("amount") if res.slots.get("amount") is not None else "-")
        missing = ",".join(res.missing) if res.missing else "-"
        print(
            f"{lang:<6} | {text:<34} | {res.intent:<14} | "
            f"{name:<10} | {amount:<6} | {missing:<10} | {res.confidence:<4.2f}"
        )


if __name__ == "__main__":
    main()
