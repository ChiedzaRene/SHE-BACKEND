"""Plain-English names for the codes in the audit log, so people don't have to read CREATE_INCIDENT."""

ACTION_LABELS = {
    # recorded automatically for every change no other entry describes
    "RECORD_CREATED": "Record added",
    "RECORD_UPDATED": "Record changed",
    "RECORD_DELETED": "Record deleted",
    "CREATE_INCIDENT": "Incident logged",
    "UPDATE_INCIDENT": "Incident updated",
    "INCIDENT_WORKFLOW_CHANGED": "Incident workflow changed",
    "CREATE_CORRECTIVE_ACTION": "Corrective action created",
    "UPDATE_CORRECTIVE_ACTION": "Corrective action updated",
    "RESOLVE_CORRECTIVE_ACTION": "Corrective action resolved",
    "DELETE_CORRECTIVE_ACTION": "Corrective action deleted",
    "CREATE_AUDIT": "Audit created",
    "UPDATE_AUDIT": "Audit updated",
    "CREATE_LEGAL_RECORD": "Legal record created",
    "UPDATE_LEGAL_RECORD": "Legal record updated",
    "CREATE_TRAINING": "Training recorded",
    "UPDATE_TRAINING": "Training updated",
    "DELETE_TRAINING": "Training deleted",
    "SUBMIT_TRAINING": "Training submitted by a site",
    "VERIFY_TRAINING": "Training verified",
    "RETURN_TRAINING": "Training sent back to the site",
    "CREATE_SITE": "Site created",
    "UPDATE_SITE": "Site updated",
    "DELETE_SITE": "Site deleted",
    "UPSERT_SITE_HOURS": "Hours worked entered",
    "CREATE_INSPECTION": "Inspection recorded",
    "UPDATE_INSPECTION": "Inspection updated",
    "DELETE_INSPECTION": "Inspection deleted",
    "CREATE_SCORECARD": "Legal scorecard submitted",
    "DELETE_SCORECARD": "Legal scorecard deleted",
    "LOGIN": "Signed in",
    "LOGIN_FAILED": "Failed sign-in attempt",
    "CREATE_USER": "User created",
    "UPDATE_USER": "User updated",
    "DELETE_USER": "User deleted",
    "RESET_PASSWORD": "Password reset by an admin",
    "CHANGE_PASSWORD": "Password changed by the user",
    "UPDATE_PROFILE": "Name changed by the user",
    "UPDATE_SETTINGS": "Settings changed",
    "EXPORT_REPORT": "Report downloaded",
    "UPLOAD_SHE_FILE": "SHE file shared",
    "DOWNLOAD_SHE_FILE": "SHE file downloaded",
    "DELETE_SHE_FILE": "SHE file deleted",
    "SUBMIT_SAFETY_TALK": "SHE talk submitted",
    "CREATE_SITE_INSPECTION": "Inspection report started",
    "CREATE_FIRE_INSPECTION": "Fire equipment inspection sent",
    "DELETE_SITE_INSPECTION": "Draft inspection report deleted",
    "SUBMIT_SITE_INSPECTION": "Inspection report submitted",
    "ACKNOWLEDGE_NC": "NC acknowledged and assigned",
    "COMPLETE_NC": "NC corrective action completed",
    "REVIEW_NC": "NC reviewed",
    "RECORD_LICENCE": "Licence recorded",
    "UPDATE_LICENCE": "Licence corrected",
    "DELETE_LICENCE": "Licence deleted",
}

RESOURCE_LABELS = {
    "incidents": "Incidents",
    "corrective_actions": "Corrective actions",
    "audits": "Audits",
    "legal": "Legal",
    "trainings": "Trainings",
    "sites": "Sites",
    "site_hours": "Hours worked",
    "users": "Users",
    "settings": "Settings",
    "reports": "Reports",
    "inspections": "Inspections",
    "scorecards": "Legal scorecards",
    "auth": "Sign-in",
    "audit_logs": "Audit log",
    "she_files": "SHE files",
    "safety_talks": "SHE talks",
    "site_inspections": "Inspections",
    "fire_inspections": "Fire equipment inspections",
    "licences": "Licences",
    "site_licences": "Licences",
    "incident_workflows": "Incident investigations",
    "incident_files": "Incident evidence files",
    "corrective_action_files": "Corrective action evidence",
    "inspection_ncs": "Inspection non-conformities",
    "inspection_photos": "Inspection files",
    "fire_inspection_files": "Fire inspection files",
    "safety_talk_misses": "Missed SHE talks",
    "scorecard_items": "Legal scorecard items",
    "app_settings": "Settings",
}


def _humanize(code: str) -> str:
    return (code or "").replace("_", " ").strip().capitalize()


def action_label(code: str) -> str:
    return ACTION_LABELS.get(code) or _humanize(code)


def resource_label(code: str) -> str:
    return RESOURCE_LABELS.get(code) or _humanize(code)
