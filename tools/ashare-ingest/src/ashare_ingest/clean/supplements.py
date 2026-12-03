"""Auditable corporate-action supplements (Issue #48 follow-up).

Supplements are maintainer-controlled JSON files under
``<data-root>/supplements/<safe-asset-id>.json``. They are the ONLY channel
through which (a) corporate actions missing from the primary source or
(b) exchange reference-price bases differing from nominal cash may enter the
pipeline. Every entry must carry released authorization metadata and at least
one evidence file whose sha256 is verified against the archived raw file.

No symbol-specific logic lives here: the same rules apply to every asset.
The frozen adjustment formula is untouched — a differentiated-dividend
reference only changes the cash basis used by the preclose sentinel check,
never the factor chain (see issue #48 and the data cleaning plan).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..raw.archive import sha256_file
from .corporate_actions import CashDividendAction, CorporateAction
from .sessions import QualityIssue, quantize_price

KIND_MISSING_ACTION = "missing-action"
KIND_DIFFERENTIATED_REFERENCE = "differentiated-dividend-reference"
KNOWN_KINDS = {KIND_MISSING_ACTION, KIND_DIFFERENTIATED_REFERENCE}

STATUS_RELEASED = "released"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Announcements state the virtual per-share cash rounded to 4 decimals; the
# loader recomputes the exact value from the stated share counts and accepts
# the stated value only within half of its last digit.
_STATED_VIRTUAL_TOLERANCE = Decimal("0.00005")


class SupplementError(ValueError):
    """Raised when a supplement file fails validation; caught by the CLI and
    recorded as a blocking quality issue (the stock is BLOCKED, never crashed)."""


@dataclass(frozen=True)
class Evidence:
    file: str  # path relative to the data root
    sha256: str
    url: str
    captured_at: str
    note: str | None = None


@dataclass(frozen=True)
class SupplementEntry:
    kind: str
    ex_date: str
    reason: str
    evidence: tuple[Evidence, ...]
    authorization_reference: str
    # KIND_MISSING_ACTION payload:
    action: CashDividendAction | None
    # KIND_DIFFERENTIATED_REFERENCE payload:
    nominal_cash_per_share: Decimal | None
    participating_shares: int | None
    total_shares: int | None
    stated_virtual_cash_per_share: Decimal | None
    virtual_cash_per_share: Decimal | None  # exact recomputed value


@dataclass(frozen=True)
class SupplementPack:
    asset_id: str
    source_file: str  # path relative to the data root
    source_sha256: str
    entries: tuple[SupplementEntry, ...]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SupplementError(message)


def _require_date(value: object, field: str) -> str:
    _require(isinstance(value, str) and _DATE_RE.match(value), f"{field} must be YYYY-MM-DD, got {value!r}")
    return value  # type: ignore[return-value]


def _parse_positive_decimal(value: object, field: str) -> Decimal:
    _require(isinstance(value, str), f"{field} must be a decimal string, got {value!r}")
    try:
        parsed = Decimal(value)  # type: ignore[arg-type]
    except InvalidOperation:
        raise SupplementError(f"{field} is not a decimal: {value!r}") from None
    _require(parsed > 0, f"{field} must be positive, got {value!r}")
    return parsed


def _load_entry(raw: object, data_root: Path) -> SupplementEntry:
    _require(isinstance(raw, dict), "supplement entry must be an object")
    entry = raw  # type: ignore[assignment]

    kind = entry.get("kind")
    _require(kind in KNOWN_KINDS, f"unknown supplement kind {kind!r}")
    ex_date = _require_date(entry.get("exDate"), "exDate")

    reason = entry.get("reason")
    _require(isinstance(reason, str) and reason.strip(), "reason must be a non-empty string")

    evidence_raw = entry.get("evidence")
    _require(isinstance(evidence_raw, list) and evidence_raw, "evidence must be a non-empty list")
    evidence: list[Evidence] = []
    for item in evidence_raw:
        _require(isinstance(item, dict), "evidence item must be an object")
        file = item.get("file")
        digest = item.get("sha256")
        url = item.get("url")
        captured_at = item.get("capturedAt")
        _require(isinstance(file, str) and file, "evidence.file must be a non-empty string")
        _require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest),
                 f"evidence.sha256 must be 64 lowercase hex, got {digest!r}")
        _require(isinstance(url, str) and url.startswith(("http://", "https://")),
                 f"evidence.url must be http(s), got {url!r}")
        _require(isinstance(captured_at, str) and captured_at, "evidence.capturedAt must be non-empty")
        note = item.get("note")
        _require(note is None or isinstance(note, str), "evidence.note must be a string when present")
        target = data_root / file
        _require(target.is_file(), f"evidence file missing: {file}")
        actual = sha256_file(target)
        _require(actual == digest, f"evidence hash mismatch: {file} ({actual} != {digest})")
        evidence.append(Evidence(file=file, sha256=digest, url=url, captured_at=captured_at, note=note))

    authorization = entry.get("authorization")
    _require(isinstance(authorization, dict), "authorization must be an object")
    reference = authorization.get("reference")
    _require(isinstance(reference, str) and reference.strip(),
             "authorization.reference must be a non-empty string")
    status = authorization.get("status")
    _require(status == STATUS_RELEASED,
             f"authorization.status must be {STATUS_RELEASED!r}, got {status!r}; "
             "pending entries must not enter the pipeline")

    action: CashDividendAction | None = None
    nominal: Decimal | None = None
    participating: int | None = None
    total: int | None = None
    stated_virtual: Decimal | None = None
    virtual: Decimal | None = None

    if kind == KIND_MISSING_ACTION:
        payload = entry.get("action")
        _require(isinstance(payload, dict), "missing-action entry requires an action object")
        _require(payload.get("type") == "cashDividend",
                 "only cashDividend supplements are supported (bonus issues must come from the primary source)")
        action_ex = _require_date(payload.get("exDate"), "action.exDate")
        _require(action_ex == ex_date, "action.exDate must equal the entry exDate")
        cash = _parse_positive_decimal(payload.get("cashPerShare"), "action.cashPerShare")
        try:
            cash_per_share = quantize_price(str(cash))
        except ValueError as error:
            raise SupplementError(f"action.cashPerShare not representable at scale 6: {error}") from None
        action = CashDividendAction(
            type="cashDividend",
            record_date=_require_date(payload.get("recordDate"), "action.recordDate"),
            ex_date=action_ex,
            pay_date=_require_date(payload.get("payDate"), "action.payDate"),
            cash_per_share=cash_per_share,
        )
    else:
        nominal = _parse_positive_decimal(entry.get("nominalCashPerShare"), "nominalCashPerShare")
        participating_raw, total_raw = entry.get("participatingShares"), entry.get("totalShares")
        _require(isinstance(participating_raw, int) and not isinstance(participating_raw, bool)
                 and participating_raw > 0,
                 f"participatingShares must be a positive integer, got {participating_raw!r}")
        _require(isinstance(total_raw, int) and not isinstance(total_raw, bool) and total_raw > 0,
                 f"totalShares must be a positive integer, got {total_raw!r}")
        participating, total = participating_raw, total_raw
        _require(participating < total, "participatingShares must be smaller than totalShares")
        stated_virtual = _parse_positive_decimal(
            entry.get("statedVirtualCashPerShare"), "statedVirtualCashPerShare",
        )
        virtual = Decimal(participating) * nominal / Decimal(total)
        _require(abs(virtual - stated_virtual) <= _STATED_VIRTUAL_TOLERANCE,
                 f"recomputed virtual cash {virtual} disagrees with stated {stated_virtual}")

    return SupplementEntry(
        kind=kind, ex_date=ex_date, reason=reason.strip(),
        evidence=tuple(evidence), authorization_reference=reference.strip(),
        action=action, nominal_cash_per_share=nominal,
        participating_shares=participating, total_shares=total,
        stated_virtual_cash_per_share=stated_virtual, virtual_cash_per_share=virtual,
    )


def load_supplement_pack(path: Path, data_root: Path) -> SupplementPack:
    """Load and fully validate one supplement file; raises SupplementError."""
    _require(path.is_file(), f"supplement file missing: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise SupplementError(f"supplement file is not valid JSON: {error}") from error
    _require(isinstance(payload, dict), "supplement file must contain an object")
    _require(payload.get("version") == 1, f"unsupported supplement version {payload.get('version')!r}")
    asset_id = payload.get("assetId")
    _require(isinstance(asset_id, str) and asset_id, "assetId must be a non-empty string")
    entries_raw = payload.get("entries")
    _require(isinstance(entries_raw, list) and entries_raw, "entries must be a non-empty list")
    entries = tuple(_load_entry(item, data_root) for item in entries_raw)
    ex_dates = [entry.ex_date for entry in entries]
    _require(len(set(ex_dates)) == len(ex_dates), f"duplicate exDate entries: {sorted(ex_dates)}")
    try:
        source_file = str(path.relative_to(data_root)).replace("\\", "/")
    except ValueError:
        source_file = str(path)
    return SupplementPack(
        asset_id=asset_id, source_file=source_file,
        source_sha256=sha256_file(path), entries=entries,
    )


def apply_supplements(
    actions: list[CorporateAction],
    pack: SupplementPack,
    *,
    range_start: str,
    range_end: str,
    session_dates: set[str],
) -> tuple[list[CorporateAction], dict[str, Decimal], list[QualityIssue], list[str]]:
    """Merge a validated pack into the primary corporate actions.

    Returns (merged actions, reference cash bases per ex-date, issues,
    supplemented ex-dates). The factor chain keeps using nominal pre-tax cash
    (adjustment-formula@1); reference bases only feed the preclose sentinel.
    """
    merged = list(actions)
    reference_bases: dict[str, Decimal] = {}
    issues: list[QualityIssue] = []
    supplemented: list[str] = []
    by_ex_date: dict[str, list[CorporateAction]] = {}
    for action in actions:
        by_ex_date.setdefault(action.ex_date, []).append(action)

    for entry in pack.entries:
        if not (range_start <= entry.ex_date <= range_end):
            issues.append(QualityIssue(
                "SUPPLEMENT_OUT_OF_RANGE", True,
                f"supplement for ex-date {entry.ex_date} lies outside [{range_start}, {range_end}]",
            ))
            continue
        if entry.ex_date not in session_dates:
            issues.append(QualityIssue(
                "EXDATE_NOT_A_SESSION", True,
                f"supplemented ex-date {entry.ex_date} is not a calendar session date in the frozen range",
            ))
            continue
        primary = by_ex_date.get(entry.ex_date, [])

        if entry.kind == KIND_MISSING_ACTION:
            if primary:
                issues.append(QualityIssue(
                    "SUPPLEMENT_CONFLICTS_PRIMARY", True,
                    f"primary source already carries {len(primary)} action(s) on {entry.ex_date}; "
                    "remove the obsolete supplement instead of duplicating",
                ))
                continue
            assert entry.action is not None
            merged.append(entry.action)
            supplemented.append(entry.ex_date)
        else:
            primary_cash = [a for a in primary if isinstance(a, CashDividendAction)]
            if len(primary_cash) != 1:
                issues.append(QualityIssue(
                    "SUPPLEMENT_MISMATCH_PRIMARY", True,
                    f"differentiated-dividend reference on {entry.ex_date} requires exactly one "
                    f"primary cashDividend action, found {len(primary_cash)}",
                ))
                continue
            if Decimal(primary_cash[0].cash_per_share) != entry.nominal_cash_per_share:
                issues.append(QualityIssue(
                    "SUPPLEMENT_MISMATCH_PRIMARY", True,
                    f"differentiated-dividend reference on {entry.ex_date} states nominal "
                    f"{entry.nominal_cash_per_share} but the primary source carries "
                    f"{primary_cash[0].cash_per_share}",
                ))
                continue
            assert entry.virtual_cash_per_share is not None
            reference_bases[entry.ex_date] = entry.virtual_cash_per_share
            supplemented.append(entry.ex_date)

    if supplemented and not any(issue.blocking for issue in issues):
        descriptor = ", ".join(
            f"{entry.ex_date}({entry.kind})" for entry in pack.entries if entry.ex_date in supplemented
        )
        issues.append(QualityIssue(
            "SUPPLEMENTED_CORPORATE_ACTIONS", False,
            f"corporate-action data supplemented with released maintainer-controlled entries: "
            f"{descriptor}; evidence and authorization recorded in the import manifest",
        ))

    merged.sort(key=lambda item: (item.ex_date, item.type))
    return merged, reference_bases, issues, sorted(supplemented)


def supplement_manifest_record(pack: SupplementPack) -> dict:
    """Provenance record embedded into the import manifest."""
    return {
        "file": pack.source_file,
        "sha256": pack.source_sha256,
        "assetId": pack.asset_id,
        "entries": [
            {
                "kind": entry.kind,
                "exDate": entry.ex_date,
                "reason": entry.reason,
                "authorizationReference": entry.authorization_reference,
                "evidence": [
                    {k: v for k, v in {
                        "file": ev.file, "sha256": ev.sha256, "url": ev.url,
                        "capturedAt": ev.captured_at, "note": ev.note,
                    }.items() if v is not None}
                    for ev in entry.evidence
                ],
            }
            for entry in pack.entries
        ],
    }
