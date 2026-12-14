"""Sites record their own trainings; the SHE team verifies them or sends them back with what to fix."""
from sqlalchemy import create_engine, text

from database import SessionLocal
from models.audit_log import AuditLog
from models.notification import Notification
from services.migrations import ensure_new_columns

PDF = b"%PDF-1.4\n%%EOF\n"
DOC = {"file": ("register.pdf", PDF, "application/pdf")}
FORM = {"site_id": "1", "date": "2026-09-08", "training_module": "Site induction", "trainer_name": "Manager",
        "personnel": "New attendants: Tariro, Kuda", "trained_employees": "2", "type": "Induction"}


def _record(client, headers, **extra):
    return client.post("/trainings/record", data={**FORM, **extra}, files=DOC, headers=headers)


def _notes(kind, resource_id):
    db = SessionLocal()
    try:
        return db.query(Notification).filter(Notification.kind == kind, Notification.resource_id == resource_id).all()
    finally:
        db.close()


def _actions(action, resource_id):
    db = SessionLocal()
    try:
        return db.query(AuditLog).filter(AuditLog.action == action, AuditLog.resource_id == resource_id).count()
    finally:
        db.close()


def test_a_site_manager_records_their_own_sites_training_for_the_she_team_to_verify(client, auth):
    assert _record(client, auth["mgr"], site_id="2").status_code == 403                  # not another site
    assert client.post("/trainings/record", data={**FORM, "site_id": ["1", "2"], "trained_employees": ["2", "3"]},
                       files=DOC, headers=auth["mgr"]).status_code == 403                # nor a joint training
    r = _record(client, auth["mgr"])
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["status"] == "submitted" and t["recorded_by_site"] and t["recorded_by_name"] == "Manager"
    assert t["verified_at"] is None and t["verified_by_name"] is None
    assert _actions("SUBMIT_TRAINING", t["id"]) == 1
    told = {n.user_id for n in _notes("training_submitted", t["id"])}
    assert {1, 2, 4} <= told and 3 not in told                     # the SHE team and admins, not the manager
    # the SHE team sees it waiting, labelled as recorded by the site
    row = next(x for x in client.get("/trainings/", headers=auth["she"]).json() if x["id"] == t["id"])
    assert row["status"] == "submitted" and row["recorded_by_site"]


def test_the_she_team_verifies_a_site_training(client, auth):
    t = _record(client, auth["mgr"], training_module="Forecourt fire drill").json()
    assert client.post(f"/trainings/{t['id']}/review", json={"decision": "verify"},
                       headers=auth["mgr"]).status_code == 403                            # a site can't verify its own
    r = client.post(f"/trainings/{t['id']}/review", json={"decision": "verify"}, headers=auth["she"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "verified" and r.json()["verified_by_name"] == "she@x.com" and r.json()["verified_at"]
    again = client.post(f"/trainings/{t['id']}/review", json={"decision": "verify"}, headers=auth["she"])
    assert again.status_code == 409
    assert [n.user_id for n in _notes("training_reviewed", t["id"])] == [3]                # the manager is told
    assert _actions("VERIFY_TRAINING", t["id"]) == 1


def test_a_training_sent_back_is_fixed_and_resent_by_the_site(client, auth):
    t = _record(client, auth["mgr"], training_module="Spill kit use").json()
    no_note = client.post(f"/trainings/{t['id']}/review", json={"decision": "return", "note": " "}, headers=auth["she"])
    assert no_note.status_code == 422
    r = client.post(f"/trainings/{t['id']}/review", json={"decision": "return", "note": "Attach the signed register"},
                    headers=auth["admin"])
    assert r.status_code == 200 and r.json()["status"] == "returned"
    assert r.json()["review_note"] == "Attach the signed register"
    assert _notes("training_reviewed", t["id"])[0].message.endswith("Attach the signed register")
    # only a returned training can be resent, only by its own site, and the date can't be in the future
    fixed = {k: v for k, v in FORM.items() if k != "site_id"} | {"training_module": "Spill kit use", "trained_employees": "4"}
    assert client.post(f"/trainings/{t['id']}/resubmit", data=fixed, headers=auth["she"]).status_code == 403
    assert client.post(f"/trainings/{t['id']}/resubmit", data={**fixed, "date": "2099-01-01"},
                       headers=auth["mgr"]).status_code == 422
    signed = {"file": ("signed-register.pdf", PDF, "application/pdf")}
    r = client.post(f"/trainings/{t['id']}/resubmit", data=fixed, files=signed, headers=auth["mgr"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "submitted" and out["review_note"] is None
    assert out["trained_employees"] == 4 and out["document_name"] == "signed-register.pdf"
    assert len(_notes("training_submitted", t["id"])) >= 2                                  # the team is told again
    assert client.post(f"/trainings/{t['id']}/resubmit", data=fixed, headers=auth["mgr"]).status_code == 409


def test_resending_keeps_the_document_when_no_new_one_is_attached(client, auth):
    t = _record(client, auth["mgr"], training_module="Emergency evacuation").json()
    client.post(f"/trainings/{t['id']}/review", json={"decision": "return", "note": "Wrong date"}, headers=auth["she"])
    fixed = {k: v for k, v in FORM.items() if k != "site_id"} | {"training_module": "Emergency evacuation",
                                                                 "date": "2026-09-09"}
    r = client.post(f"/trainings/{t['id']}/resubmit", data=fixed, headers=auth["mgr"])
    assert r.status_code == 200, r.text
    assert r.json()["document_name"] == "register.pdf" and r.json()["date"].startswith("2026-09-09")
    assert client.get(f"/trainings/{t['id']}/document", headers=auth["mgr"]).content == PDF


def test_only_a_site_training_waiting_for_verification_can_be_reviewed(client, auth):
    team = client.post("/trainings/record", data={**FORM, "training_module": "First aid"}, files=DOC,
                       headers=auth["she"]).json()
    assert team["status"] == "verified"                                                    # verified straight away
    assert client.post(f"/trainings/{team['id']}/review", json={"decision": "return", "note": "x y"},
                       headers=auth["she"]).status_code == 409
    assert client.post("/trainings/999999/review", json={"decision": "verify"}, headers=auth["she"]).status_code == 404


def test_a_site_manager_cannot_edit_trainings_outside_the_review_flow(client, auth):
    t = _record(client, auth["mgr"], training_module="Manual handling").json()
    assert client.put(f"/trainings/{t['id']}", json={"trained_employees": 50}, headers=auth["mgr"]).status_code == 403
    assert client.post("/trainings/", json={"site_id": 1, "training_module": "Quick add", "personnel": "Some people"},
                       headers=auth["mgr"]).status_code == 403


def test_migration_adds_the_review_columns_to_an_old_trainings_table(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/old.db")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE trainings (id INTEGER PRIMARY KEY, site_id INTEGER, user_id INTEGER, "
                       "training_module TEXT, personnel TEXT, video_link TEXT, session_id TEXT, document_name TEXT, "
                       "document_type TEXT, document_size INTEGER, document BLOB)"))
        c.execute(text("INSERT INTO trainings (site_id, user_id, training_module, personnel) VALUES (1, 1, 'Old', 'p')"))
    added = ensure_new_columns(engine)
    assert {"trainings.status", "trainings.verified_by", "trainings.verified_at", "trainings.review_note"} <= set(added)
    with engine.connect() as c:                                    # trainings recorded before stay verified
        assert c.execute(text("SELECT status FROM trainings")).scalar() == "verified"
