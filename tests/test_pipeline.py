"""End-to-end checks on the real data room: run `pytest -q` after unzipping data into data/Avonbrook."""
import pytest

from avon import analysis, db
from avon.config import DATA_DIR
from avon.pipeline import build

pytestmark = pytest.mark.skipif(not DATA_DIR.exists(), reason="data room not present")


@pytest.fixture(scope="module")
def con():
    build(verbose=False)
    with db.connect() as c:
        yield c


def flag_keys(con):
    return {r["key"] for r in con.execute("SELECT key FROM flags")}


def test_sensitive_and_junk_are_excluded(con):
    st = {r["id"].rsplit("/", 1)[-1]: r["status"] for r in con.execute("SELECT id, status FROM documents")}
    assert st["HR_export_contacts_DO_NOT_SHARE.xlsx"] == "sensitive"
    assert st["Fantasy_Hockey_Pool_2025-26.xlsx"] == "junk"
    assert st["Fiche_technique_6061-T6_rev2025.pdf"] == "superseded"


def test_gusset_origin_is_not_accepted_from_a_stamp(con):
    o = analysis.input_origin(con, "PC-GUS-G14")
    assert o["status"] == "unknown"
    assert "origin-conflict:PC-GUS-G14" in flag_keys(con)


def test_taiwan_inputs_are_non_originating(con):
    assert analysis.input_origin(con, "PC-CLV-KIT")["status"] == "non_originating"


def test_rvc_is_a_range(con):
    lo, hi = analysis.cusma_analysis(con, "AMB-240")["rvc_tv"]
    assert lo < hi


def test_known_traps_are_flagged(con):
    keys = flag_keys(con)
    for k in ("hs:AMB-240", "substitute:BAY-M12K", "erp-bom:AMB-220", "iso:Alumarel", "dpp:mass",
              "dpp:al_origin", "claim:north-american", "origin:RM-SS-SH304", "cert-expiry:PC-BUSH-4140:AMB-220"):
        assert k in keys, k


def test_passport_uses_lot_level_data(con):
    d = analysis.dpp(con)
    lots = {l["lot"]: l for l in d["lots"]}
    assert lots["26-0611"]["recycled"] == "0"
    assert "Émirats" in lots["26-0611"]["cast"]
