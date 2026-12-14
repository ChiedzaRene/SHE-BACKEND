from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from models.app_setting import AppSetting
from models.audit import Audit
from models.incident import Incident
from models.inspections import Inspection
from models.legal import Legal
from models.notification import Notification
from models.safety_talk import SafetyTalk
from models.scorecard import Scorecard
from models.site import Site
from models.site_inspection import SiteInspection
from models.site_licence import SiteLicence
from models.she_file import SheFile
from models.site_hours import SiteHours
from models.training import Training
from models.user import User
from schemas.user import UserCreate, UserResponse, UserSelfUpdate, UserUpdate
from services.audit_service import log_action
from services.notifications import notify_account_update, snapshot
from services.regions import canonical, choose_message
from services.auth_services import get_current_user, hash_password, require_role
from services.passwords import reset_by_admin

router = APIRouter(prefix="/users", tags=["Users"])


# Get all users (admin only)
@router.get("/", response_model=List[UserResponse])
def get_all_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "super_admin")),
):
    return db.query(User).all()


# Get current user profile
@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user


# Update own profile (name only; email and role are managed by admins)
@router.patch("/me", response_model=UserResponse)
def update_me(
    request: Request,
    data: UserSelfUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    current_user.full_name = data.full_name
    db.commit()
    db.refresh(current_user)
    log_action(
        db=db,
        user=current_user,
        action="UPDATE_PROFILE",
        resource="users",
        resource_id=current_user.id,
        details="User updated their own name",
        ip_address=request.client.host if request.client else None,
    )
    return current_user


# Names and emails of active staff, for choosing who a corrective action is assigned to
@router.get("/directory")
def staff_directory(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    people = db.query(User).filter(User.is_active.is_(True)).order_by(User.full_name, User.email).all()
    return [{"name": p.full_name or "", "email": p.email} for p in people]


# Get specific user by ID (admin only)
@router.get("/{user_id}", response_model=UserResponse)
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "super_admin")),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


def _check_region(db: Session, role: str, region: Optional[str]) -> Optional[str]:
    """Regional managers need a region that sites use; nobody else has one."""
    if role != "regional_manager":
        return None
    region = " ".join((region or "").split())
    if not region:
        raise HTTPException(status_code=422, detail="Choose the region this regional manager looks after.")
    if canonical(region):
        return canonical(region)
    # a region typed in before the fixed list existed is still accepted while sites use it
    known = {r for (r,) in db.query(Site.region).filter(Site.region.isnot(None)).all()}
    if region not in known:
        raise HTTPException(status_code=422, detail=choose_message())
    return region


# Create new user (admin only)
@router.post("/", response_model=UserResponse)
def create_user(
    request: Request,
    user: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "super_admin")),
):
    if user.role == "super_admin" and current_user.role != "super_admin":
        raise HTTPException(status_code=403, detail="Only a super admin can create super admins")

    existing_user = db.query(User).filter(User.email == user.email).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Email already registered")
    region = _check_region(db, user.role, user.region)

    new_user = User(
        email=user.email,
        password=hash_password(user.password),
        full_name=user.full_name,
        role=user.role,
        site_id=user.site_id,
        region=region,
        must_change_password=True,  # temporary password: the user chooses their own at first sign-in
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    log_action(
        db=db,
        user=current_user,
        action="CREATE_USER",
        resource="users",
        resource_id=new_user.id,
        details=f"Created user: {new_user.email} (Role: {new_user.role})",
        ip_address=request.client.host,
    )
    return new_user


# Update user (admin only)
@router.put("/{user_id}", response_model=UserResponse)
def update_user(
    request: Request,
    user_id: int,
    user_data: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "super_admin")),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if current_user.role != "super_admin" and (
        user.role == "super_admin" or user_data.role == "super_admin"
    ):
        raise HTTPException(status_code=403, detail="Only a super admin can modify super admins")
    before = snapshot(user)  # to tell the person what changed

    if user_data.email is not None:
        existing_user = (
            db.query(User)
            .filter(User.email == user_data.email, User.id != user_id)
            .first()
        )
        if existing_user:
            raise HTTPException(status_code=400, detail="Email already registered")
        user.email = user_data.email

    if user_data.full_name is not None:
        user.full_name = user_data.full_name
    if user_data.role is not None:
        user.role = user_data.role
    if user_data.site_id is not None:
        user.site_id = user_data.site_id
    if user_data.role is not None or user_data.region is not None:
        user.region = _check_region(db, user.role, user_data.region if user_data.region is not None else user.region)
    if user_data.is_active is not None:
        user.is_active = user_data.is_active
    was_reset = bool(user_data.password) and reset_by_admin(db, user, current_user, user_data.password)

    db.commit()
    db.refresh(user)

    log_action(
        db=db,
        user=current_user,
        action="UPDATE_USER",
        resource="users",
        resource_id=user.id,
        details=f"Updated user #{user.id} ({user.email})",
        ip_address=request.client.host,
    )
    if was_reset:
        log_action(
            db=db,
            user=current_user,
            action="RESET_PASSWORD",
            resource="users",
            resource_id=user.id,
            details=(
                f"Password reset by admin for {user.email}; "
                "they must choose a new one at next sign-in and were signed out everywhere"
            ),
            ip_address=request.client.host,
        )
    notify_account_update(db, user, current_user, before, password_reset=was_reset)
    return user


# Records that remember who created them. Their user column is required, so deleting the person would
# either fail (PostgreSQL enforces the link) or orphan the record.
RECORDS_BY_USER = [
    ("incident", "incidents", Incident.user_id),
    ("audit", "audits", Audit.user_id),
    ("inspection", "inspections", Inspection.user_id),
    ("legal record", "legal records", Legal.user_id),
    ("training record", "training records", Training.user_id),
    ("scorecard", "scorecards", Scorecard.submitted_by),
    ("hours entry", "hours entries", SiteHours.entered_by),
    ("shared SHE file", "shared SHE files", SheFile.uploaded_by),
    ("SHE talk", "SHE talks", SafetyTalk.submitted_by),
    ("inspection report", "inspection reports", SiteInspection.created_by),
    ("licence", "licences", SiteLicence.created_by),
]


def _records_by(db: Session, user_id: int) -> list:
    """Human-readable counts of what this user has recorded, e.g. ["3 incidents", "1 audit"]."""
    found = []
    for singular, plural, column in RECORDS_BY_USER:
        count = db.query(column.class_).filter(column == user_id).count()
        if count:
            found.append(f"{count} {singular if count == 1 else plural}")
    return found


# Delete user (admin only)
@router.delete("/{user_id}")
def delete_user(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "super_admin")),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == current_user.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")
    if user.role == "super_admin" and current_user.role != "super_admin":
        raise HTTPException(status_code=403, detail="Only a super admin can delete super admins")

    records = _records_by(db, user.id)
    if records:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{user.email} can't be deleted because they have recorded {', '.join(records)}. "
                "Deactivate the account instead: it blocks sign-in but keeps those records."
            ),
        )

    try:
        # Settings only remember who last changed them; that link is optional, so just clear it
        db.query(AppSetting).filter(AppSetting.updated_by == user.id).update({AppSetting.updated_by: None})
        db.query(Training).filter(Training.verified_by == user.id).update({Training.verified_by: None},
                                                                        synchronize_session=False)
        db.query(Notification).filter(Notification.user_id == user.id).delete(synchronize_session=False)
        db.delete(user)
        db.commit()
    except IntegrityError:
        db.rollback()  # something we don't know about still points at this user
        raise HTTPException(
            status_code=409,
            detail=f"{user.email} is still linked to other records and can't be deleted. Deactivate the account instead.",
        )

    log_action(
        db=db,
        user=current_user,
        action="DELETE_USER",
        resource="users",
        resource_id=user_id,
        details=f"Deleted user #{user_id}",
        ip_address=request.client.host,
    )
    return {"message": "User deleted"}