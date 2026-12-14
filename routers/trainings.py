import re
import uuid
from datetime import date, datetime, timezone
from typing import List, Literal, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, undefer

from database import get_db
from models.site import Site
from models.training import Training
from models.user import User
from schemas.training import TrainingCreate, TrainingResponse, TrainingUpdate, sanitize_text
from services.clock import local_today
from services.files import clean_filename, file_response, is_viewable, read_upload
from services.notifications import TEAM_ROLES, notify, short, site_managers, site_name, team, who
from services.audit_service import log_action
from services.access import assert_site_access, assert_site_visible, region_site_ids
from services.pagination import Pagination
from services.auth_services import get_current_user, require_role

router = APIRouter(prefix="/trainings", tags=["Trainings"])


def _out(t: Training, sessions: Optional[dict] = None, people: Optional[dict] = None) -> TrainingResponse:
    out = TrainingResponse.model_validate(t)
    out.has_document = bool(t.document_name)
    out.document_viewable = bool(t.document_name) and is_viewable(t.document_name)
    out.session_sites = (sessions or {}).get(t.session_id, [t.site_id]) if t.session_id else [t.site_id]
    people = people or {}
    recorder, verifier = people.get(t.user_id), people.get(t.verified_by)
    out.recorded_by_name = who(recorder) if recorder else None
    out.recorded_by_site = bool(recorder and recorder.role == "site_manager")
    out.verified_by_name = who(verifier) if verifier else None
    return out


def _people(db: Session, rows) -> dict:
    """user id -> the people who recorded or verified these trainings."""
    ids = {t.user_id for t in rows} | {t.verified_by for t in rows if t.verified_by}
    return {u.id: u for u in db.query(User).filter(User.id.in_(ids or {0}))}


def _clean_fields(training_date: date, training_module: str, trainer_name: str, personnel: str,
                  video_link: Optional[str]):
    """Checks shared by recording and resubmitting a training. Returns (module, trainer, people, link)."""
    if training_date > local_today():
        raise HTTPException(status_code=422, detail="The training date can't be in the future.")
    link = (video_link or "").strip() or None
    if link and not re.match(r"^https://[^\s<>\"']+$", link):
        raise HTTPException(status_code=422, detail="The recording link must be a full https:// web address.")
    module, trainer, people = (sanitize_text(v) for v in (training_module, trainer_name, personnel))
    if len(module or "") < 2 or len(trainer or "") < 2 or len(people or "") < 2:
        raise HTTPException(status_code=422, detail="Fill in the training, the trainer and the people trained.")
    return module, trainer, people, link


def _sessions(db: Session, rows) -> dict:
    """session id -> the sites given that training together."""
    ids = {t.session_id for t in rows if t.session_id}
    out: dict = {}
    if ids:
        for sid, site_id in db.query(Training.session_id, Training.site_id).filter(Training.session_id.in_(ids)) \
                .order_by(Training.id):
            out.setdefault(sid, []).append(site_id)
    return out


@router.get("/", response_model=List[TrainingResponse])
def get_all_trainings(
    response: Response,
    page: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Training)
    if current_user.role == "site_manager":
        query = query.filter(Training.site_id == current_user.site_id)
    mine = region_site_ids(db, current_user)
    if mine is not None:  # a regional manager sees the trainings at the sites in their region
        query = query.filter(Training.site_id.in_(mine or [0]))
    query = query.order_by(Training.date.desc(), Training.id.desc())  # newest first
    rows = page.apply(query, response).all()
    sessions, people = _sessions(db, rows), _people(db, rows)
    return [_out(t, sessions, people) for t in rows]


@router.get("/site/{site_id}", response_model=List[TrainingResponse])
def get_site_trainings(
    site_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_site_visible(db, current_user, site_id)
    rows = db.query(Training).filter(Training.site_id == site_id).order_by(Training.date.desc()).all()
    sessions, people = _sessions(db, rows), _people(db, rows)
    return [_out(t, sessions, people) for t in rows]


@router.get("/{training_id}", response_model=TrainingResponse)
def get_training(
    training_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    training = db.query(Training).filter(Training.id == training_id).first()
    if not training:
        raise HTTPException(status_code=404, detail="Training not found")
    assert_site_visible(db, current_user, training.site_id)
    return _out(training, _sessions(db, [training]), _people(db, [training]))


@router.post("/record", response_model=TrainingResponse, status_code=201)
async def record_training(
    request: Request,
    site_id: List[int] = Form(..., description="one or more sites trained together"),
    training_date: date = Form(..., alias="date"),
    training_module: str = Form(..., min_length=2, max_length=200),
    trainer_name: str = Form(..., min_length=2, max_length=150),
    personnel: str = Form(..., min_length=2, max_length=2000, description="the people trained"),
    trained_employees: List[int] = Form(..., description="how many were trained at each site, in the same order"),
    type: Optional[str] = Form(None, max_length=100),
    comments: Optional[str] = Form(None, max_length=2000),
    video_link: Optional[str] = Form(None, max_length=1000, description="for an online training: its recording"),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("site_manager", *TEAM_ROLES)),
):
    """A training with its supporting document (attendance register, certificate...).

    The SHE team records the trainings it gives (fire fighting, first aid...). One training can be given to
    several sites at once: each site gets its own record (so its managers see it, and its reports count only
    its own people), all sharing one session id. These are verified straight away.

    A site manager records the trainings their own site runs (inductions, drills...). These count straight
    away but stay "submitted" until the SHE team verifies them or sends them back with a note.

    A training given online can carry the link to its recording (the OneDrive folder with the video) instead of,
    or as well as, a document.
    """
    by_site = current_user.role == "site_manager"
    site_ids = list(dict.fromkeys(site_id))
    if by_site:
        if not current_user.site_id:
            raise HTTPException(status_code=400, detail="Your account isn't linked to a site. Ask an administrator.")
        if site_ids != [current_user.site_id]:
            raise HTTPException(status_code=403, detail="You can only record trainings for your own site.")
    if len(site_ids) != len(site_id):
        raise HTTPException(status_code=422, detail="Each site can only be chosen once.")
    if len(site_ids) > 50:
        raise HTTPException(status_code=422, detail="A training can be recorded for at most 50 sites at once.")
    if len(trained_employees) != len(site_ids):
        raise HTTPException(status_code=422, detail="Enter how many people were trained at each site.")
    if any(n < 1 or n > 100_000 for n in trained_employees):
        raise HTTPException(status_code=422, detail="Enter how many people were trained at each site (at least 1).")
    known = {sid for (sid,) in db.query(Site.id).filter(Site.id.in_(site_ids))}
    if len(known) != len(site_ids):
        raise HTTPException(status_code=404, detail="Site not found")
    module, trainer, people, link = _clean_fields(training_date, training_module, trainer_name, personnel, video_link)
    if file is None and not link:
        raise HTTPException(status_code=422, detail="Attach the supporting document, or give the link to the recording.")
    filename = content_type = data = None
    if file is not None:
        filename, content_type = clean_filename(file)
        data = await read_upload(file)
    session = str(uuid.uuid4()) if len(site_ids) > 1 else None
    now = datetime.now(timezone.utc)
    records = [
        Training(
            site_id=sid, user_id=current_user.id, training_module=module, trainer_name=trainer, personnel=people,
            trained_employees=count, total_employees=count,
            date=datetime.combine(training_date, datetime.min.time()), type=sanitize_text(type) or None,
            comments=sanitize_text(comments) or None, document_name=filename, document_type=content_type,
            document_size=len(data) if data is not None else None, document=data, video_link=link, session_id=session,
            status="submitted" if by_site else "verified",
            verified_by=None if by_site else current_user.id, verified_at=None if by_site else now,
        )
        for sid, count in zip(site_ids, trained_employees)
    ]
    db.add_all(records)
    db.commit()
    for training, count in zip(records, trained_employees):
        db.refresh(training)
        where = site_name(db, training.site_id)
        log_action(db=db, user=current_user, action="SUBMIT_TRAINING" if by_site else "CREATE_TRAINING",
                   resource="trainings", resource_id=training.id,
                   details=f"Recorded \"{short(module, 80)}\" at {where} on {training_date.isoformat()}: "
                           f"{count} trained by {trainer} ({filename or 'recording link'})"
                           + (f"; given to {len(records)} sites together" if session else "")
                           + ("; waiting for the SHE team to verify it" if by_site else ""),
                   ip_address=request.client.host if request.client else None)
        if by_site:
            notify(db, team(db), kind="training_submitted",
                   title=f"Training to verify from {where}: {short(module, 120)}",
                   message=f"{who(current_user)} recorded {count} people trained by {trainer}",
                   link="/trainings", resource="trainings", resource_id=training.id, actor=current_user)
        else:
            notify(db, site_managers(db, training.site_id), kind="training_recorded",
                   title=f"Training recorded at {where}: {short(module, 120)}",
                   message=f"{who(current_user)} recorded {count} people trained by {trainer}",
                   link="/trainings", resource="trainings", resource_id=training.id, actor=current_user)
    return _out(records[0], {session: site_ids} if session else None, {current_user.id: current_user})


class TrainingReview(BaseModel):
    decision: Literal["verify", "return"]
    note: Optional[str] = Field(default=None, max_length=1000)


@router.post("/{training_id}/review", response_model=TrainingResponse)
def review_training(
    request: Request,
    training_id: int,
    body: TrainingReview,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*TEAM_ROLES)),
):
    """The SHE team verifies a training a site recorded, or sends it back to the site with what to fix."""
    training = db.query(Training).filter(Training.id == training_id).first()
    if not training:
        raise HTTPException(status_code=404, detail="Training not found")
    if training.status != "submitted":
        raise HTTPException(status_code=409, detail="This training isn't waiting to be verified.")
    where, module = site_name(db, training.site_id), short(training.training_module, 120)
    if body.decision == "verify":
        training.status, training.review_note = "verified", None
        training.verified_by, training.verified_at = current_user.id, datetime.now(timezone.utc)
        action, details = "VERIFY_TRAINING", f"Verified \"{module}\" recorded by {where}"
        title, message = f"Training verified: {module}", f"{who(current_user)} verified the training"
    else:
        note = sanitize_text(body.note or "")
        if len(note or "") < 2:
            raise HTTPException(status_code=422, detail="Say what the site needs to fix.")
        training.status, training.review_note = "returned", note
        action, details = "RETURN_TRAINING", f"Sent \"{module}\" back to {where}: {short(note, 200)}"
        title, message = f"Training sent back: {module}", f"{who(current_user)}: {note}"
    db.commit()
    db.refresh(training)
    log_action(db=db, user=current_user, action=action, resource="trainings", resource_id=training.id,
               details=details, ip_address=request.client.host if request.client else None)
    recorder = db.query(User).filter(User.id == training.user_id).first()
    notify(db, [recorder], kind="training_reviewed", title=title, message=message, link="/trainings",
           resource="trainings", resource_id=training.id, actor=current_user)
    return _out(training, _sessions(db, [training]), _people(db, [training]))


@router.post("/{training_id}/resubmit", response_model=TrainingResponse)
async def resubmit_training(
    request: Request,
    training_id: int,
    training_date: date = Form(..., alias="date"),
    training_module: str = Form(..., min_length=2, max_length=200),
    trainer_name: str = Form(..., min_length=2, max_length=150),
    personnel: str = Form(..., min_length=2, max_length=2000),
    trained_employees: int = Form(..., ge=1, le=100_000),
    type: Optional[str] = Form(None, max_length=100),
    comments: Optional[str] = Form(None, max_length=2000),
    video_link: Optional[str] = Form(None, max_length=1000),
    file: Optional[UploadFile] = File(None, description="a new document; leave out to keep the one already sent"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("site_manager")),
):
    """The site fixes a training the SHE team sent back, and sends it to be verified again."""
    training = db.query(Training).options(undefer(Training.document)).filter(Training.id == training_id).first()
    if not training:
        raise HTTPException(status_code=404, detail="Training not found")
    if not current_user.site_id or training.site_id != current_user.site_id:
        raise HTTPException(status_code=403, detail="You can only change your own site's trainings.")
    if training.status != "returned":
        raise HTTPException(status_code=409, detail="Only a training the SHE team sent back can be changed and sent again.")
    module, trainer, people, link = _clean_fields(training_date, training_module, trainer_name, personnel, video_link)
    if file is not None:
        filename, content_type = clean_filename(file)
        data = await read_upload(file)
        training.document_name, training.document_type = filename, content_type
        training.document_size, training.document = len(data), data
    if not training.document_name and not link:
        raise HTTPException(status_code=422, detail="Attach the supporting document, or give the link to the recording.")
    training.training_module, training.trainer_name, training.personnel, training.video_link = module, trainer, people, link
    training.trained_employees = training.total_employees = trained_employees
    training.date = datetime.combine(training_date, datetime.min.time())
    training.type, training.comments = sanitize_text(type) or None, sanitize_text(comments) or None
    training.status, training.review_note, training.user_id = "submitted", None, current_user.id
    db.commit()
    db.refresh(training)
    where = site_name(db, training.site_id)
    log_action(db=db, user=current_user, action="SUBMIT_TRAINING", resource="trainings", resource_id=training.id,
               details=f"Fixed and resent \"{short(module, 80)}\" at {where} to be verified",
               ip_address=request.client.host if request.client else None)
    notify(db, team(db), kind="training_submitted", title=f"Training to verify from {where}: {short(module, 120)}",
           message=f"{who(current_user)} fixed the training you sent back", link="/trainings",
           resource="trainings", resource_id=training.id, actor=current_user)
    return _out(training, _sessions(db, [training]), {current_user.id: current_user})


def _with_document(db: Session, user: User, training_id: int) -> Training:
    training = db.query(Training).options(undefer(Training.document)).filter(Training.id == training_id).first()
    if not training:
        raise HTTPException(status_code=404, detail="Training not found")
    assert_site_visible(db, user, training.site_id)
    if not training.document_name or training.document is None:
        raise HTTPException(status_code=404, detail="This training has no document")
    return training


@router.get("/{training_id}/document/view")
def view_training_document(training_id: int, db: Session = Depends(get_db),
                           current_user: User = Depends(get_current_user)):
    t = _with_document(db, current_user, training_id)
    if not is_viewable(t.document_name):
        raise HTTPException(status_code=415, detail="This type of file can't be shown in the app. Download it instead.")
    return file_response(t.document, t.document_type, t.document_name, "inline")


@router.get("/{training_id}/document")
def download_training_document(training_id: int, db: Session = Depends(get_db),
                               current_user: User = Depends(get_current_user)):
    t = _with_document(db, current_user, training_id)
    return file_response(t.document, t.document_type, t.document_name, "attachment")


@router.post("/", response_model=TrainingResponse)
def create_training(
    request: Request,
    training_data: TrainingCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*TEAM_ROLES)),  # sites record theirs with POST /record
):
    new_training = Training(**training_data.model_dump(), user_id=current_user.id,
                            verified_by=current_user.id, verified_at=datetime.now(timezone.utc))
    db.add(new_training)
    db.commit()
    db.refresh(new_training)

    log_action(
        db=db,
        user=current_user,
        action="CREATE_TRAINING",
        resource="trainings",
        resource_id=new_training.id,
        details=f"Created training session #{new_training.id}",
        ip_address=request.client.host,
    )
    return _out(new_training)


@router.put("/{training_id}", response_model=TrainingResponse)
def update_training(
    request: Request,
    training_id: int,
    training_data: TrainingUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*TEAM_ROLES)),  # a site fixes a sent-back training with /resubmit
):
    training = db.query(Training).filter(Training.id == training_id).first()
    if not training:
        raise HTTPException(status_code=404, detail="Training not found")
    assert_site_access(current_user, training.site_id)

    for key, value in training_data.model_dump(exclude_unset=True).items():
        setattr(training, key, value)

    db.commit()
    db.refresh(training)

    log_action(
        db=db,
        user=current_user,
        action="UPDATE_TRAINING",
        resource="trainings",
        resource_id=training.id,
        details=f"Updated training session #{training.id}",
        ip_address=request.client.host,
    )
    return _out(training)


@router.delete("/{training_id}")
def delete_training(
    request: Request,
    training_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "super_admin", "she_team", "she_officer")),
):
    training = db.query(Training).filter(Training.id == training_id).first()
    if not training:
        raise HTTPException(status_code=404, detail="Training not found")

    db.delete(training)
    db.commit()

    log_action(
        db=db,
        user=current_user,
        action="DELETE_TRAINING",
        resource="trainings",
        resource_id=training_id,
        details=f"Deleted training session #{training_id}",
        ip_address=request.client.host,
    )
    return {"message": "Training deleted"}