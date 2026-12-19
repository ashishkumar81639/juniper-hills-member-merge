"""Which source records are the same person?

A wrong merge is worse than a missed one, so records merge by themselves only when every
signal agrees. Anything less goes to a human.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from itertools import combinations

from app.domain import rules
from app.domain.normalize import normalize_name, phone_digits
from app.domain.types import Member, Record

Pair = tuple[str, str]  # record keys, smaller first


class Decision(StrEnum):
    AUTO = "auto"
    REVIEW = "review"
    NONE = "none"


def first_names_compatible(a: str, b: str) -> bool:
    a, b = normalize_name(a), normalize_name(b)
    if a == b:
        return True
    if min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True
    return any(a in group and b in group for group in rules.NICKNAMES)


def compare(a: Member, b: Member) -> tuple[Decision, list[str]]:
    """A missing value is unknown: it never counts as a match and never as a conflict."""
    if a.birth_year != b.birth_year:
        return Decision.NONE, ["birth_year_differs"]
    if a.sex and b.sex and a.sex != b.sex:
        return Decision.NONE, ["sex_differs"]

    same_last = normalize_name(a.last_name) == normalize_name(b.last_name)
    phone_a, phone_b = phone_digits(a.phone), phone_digits(b.phone)
    same_phone = phone_a is not None and phone_a == phone_b
    same_sex = a.sex is not None and a.sex == b.sex
    first_ok = first_names_compatible(a.first_name, b.first_name)

    if same_last and first_ok and same_phone and same_sex:
        return Decision.AUTO, ["all_signals_agree"]
    if same_last and first_ok:
        reason = (
            "sex_missing" if same_phone else "phone_missing" if not (phone_a and phone_b) else "phone_differs"
        )
        return Decision.REVIEW, [reason]
    if same_last and same_phone:
        return Decision.REVIEW, ["first_name_differs"]  # twins, or a nickname we don't know
    if same_phone and first_ok:
        return Decision.REVIEW, ["last_name_differs"]  # marriage, or a typo
    return Decision.NONE, ["not_enough_in_common"]


def block_keys(m: Member) -> tuple[str, str | None]:
    """Only records sharing one of these are compared, instead of everyone with everyone."""
    phone = phone_digits(m.phone)
    return f"{normalize_name(m.last_name)}|{m.birth_year}", f"{phone}|{m.birth_year}" if phone else None


def candidate_pairs(records: Iterable[Record], block_cap: int) -> set[Pair]:
    names, phones = defaultdict(list), defaultdict(list)
    for r in records:
        name_key, phone_key = block_keys(r.current.member)
        names[name_key].append(r.key)
        if phone_key:
            phones[phone_key].append(r.key)
            # Last name + year + phone is needed for an automatic merge, so it is never capped.
            names[f"{name_key}|{phone_key}"].append(r.key)
    pairs: set[Pair] = set()
    for key, block in [*names.items(), *phones.items()]:
        uncapped = key.count("|") > 1
        if uncapped or len(block) <= block_cap:
            pairs.update(combinations(sorted(block), 2))
    return pairs


@dataclass
class Resolution:
    clusters: list[list[str]]  # each sorted, every record in exactly one
    reviews: dict[Pair, list[str]]  # undecided pairs and why


def resolve(records: dict[str, Record], overrides: dict[Pair, str], block_cap: int) -> Resolution:
    """Group records into people. `overrides` are human decisions and always beat the rules."""
    forced = {p for p, d in overrides.items() if d == "force_merge" and p[0] in records and p[1] in records}
    never = {p for p, d in overrides.items() if d == "never_merge"}

    def decide(pair: Pair) -> tuple[Decision, list[str]]:
        return compare(records[pair[0]].current.member, records[pair[1]].current.member)

    auto: set[Pair] = set()
    reviews: dict[Pair, list[str]] = {}
    for pair in candidate_pairs(records.values(), block_cap) - forced - never:
        decision, reasons = decide(pair)
        if decision is Decision.AUTO:
            auto.add(pair)
        elif decision is Decision.REVIEW:
            reviews[pair] = reasons

    clusters = []
    for group in _connected(records, auto | forced):
        bad = [p for p in combinations(group, 2) if p not in auto and p not in forced]
        if not bad:
            clusters.append(group)
            continue
        # "Jon" matches both Jonathan and Jonas, but those two don't match each other. Don't
        # guess: keep only what a human confirmed, and ask about the rest.
        for part in _connected(group, {p for p in forced if p[0] in group}):
            contradiction = any(p in never for p in combinations(part, 2))
            clusters.extend([[key] for key in part] if contradiction else [part])
        for pair in combinations(group, 2):
            if pair not in forced and pair not in never:
                reviews.setdefault(pair, ["group_conflict"])

    together = {p for c in clusters for p in combinations(c, 2)}
    return Resolution(sorted(clusters), {p: r for p, r in reviews.items() if p not in together})


def _connected(keys: Iterable[str], edges: set[Pair]) -> list[list[str]]:
    """Union-find: groups of keys linked directly or through others."""
    parent = {k: k for k in keys}

    def root(k: str) -> str:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for a, b in edges:
        parent[root(a)] = root(b)
    groups = defaultdict(list)
    for k in sorted(parent):
        groups[root(k)].append(k)
    return list(groups.values())
