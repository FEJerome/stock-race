"""Supplement pack loading/merging tests (Issue #48 follow-up).

Covers: loader validation (positive + negative), evidence hash verification,
the released-status gate, merge rules (missing-action, differentiated
dividend reference), and the preclose sentinel's virtual-cash basis. All
fixtures are hand-authored miniatures; no real market data.
"""

from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from ashare_ingest.clean.corporate_actions import CashDividendAction
from ashare_ingest.clean.reconcile import reconcile_preclose
from ashare_ingest.clean.sessions import Bar, Session
from ashare_ingest.clean.supplements import (
    KIND_DIFFERENTIATED_REFERENCE,
    KIND_MISSING_ACTION,
    SupplementError,
    apply_supplements,
    load_supplement_pack,
)
from ashare_ingest.raw.archive import sha256_file

FIXTURE_EVIDENCE = Path(__file__).parent / "fixtures" / "supplements" / "evidence-note.txt"
EVIDENCE_REL = "raw/evidence-run/evidence/note/evidence-note.txt"
ASSET_ID = "stock:cn-a.sh.600519"
SESSION_DATES = {"2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"}


def _write_evidence(tmp_path: Path) -> tuple[Path, dict]:
    """Copy the miniature evidence file into a data-root; return its record."""
    data_root = tmp_path / "v3-data"
    target = data_root / EVIDENCE_REL
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(FIXTURE_EVIDENCE, target)
    evidence = {
        "file": EVIDENCE_REL,
        "sha256": sha256_file(target),
        "url": "https://example.invalid/announcement.pdf",
        "capturedAt": "2024-03-08T00:00:00Z",
    }
    return data_root, evidence


def _write_pack(data_root: Path, entries: list[dict]) -> Path:
    supplements_dir = data_root / "supplements"
    supplements_dir.mkdir(parents=True, exist_ok=True)
    pack_path = supplements_dir / "stock_cn-a.sh.600519.json"
    pack_path.write_text(
        json.dumps({"version": 1, "assetId": ASSET_ID, "entries": entries},
                   ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    return pack_path


def _authorization(**overrides) -> dict:
    base = {
        "reference": "issue #48; data cleaning plan; written evidence review 2024-03-08",
        "status": "released",
    }
    base.update(overrides)
    return base


def _missing_action_entry(evidence: dict, **overrides) -> dict:
    base = {
        "kind": KIND_MISSING_ACTION,
        "exDate": "2024-03-06",
        "reason": "primary source dividend table omits this special dividend; "
                  "secondary source and the exchange preclose arithmetic corroborate it",
        "action": {
            "type": "cashDividend",
            "recordDate": "2024-03-05",
            "exDate": "2024-03-06",
            "payDate": "2024-03-06",
            "cashPerShare": "0.125",
        },
        "evidence": [evidence],
        "authorization": _authorization(),
    }
    base.update(overrides)
    return base


def _differentiated_entry(evidence: dict, **overrides) -> dict:
    base = {
        "kind": KIND_DIFFERENTIATED_REFERENCE,
        "exDate": "2024-03-07",
        "reason": "repurchase-account shares do not participate; the exchange reference "
                  "price uses the virtual per-share cash stated in the implementation announcement",
        "nominalCashPerShare": "0.93",
        "participatingShares": 10660065083,
        "totalShares": 10762657695,
        "statedVirtualCashPerShare": "0.9211",
        "evidence": [evidence],
        "authorization": _authorization(),
    }
    base.update(overrides)
    return base


# --- loader: positive -------------------------------------------------------


def test_loads_valid_pack_both_kinds(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entries = [_missing_action_entry(evidence), _differentiated_entry(evidence)]
    pack = load_supplement_pack(_write_pack(data_root, entries), data_root)
    assert pack.asset_id == ASSET_ID
    assert len(pack.entries) == 2
    missing = pack.entries[0]
    assert missing.action is not None
    assert missing.action.cash_per_share == "0.125000"
    diff = pack.entries[1]
    assert diff.virtual_cash_per_share is not None
    expected = Decimal(10660065083) * Decimal("0.93") / Decimal(10762657695)
    assert diff.virtual_cash_per_share == expected


# --- loader: negative -------------------------------------------------------


def test_pending_status_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _missing_action_entry(evidence)
    entry["authorization"] = _authorization(status="pending-review")
    with pytest.raises(SupplementError, match="released"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


def test_missing_authorization_reference_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _missing_action_entry(evidence)
    entry["authorization"] = {"reference": "", "status": "released"}
    with pytest.raises(SupplementError, match="authorization.reference"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


def test_bad_evidence_hash_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _missing_action_entry(evidence)
    entry["evidence"] = [dict(evidence, sha256="0" * 64)]
    with pytest.raises(SupplementError, match="hash mismatch"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


def test_missing_evidence_file_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _missing_action_entry(evidence)
    (data_root / EVIDENCE_REL).unlink()
    with pytest.raises(SupplementError, match="evidence file missing"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


def test_unknown_kind_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _missing_action_entry(evidence, kind="price-override")
    with pytest.raises(SupplementError, match="unknown supplement kind"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


def test_unsupported_version_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    pack_path = _write_pack(data_root, [_missing_action_entry(evidence)])
    payload = json.loads(pack_path.read_text(encoding="utf-8"))
    payload["version"] = 2
    pack_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(SupplementError, match="version"):
        load_supplement_pack(pack_path, data_root)


def test_stated_virtual_beyond_rounding_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _differentiated_entry(evidence, statedVirtualCashPerShare="0.95")
    with pytest.raises(SupplementError, match="disagrees with stated"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


def test_participating_not_smaller_than_total_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _differentiated_entry(evidence, participatingShares=10762657695)
    with pytest.raises(SupplementError, match="smaller than totalShares"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


def test_bonus_action_supplement_rejected(tmp_path):
    data_root, evidence = _write_evidence(tmp_path)
    entry = _missing_action_entry(evidence)
    entry["action"] = dict(entry["action"], type="bonusIssue")
    with pytest.raises(SupplementError, match="cashDividend"):
        load_supplement_pack(_write_pack(data_root, [entry]), data_root)


# --- merge ------------------------------------------------------------------


def _load_pack(tmp_path: Path, entries: list[dict]):
    data_root, evidence = _write_evidence(tmp_path)
    built = []
    for entry in entries:
        built.append(entry(evidence) if callable(entry) else entry)
    return load_supplement_pack(_write_pack(data_root, built), data_root)


def test_missing_action_merges_and_marks_issue(tmp_path):
    pack = _load_pack(tmp_path, [_missing_action_entry])
    primary = [CashDividendAction("cashDividend", "2024-03-06", "2024-03-07", "2024-03-07", "0.500000")]
    merged, bases, issues, supplemented = apply_supplements(
        primary, pack, range_start="2024-03-04", range_end="2024-03-08", session_dates=SESSION_DATES,
    )
    assert [a.ex_date for a in merged] == ["2024-03-06", "2024-03-07"]
    assert bases == {}
    assert supplemented == ["2024-03-06"]
    notes = [i for i in issues if i.code == "SUPPLEMENTED_CORPORATE_ACTIONS"]
    assert len(notes) == 1 and notes[0].blocking is False


def test_missing_action_conflicting_primary_blocks(tmp_path):
    pack = _load_pack(tmp_path, [_missing_action_entry])
    primary = [CashDividendAction("cashDividend", "2024-03-05", "2024-03-06", "2024-03-06", "0.125000")]
    merged, _bases, issues, supplemented = apply_supplements(
        primary, pack, range_start="2024-03-04", range_end="2024-03-08", session_dates=SESSION_DATES,
    )
    assert merged == primary  # unchanged
    assert supplemented == []
    assert any(i.blocking and i.code == "SUPPLEMENT_CONFLICTS_PRIMARY" for i in issues)


def test_differentiated_reference_sets_basis(tmp_path):
    pack = _load_pack(tmp_path, [_differentiated_entry])
    primary = [CashDividendAction("cashDividend", "2024-03-06", "2024-03-07", "2024-03-07", "0.930000")]
    merged, bases, issues, supplemented = apply_supplements(
        primary, pack, range_start="2024-03-04", range_end="2024-03-08", session_dates=SESSION_DATES,
    )
    assert merged == primary  # reference entries never alter the action list
    assert set(bases) == {"2024-03-07"}
    expected = Decimal(10660065083) * Decimal("0.93") / Decimal(10762657695)
    assert bases["2024-03-07"] == expected
    assert supplemented == ["2024-03-07"]
    assert any(i.code == "SUPPLEMENTED_CORPORATE_ACTIONS" and not i.blocking for i in issues)


def test_differentiated_reference_without_primary_blocks(tmp_path):
    pack = _load_pack(tmp_path, [_differentiated_entry])
    _merged, bases, issues, _supplemented = apply_supplements(
        [], pack, range_start="2024-03-04", range_end="2024-03-08", session_dates=SESSION_DATES,
    )
    assert bases == {}
    assert any(i.blocking and i.code == "SUPPLEMENT_MISMATCH_PRIMARY" for i in issues)


def test_differentiated_reference_nominal_mismatch_blocks(tmp_path):
    pack = _load_pack(tmp_path, [_differentiated_entry])
    primary = [CashDividendAction("cashDividend", "2024-03-06", "2024-03-07", "2024-03-07", "0.500000")]
    _merged, bases, issues, _supplemented = apply_supplements(
        primary, pack, range_start="2024-03-04", range_end="2024-03-08", session_dates=SESSION_DATES,
    )
    assert bases == {}
    assert any(i.blocking and i.code == "SUPPLEMENT_MISMATCH_PRIMARY" for i in issues)


def test_out_of_range_supplement_blocks(tmp_path):
    pack = _load_pack(tmp_path, [_missing_action_entry])
    _merged, _bases, issues, _sup = apply_supplements(
        [], pack, range_start="2024-04-01", range_end="2024-04-30", session_dates=SESSION_DATES,
    )
    assert any(i.blocking and i.code == "SUPPLEMENT_OUT_OF_RANGE" for i in issues)


def test_non_session_exdate_blocks(tmp_path):
    pack = _load_pack(tmp_path, [_missing_action_entry])
    _merged, _bases, issues, _sup = apply_supplements(
        [], pack, range_start="2024-03-04", range_end="2024-03-08",
        session_dates=SESSION_DATES - {"2024-03-06"},
    )
    assert any(i.blocking and i.code == "EXDATE_NOT_A_SESSION" for i in issues)


# --- preclose sentinel with virtual basis ------------------------------------


def _pingan_like_sessions() -> list[Session]:
    def bar(date: str, close: str) -> Bar:
        return Bar(date=date, open=close, high=close, low=close, close=close, volume="1")

    return [
        Session("2024-10-17", "trading", bar("2024-10-17", "57.000000")),
        Session("2024-10-18", "trading", bar("2024-10-18", "57.180000")),
    ]


def _pingan_like_rows() -> list[dict[str, str]]:
    return [
        {"date": "2024-10-17", "preclose": "57.38", "tradestatus": "1"},
        {"date": "2024-10-18", "preclose": "56.08", "tradestatus": "1"},
    ]


def test_preclose_nominal_basis_breaches_but_virtual_passes():
    action = CashDividendAction("cashDividend", "2024-10-17", "2024-10-18", "2024-10-18", "0.930000")
    sessions, rows = _pingan_like_sessions(), _pingan_like_rows()

    nominal = reconcile_preclose(rows, [action], sessions)
    assert not nominal.passed  # 57.00 - 0.93 = 56.07 vs preclose 56.08 -> breach

    virtual = Decimal(10660065083) * Decimal("0.93") / Decimal(10762657695)
    with_basis = reconcile_preclose(rows, [action], sessions, {"2024-10-18": virtual})
    assert with_basis.passed, with_basis.detail
    assert "virtual=" in with_basis.detail


def test_preclose_without_reference_bases_unchanged():
    action = CashDividendAction("cashDividend", "2024-10-17", "2024-10-18", "2024-10-18", "0.930000")
    sessions, rows = _pingan_like_sessions(), _pingan_like_rows()
    assert reconcile_preclose(rows, [action], sessions).detail == reconcile_preclose(
        rows, [action], sessions, None,
    ).detail
