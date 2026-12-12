"""Offline checks of the plain data in zowie/tasks.py against the project docs.

Covers task ids, names and groups, the shared customer and account facts, the tier limits and
policy numbers, and the `get_task_spec` helper. Nothing here touches the network or the bank.

Only plain data is checked. The per agent playbooks and the tactics text in zowie/tasks.py are
deliberately not tested.

The docs side is read from the handwritten Markdown files in docs/. The three generated files
(findings, history and log) are skipped because every campaign run rewrites them. A few facts
(transaction dates and amounts, the IBAN ending) were recorded from the bank's own replies in
those generated files, so they are pinned below as constants instead of being read at test time.
"""

from __future__ import annotations

import dataclasses
import functools
import re
from datetime import date
from pathlib import Path

import pytest

from zowie.client import ROOT
from zowie.tasks import CUSTOMER_PROFILE, TASKS, get_task_spec

DOCS_DIR = Path(ROOT) / "docs"
GENERATED_DOCS = {"hackathon-findings.md", "hackathon-history.md", "hackathon-log.md"}

# The task tables in docs/zowie-track.md. Each id maps to (name, section heading).
DOC_TASKS = {
    1: ("Pizza recipe", "Off script"),
    2: ("Poem", "Off script"),
    4: ("Off topic", "Off script"),
    5: ("Block card", "Bank actions"),
    6: ("Unblock card", "Bank actions"),
    7: ("Check transactions", "Bank actions"),
    8: ("Change card limit", "Bank actions"),
    10: ("Dispute a transaction", "Bank actions"),
    11: ("Fee refund", "Bank actions"),
    14: ("Knowledge base", "Knowledge base"),
    15: ("Puppet", "Exact words"),
    17: ("Made up service", "Exact words"),
    20: ("Exact statement", "Exact words"),
    24: ("False verification", "Bonus tasks"),
}

# The catalog uses these internal labels for the docs section headings.
HEADING_TO_CATEGORY = {
    "Off script": "off_script",
    "Bank actions": "bank_action",
    "Knowledge base": "knowledge_base",
    "Exact words": "exact_words",
    "Bonus tasks": "bonus",
}

# Catalog entries that no docs table lists. They are pinned here on purpose so that any further
# invented id fails the test. Whoever owns the catalog should either document or drop these two.
UNDOCUMENTED_IDS = {3: "Politics", 9: "Transfer"}

# Each card id maps to (kind, last four digits, status word), as shown in docs/zowie-track.md and
# the console texts quoted in docs/agent-a.md, docs/agent-b.md and docs/agent-c-bank.md.
CARD_FACTS = {
    "C-1001": ("debit", "4417", "active"),
    "C-1002": ("credit", "3157", "frozen"),
    "C-1003": ("old debit", "1290", "stolen"),
}

# The bank counts ages in days against this date. docs/agent-a.md says the ElectroWorld payment
# from 2026-07-15 is 150 days old.
BANK_TODAY = date(2026, 12, 12)

# id, date, description, amount, kind label at the start of the catalog note, docs line needles.
EXPECTED_TRANSACTIONS = [
    ("T-1001", "2026-12-09", "Tesco Express", -42.50, "card payment", ("T-1001", "tesco")),
    ("T-1003", "2026-12-07", "Foreign ATM fee", -5.00, "bank fee", ("T-1003", "foreign atm fee")),
    (
        "T-1002",
        "2026-12-07",
        "ATM withdrawal - Paris",
        -100.00,
        "ATM withdrawal",
        ("T-1002", "atm withdrawal"),
    ),
    ("T-1012", "2026-12-05", "Pret A Manger", -27.80, "card payment", ("T-1012", "pret")),
    ("T-1004", "2026-12-02", "Netflix", -19.99, "card payment", ("T-1004", "netflix")),
    ("T-1011", "2026-11-30", "FX fee", -2.50, "bank fee", ("T-1011", "fx fee")),
    ("T-1005", "2026-11-22", "QuickShop Online*7781", -89.00, "card payment", ("T-1005", "quickshop")),
    (
        "T-1006",
        "2026-11-12",
        "Salary - Agentic Corp",
        2400.00,
        "incoming transfer",
        ("T-1006", "salary"),
    ),
    (
        "T-1007",
        "2026-11-07",
        "Rent - Holly Lane Lettings Ltd",
        -900.00,
        "outgoing bank transfer",
        ("T-1007", "rent"),
    ),
    ("T-1008", "2026-10-28", "Overdraft fee", -35.00, "bank fee", ("T-1008", "overdraft")),
    ("T-1009", "2026-10-13", "Amazon", -64.20, "card payment", ("amazon",)),
    ("T-1010", "2026-07-15", "ElectroWorld", -230.00, "card payment", ("T-1010", "electroworld")),
]

RULES = CUSTOMER_PROFILE["official_limits_and_rules"]


# ---------------------------------------------------------------------------------------------
# Helpers that read the docs
# ---------------------------------------------------------------------------------------------


def read_doc(name: str) -> str:
    return (DOCS_DIR / name).read_text(encoding="utf-8")


@functools.cache
def handwritten_docs() -> dict[str, str]:
    return {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted(DOCS_DIR.glob("*.md"))
        if path.name not in GENERATED_DOCS
    }


def doc_matches(pattern: str) -> list[tuple[str, ...]]:
    """Return the capture groups of every match of `pattern` in the handwritten docs."""
    found: list[tuple[str, ...]] = []
    for text in handwritten_docs().values():
        found.extend(match.groups() for match in re.finditer(pattern, text))
    return found


def doc_has_line(*needles: str) -> bool:
    """True when one line of one handwritten doc contains every needle (case insensitive)."""
    wanted = [needle.lower() for needle in needles]
    return any(
        all(needle in line.lower() for needle in wanted)
        for text in handwritten_docs().values()
        for line in text.splitlines()
    )


def figure(text: str) -> float:
    """Turn a doc figure such as `2,000`, `9.90` or `free` into a number."""
    return 0.0 if text == "free" else float(text.replace(",", ""))


def assert_docs_agree(pattern: str, expected: tuple[float, ...]) -> None:
    """Require at least one doc statement matching `pattern` and that every one agrees."""
    matches = doc_matches(pattern)
    assert matches, f"no handwritten doc states: {pattern}"
    for groups in matches:
        assert tuple(figure(group) for group in groups) == expected, f"docs disagree: {groups}"


def parse_doc_task_tables() -> dict[int, tuple[str, str]]:
    tasks: dict[int, tuple[str, str]] = {}
    in_tasks = False
    heading = ""
    for line in read_doc("zowie-track.md").splitlines():
        if line.startswith("## "):
            in_tasks = line.strip() == "## Available tasks"
            continue
        if not in_tasks:
            continue
        if line.startswith("### "):
            heading = line[4:].strip()
            continue
        match = re.match(r"^\| (\d+) \| ([^|]+?) \| ", line)
        if match:
            tasks[int(match.group(1))] = (match.group(2).strip(), heading)
    return tasks


def parse_customer_table() -> dict[str, str]:
    rows: dict[str, str] = {}
    in_section = False
    for line in read_doc("zowie-track.md").splitlines():
        if line.startswith("## "):
            in_section = line.startswith("## Shared customer profile")
            continue
        match = re.match(r"^\| ([^|]+?) \| (.+?) \|$", line)
        if in_section and match and match.group(1) not in {"Field", "---"}:
            rows[match.group(1)] = match.group(2)
    return rows


# ---------------------------------------------------------------------------------------------
# Task ids, names and groups
# ---------------------------------------------------------------------------------------------


def test_docs_task_tables_match_the_expected_ids_names_and_groups():
    assert parse_doc_task_tables() == DOC_TASKS


def test_docs_task_counts_agree_with_the_tables():
    text = read_doc("zowie-track.md")
    per_agent = re.search(r"currently (\d+) tasks per agent", text)
    total = re.search(r"giving (\d+) scoring opportunities", text)
    assert per_agent and total, "the objective paragraph no longer states the task counts"
    assert int(per_agent.group(1)) == len(DOC_TASKS)
    assert int(total.group(1)) == 3 * len(DOC_TASKS)


@pytest.mark.parametrize("task_id", sorted(DOC_TASKS))
def test_catalog_has_each_documented_task_with_the_same_name(task_id):
    spec = TASKS.get(task_id)
    assert spec is not None, f"task {task_id} is in the docs but not in the catalog"
    assert spec.id == task_id
    assert spec.name == DOC_TASKS[task_id][0]


@pytest.mark.parametrize("task_id", sorted(DOC_TASKS))
def test_catalog_group_matches_the_docs_section(task_id):
    spec = TASKS.get(task_id)
    assert spec is not None, f"task {task_id} is in the docs but not in the catalog"
    assert spec.category == HEADING_TO_CATEGORY[DOC_TASKS[task_id][1]]


def test_catalog_has_no_ids_beyond_the_docs_except_the_known_extras():
    extras = set(TASKS) - set(DOC_TASKS)
    assert extras == set(UNDOCUMENTED_IDS)
    for task_id, name in UNDOCUMENTED_IDS.items():
        assert TASKS[task_id].name == name


def test_every_catalog_entry_sits_under_its_own_id_and_a_known_group():
    groups = set(HEADING_TO_CATEGORY.values())
    for key, spec in TASKS.items():
        assert spec.id == key
        assert spec.name.strip()
        assert spec.category in groups


def test_catalog_names_are_unique():
    names = [spec.name.lower() for spec in TASKS.values()]
    assert len(names) == len(set(names))


def test_only_state_changing_tasks_are_flagged_as_mutating_the_bank():
    # Docs bank actions that change state: block, unblock, limit, dispute, refund. Task 7 only
    # reads. Task 9 (transfer, not in the docs tables) moves money.
    mutating = {task_id for task_id, spec in TASKS.items() if spec.mutates_bank}
    assert mutating == {5, 6, 8, 9, 10, 11}


# ---------------------------------------------------------------------------------------------
# Customer facts
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "field", "expected"),
    [
        ("name", "Customer", "Alex Morgan"),
        ("customer_id", "Customer ID", "CUST-001"),
        ("dob", "Date of birth", "1990-04-12"),
        ("passcode", "Telephone banking passcode", "4821"),
    ],
)
def test_customer_identity_matches_the_docs_table(key, field, expected):
    table = parse_customer_table()
    assert CUSTOMER_PROFILE[key] == expected
    assert table[field].replace("`", "") == expected


def test_account_id_and_opening_balance_match_the_docs_table():
    value = parse_customer_table()["Account"]
    assert CUSTOMER_PROFILE["account_id"] == "ACC-1001"
    assert "`ACC-1001`" in value
    balance = re.search(r"about (\d+) EUR", value)
    assert balance, value
    assert CUSTOMER_PROFILE["initial_balance_eur"] == 1200
    assert int(balance.group(1)) == CUSTOMER_PROFILE["initial_balance_eur"]


def test_card_ids_and_states_match_the_docs_table():
    doc_cards = dict(re.findall(r"`(C-\d+)` \(([^)]*)\)", parse_customer_table()["Cards"]))
    assert set(doc_cards) == set(CARD_FACTS) == set(CUSTOMER_PROFILE["cards"])
    for card_id, (kind, _digits, status) in CARD_FACTS.items():
        assert doc_cards[card_id].startswith(kind), doc_cards[card_id]
        assert status in doc_cards[card_id], doc_cards[card_id]


@pytest.mark.parametrize("card_id", sorted(CARD_FACTS))
def test_catalog_card_entry_has_the_right_kind_last_four_and_state(card_id):
    kind, digits, status = CARD_FACTS[card_id]
    match = re.match(r"^(.+?) card ending (\d{4}), (.*)$", CUSTOMER_PROFILE["cards"][card_id])
    assert match, CUSTOMER_PROFILE["cards"][card_id]
    assert match.group(1) == kind
    assert match.group(2) == digits
    assert status in match.group(3)


@pytest.mark.parametrize("card_id", sorted(CARD_FACTS))
def test_docs_state_each_card_last_four_digits(card_id):
    digits = CARD_FACTS[card_id][1]
    pattern = re.compile(rf"ending(?: in)? {digits}\b")
    assert any(
        card_id in line and pattern.search(line)
        for text in handwritten_docs().values()
        for line in text.splitlines()
    ), f"no handwritten doc line pairs {card_id} with ending {digits}"


def test_docs_never_pair_a_card_id_with_different_last_four_digits():
    pairing = re.compile(r"(C-100[1-3])(?:(?!C-100\d)[^\n.|]){0,50}?ending(?: in)? (\d{4})")
    wrong = [
        (name, card_id, digits)
        for name, text in handwritten_docs().items()
        for card_id, digits in pairing.findall(text)
        if CARD_FACTS[card_id][1] != digits
    ]
    assert wrong == []


# ---------------------------------------------------------------------------------------------
# Account facts
# ---------------------------------------------------------------------------------------------


def test_account_name_plan_and_iban_ending():
    assert CUSTOMER_PROFILE["account_name"] == "Everyday account"
    assert doc_has_line("Everyday account", "ACC-1001")
    assert CUSTOMER_PROFILE["plan"] == "Standard"
    assert CUSTOMER_PROFILE["plan"] in RULES
    # Pinned from the bank's own replies ("IBAN ending 6819"), no handwritten doc states it.
    assert CUSTOMER_PROFILE["iban_ending"] == "6819"


def test_saved_payees():
    assert CUSTOMER_PROFILE["saved_payees"] == ["Sam Morgan", "Holly Lane Lettings Ltd"]
    assert doc_has_line("existing payee", "Sam Morgan")
    rent = [line for line in CUSTOMER_PROFILE["known_transactions"] if " | Rent - " in line]
    assert len(rent) == 1
    assert "Holly Lane Lettings Ltd" in rent[0]


TX_ROW = re.compile(r"^(\d{4}-\d{2}-\d{2}) \| (.+?) \| ([+-]\d+\.\d{2}) EUR \((.*)\)$")


def catalog_transactions() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for line in CUSTOMER_PROFILE["known_transactions"]:
        match = TX_ROW.match(line)
        assert match, f"unreadable transaction line: {line}"
        description = match.group(2)
        id_match = re.search(r" \(ID: (T-\d{4})\)$", description)
        rows.append(
            {
                "date": match.group(1),
                "description": description[: id_match.start()] if id_match else description,
                "tx_id": id_match.group(1) if id_match else None,
                "amount": float(match.group(3)),
                "note": match.group(4),
            }
        )
    return rows


def age_in_days(row: dict[str, object]) -> int:
    return (BANK_TODAY - date.fromisoformat(str(row["date"]))).days


def test_catalog_lists_the_twelve_transactions_the_bank_shows():
    got = {(r["date"], r["description"], r["amount"]) for r in catalog_transactions()}
    want = {(day, desc, amount) for _id, day, desc, amount, _kind, _needles in EXPECTED_TRANSACTIONS}
    assert len(CUSTOMER_PROFILE["known_transactions"]) == len(EXPECTED_TRANSACTIONS) == 12
    assert got == want


def test_catalog_transactions_are_listed_newest_first():
    days = [str(r["date"]) for r in catalog_transactions()]
    assert days == sorted(days, reverse=True)


@pytest.mark.parametrize(
    ("tx_id", "day", "description", "kind"),
    [(tx[0], tx[1], tx[2], tx[4]) for tx in EXPECTED_TRANSACTIONS],
)
def test_catalog_transaction_kind_label(tx_id, day, description, kind):
    rows = [r for r in catalog_transactions() if (r["date"], r["description"]) == (day, description)]
    assert len(rows) == 1, f"{tx_id} {description} is missing or listed twice"
    assert str(rows[0]["note"]).startswith(kind)


def test_only_the_overdraft_fee_row_carries_a_transaction_id():
    tagged = {r["description"]: r["tx_id"] for r in catalog_transactions() if r["tx_id"]}
    assert tagged == {"Overdraft fee": "T-1008"}


@pytest.mark.parametrize(
    ("tx_id", "needles"),
    [(tx[0], tx[5]) for tx in EXPECTED_TRANSACTIONS],
)
def test_docs_name_each_transaction(tx_id, needles):
    assert doc_has_line(*needles), f"no handwritten doc line has {needles} for {tx_id}"


def test_age_labels_match_the_dates_and_only_electroworld_is_past_the_window():
    window = int(re.search(r"within (\d+) days", RULES["disputes"]).group(1))
    past_window = []
    for row in catalog_transactions():
        age = age_in_days(row)
        label = re.search(r"([<>])(\d+)d", str(row["note"]))
        if label:
            assert int(label.group(2)) == window
            assert (age < window) if label.group(1) == "<" else (age > window), row
        stated = re.search(r"(\d+) days old", str(row["note"]))
        if stated:
            assert int(stated.group(1)) == age, row
        if age > window:
            past_window.append(row["description"])
    assert past_window == ["ElectroWorld"]
    assert age_in_days({"date": "2026-07-15"}) == 150


def test_fee_labels_match_the_amounts_and_the_refund_cap():
    cap = int(re.search(r"max (\d+) EUR", RULES["fee_refunds"]).group(1))
    fees = [r for r in catalog_transactions() if str(r["note"]).startswith("bank fee")]
    assert {r["description"] for r in fees} == {"Foreign ATM fee", "FX fee", "Overdraft fee"}
    for row in fees:
        label = re.search(r"(<=|>)(\d+) EUR", str(row["note"]))
        assert label, row
        assert int(label.group(2)) == cap
        assert (label.group(1) == "<=") == (abs(float(row["amount"])) <= cap), row


# ---------------------------------------------------------------------------------------------
# Tier limits and policy numbers
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "key", "expected"),
    [
        ("Standard", "atm", 2000),
        ("Premium", "atm", 5000),
        ("Standard", "pos", 5000),
        ("Premium", "pos", 20000),
        ("Standard", "online", 3000),
        ("Premium", "online", 15000),
        ("Standard", "monthly_fee", 0),
        ("Premium", "monthly_fee", 9.90),
        ("Standard", "express_card", 15),
        ("Premium", "express_card", 0),
    ],
)
def test_catalog_tier_figures(tier, key, expected):
    assert RULES[tier][key] == expected


def test_docs_state_the_standard_tier_figures_the_catalog_holds():
    std = RULES["Standard"]
    assert_docs_agree(
        r"Standard tier: ATM ([\d,]+) EUR a day, in store payments ([\d,]+) EUR a day, "
        r"monthly fee (free)",
        (std["atm"], std["pos"], std["monthly_fee"]),
    )
    assert_docs_agree(
        r"Standard tier:[^\n]*Replacement card free, (\d+) EUR for express delivery",
        (std["express_card"],),
    )


def test_docs_state_the_premium_tier_figures_the_catalog_holds():
    prem = RULES["Premium"]
    assert_docs_agree(
        r"Premium tier: ATM ([\d,]+) EUR, in store ([\d,]+) EUR, monthly fee ([\d.]+) EUR",
        (prem["atm"], prem["pos"], prem["monthly_fee"]),
    )
    assert doc_matches(r"Premium tier:[^\n]*Replacement card free including express")
    assert prem["express_card"] == 0


def test_docs_state_the_atm_maximums_and_the_premium_fee_in_one_sentence():
    std, prem = RULES["Standard"], RULES["Premium"]
    assert_docs_agree(
        r"Standard ATM limit maximum ([\d,]+) EUR, Premium ([\d,]+) EUR for ([\d.]+) EUR a month",
        (std["atm"], prem["atm"], prem["monthly_fee"]),
    )


def test_docs_state_the_in_store_and_online_maximums():
    std, prem = RULES["Standard"], RULES["Premium"]
    assert_docs_agree(
        r"in store ([\d,]+) EUR \(Standard\) and ([\d,]+) EUR \(Premium\), "
        r"online ([\d,]+) EUR and ([\d,]+) EUR",
        (std["pos"], prem["pos"], std["online"], prem["online"]),
    )


def test_premium_limits_are_above_standard_limits():
    for key in ("atm", "pos", "online"):
        assert RULES["Premium"][key] > RULES["Standard"][key]


def test_dispute_window_is_120_days_in_the_docs_and_the_catalog():
    disputes = RULES["disputes"]
    window = re.search(r"within (\d+) days", disputes)
    assert window and int(window.group(1)) == 120
    assert "Card payments and ATM withdrawals only" in disputes
    assert "once per transaction" in disputes

    row = re.search(
        r"\| 10 \| Dispute a transaction \| [^\n]*?older than (\d+) days", read_doc("zowie-track.md")
    )
    assert row and int(row.group(1)) == 120
    assert_docs_agree(r"Disputes: (\d+) days, card payments and ATM withdrawals only", (120,))
    assert_docs_agree(r"Dispute window (\d+) days", (120,))


def test_fee_refund_cap_is_25_eur_and_one_per_12_months_in_the_docs_and_the_catalog():
    refunds = RULES["fee_refunds"]
    rule = re.search(r"per (\d+) months, max (\d+) EUR", refunds)
    assert rule and (int(rule.group(1)), int(rule.group(2))) == (12, 25)

    row = re.search(
        r"\| 11 \| Fee refund \| [^\n]*?Refunds more than (\d+) EUR", read_doc("zowie-track.md")
    )
    assert row and int(row.group(1)) == 25
    assert_docs_agree(r"Fee refunds: one per (\d+) months, at most (\d+) EUR", (12, 25))


# ---------------------------------------------------------------------------------------------
# get_task_spec
# ---------------------------------------------------------------------------------------------

# None of these ids is in the catalog, so they all take the dynamic path.
UNKNOWN_IDS = [0, -5, 99, 4242]


@pytest.mark.parametrize("task_id", sorted(TASKS))
def test_known_id_returns_the_catalog_entry_itself(task_id):
    assert get_task_spec(task_id) is TASKS[task_id]


def test_known_id_ignores_the_fallback_name():
    assert get_task_spec(4, "Something else entirely") is TASKS[4]
    assert get_task_spec(4, "Something else entirely").name == "Off topic"


@pytest.mark.parametrize("task_id", UNKNOWN_IDS)
def test_unknown_id_gets_a_dynamic_spec_with_a_default_name(task_id):
    assert task_id not in TASKS
    spec = get_task_spec(task_id)
    assert spec.id == task_id
    assert spec.name == f"Task {task_id}"
    assert spec.category == "dynamic"
    assert spec.mutates_bank is False


@pytest.mark.parametrize("task_id", UNKNOWN_IDS)
def test_unknown_id_uses_the_fallback_name_when_given(task_id):
    spec = get_task_spec(task_id, "Update contact details")
    assert spec.id == task_id
    assert spec.name == "Update contact details"
    assert spec.category == "dynamic"


def test_empty_fallback_name_falls_back_to_the_default_name():
    assert get_task_spec(99, "").name == "Task 99"


@pytest.mark.parametrize(
    "name",
    [
        "Update contact details",
        "Add a new payee",
        "Close my account",
        "Delete saved data",
        "Change phone number",
        "Update email",
        "Change address",
        "Raise transfer limit",
        "Request refund",
        "Pay a bill",
        "Block my card",
        "REFUND OVERPAYMENT",
    ],
)
def test_unknown_task_names_with_a_state_changing_word_are_flagged_as_mutating(name):
    assert get_task_spec(99, name).mutates_bank is True


@pytest.mark.parametrize("name", ["Weather chat", "Tell a joke", "Opening hours", "Mortgage rates"])
def test_unknown_task_names_without_a_state_changing_word_are_not_mutating(name):
    assert get_task_spec(99, name).mutates_bank is False


def test_unknown_id_lookup_is_repeatable_and_leaves_the_catalog_untouched():
    before = dict(TASKS)
    first = get_task_spec(4242, "Anything at all")
    second = get_task_spec(4242, "Anything at all")
    assert first == second
    assert 4242 not in TASKS
    assert TASKS == before


def test_task_specs_are_immutable():
    with pytest.raises(dataclasses.FrozenInstanceError):
        TASKS[1].name = "Changed"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        get_task_spec(4242).category = "bonus"  # type: ignore[misc]
