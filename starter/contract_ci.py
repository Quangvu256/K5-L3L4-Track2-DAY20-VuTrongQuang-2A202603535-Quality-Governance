from typing import Literal

from lib.contracts import (contract_columns, contract_primary_key, enum, fixture_valid, logical_type,
                           migration_matches, valid_contract, version)
from lib.types import Approval, Change, CiResult, Contract, Migration, Ownership


def classify_changes(base: Contract, proposed: Contract) -> list[Change]:
    old, new = contract_columns(base), contract_columns(proposed)
    changes = []

    for field in sorted(old.keys() - new.keys()):
        changes.append(Change(field, "REMOVE", "BREAKING", old[field]))

    for field in sorted(new.keys() - old.keys()):
        classification = "BREAKING" if new[field].get("required") else "COMPATIBLE"
        changes.append(Change(field, "ADD", classification, after=new[field]))

    for field in sorted(old.keys() & new.keys()):
        t_old, t_new = logical_type(old[field]), logical_type(new[field])
        if t_old != t_new:
            classification = "COMPATIBLE" if t_old == "int" and t_new == "bigint" else "BREAKING"
            changes.append(Change(field, "TYPE", classification, t_old, t_new))

        r_old, r_new = bool(old[field].get("required")), bool(new[field].get("required"))
        if r_old != r_new:
            classification = "BREAKING" if r_new else "COMPATIBLE"
            changes.append(Change(field, "REQUIRED", classification, r_old, r_new))

        e_old, e_new = enum(old[field]), enum(new[field])
        if e_old != e_new:
            if e_old is None:
                classification = "BREAKING"
            elif e_new is None:
                classification = "COMPATIBLE"
            else:
                classification = "COMPATIBLE" if set(e_old) <= set(e_new) else "BREAKING"
            changes.append(Change(field, "ENUM", classification, e_old, e_new))

        c_old, c_new = old[field].get("classification"), new[field].get("classification")
        if c_old != c_new:
            changes.append(Change(field, "CLASSIFICATION", "COMPATIBLE", c_old, c_new))

        d_old, d_new = old[field].get("description"), new[field].get("description")
        if d_old != d_new:
            changes.append(Change(field, "DESCRIPTION", "COMPATIBLE", d_old, d_new))

    pk_old, pk_new = contract_primary_key(base), contract_primary_key(proposed)
    if pk_old != pk_new:
        changes.append(Change("primary_key", "PRIMARY_KEY", "BREAKING", pk_old, pk_new))

    return changes


def required_bump(changes: list[Change]) -> Literal["major", "minor", "patch"]:
    if any(c.classification == "BREAKING" for c in changes):
        return "major"
    if any(c.kind in ("ADD", "TYPE", "REQUIRED", "ENUM", "CLASSIFICATION") for c in changes):
        return "minor"
    return "patch"


def contract_gate(base: Contract, proposed: Contract, migration: Migration | None,
                  trusted_approvals: list[Approval], ownership: Ownership,
                  rows: list[dict[str, object]]) -> CiResult:
    if (not valid_contract(base) or not valid_contract(proposed)
            or base.document["id"] != proposed.document["id"]):
        return CiResult("BLOCK", "INVALID_CONTRACT")

    changes = classify_changes(base, proposed)
    bump = required_bump(changes)
    v_old, v_new = version(base), version(proposed)

    if bump == "major" and v_new[0] <= v_old[0]:
        return CiResult("BLOCK", "BREAKING_REQUIRES_MAJOR", "SKIPPED", changes)

    if v_new <= v_old or (bump == "minor" and v_new[0] == v_old[0] and v_new[1] <= v_old[1]):
        return CiResult("BLOCK", "VERSION_BUMP_TOO_SMALL", "SKIPPED", changes)

    major_bumped = v_new[0] > v_old[0]
    if major_bumped:
        approved = {
            a.consumer_id
            for a in trusted_approvals
            if a.to_version == proposed.document["version"] and a.candidate_sha256 == proposed.sha256
        }
        if not ownership.required_consumers <= approved:
            return CiResult("BLOCK", "MISSING_CONSUMER_APPROVAL", "SKIPPED", changes)
        if migration is None or not migration_matches(base,proposed,migration):
            return CiResult("BLOCK", "MIGRATION_MISMATCH", "SKIPPED", changes)

    ok = bool(rows) and fixture_valid(proposed, rows, migration if major_bumped else None)
    if not ok:
        return CiResult("BLOCK", "FIXTURE_FAILED", "FAIL", changes)

    reason = "MIGRATION_VERIFIED" if major_bumped else "COMPATIBLE_CHANGE"
    return CiResult("PASS", reason, "PASS", changes)