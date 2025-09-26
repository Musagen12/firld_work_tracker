from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select
from typing import List
from models.task import Task, TaskStatus, TaskEvidence
from models.user import User, UserRole, UserStatus
from models.employee_complaint import EmployeeComplaint
from models.complaints import Complaint
from models.audit_log import AuditLog
from core.database import get_session
from utils.security import admin_required, hash_password
from datetime import datetime
from typing import Optional
from pydantic import BaseModel
from enum import Enum
import uuid

router = APIRouter(tags=["Admin"])

class TaskStatus(str, Enum):
    pending = "pending"
    in_progress = "in_progress"
    completed = "completed"

class TaskEvidenceRead(BaseModel):
    id: str
    file_url: str
    uploaded_at: datetime

    class Config:
        from_attributes = True


# Task response model
class TaskRead(BaseModel):
    id: str
    title: str
    description: str
    status: TaskStatus
    assigned_to: str
    assigned_by: str
    created_at: datetime
    updated_at: datetime
    evidence: List[TaskEvidenceRead] = []

    class Config:
        from_attributes = True

# Worker response model
class WorkerRead(BaseModel):
    id: uuid.UUID
    username: str
    role: UserRole
    status: UserStatus
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True 

# Helper: Audit log
def log_action(session: Session, performed_by: User, action: str, details: str = None):
    audit = AuditLog(
        action=action,
        details=details,
        user_id=performed_by,
        created_at=datetime.utcnow()
    )
    session.add(audit)
    session.commit()


# Add a new worker
@router.post("/workers/")
def add_worker(username: str, password: str, session: Session = Depends(get_session), admin: User = Depends(admin_required)):
    # Check if username already exists
    existing_user = session.exec(select(User).where(User.username == username)).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Username already exists")
    
    user = User(
        username=username,
        password_hash=hash_password(password),
        role="worker"
    )
    session.add(user)
    session.commit()
    session.refresh(user)

    log_action(session, performed_by=admin.id, action="created_worker", details=f"Worker {username} created.")

    return {"created": True, "worker_id": str(user.id), "username": user.username}

# List all workers
@router.get("/workers/", response_model=List[WorkerRead])
def list_workers(
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required)
):
    workers = session.exec(select(User).where(User.role == "worker")).all()
    log_action(session, performed_by=admin.id, action="viewed_workers_list")
    return workers


# View worker profile
@router.get("/workers/{username}", response_model=WorkerRead)
def view_worker(
    username: str,
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required)
):
    # Find worker by username
    worker = session.exec(
        select(User).where(User.username == username, User.role == "worker")
    ).first()

    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")

    # Fetch complaints linked to worker
    complaints = session.exec(
        select(EmployeeComplaint).where(EmployeeComplaint.worker_id == worker.id)
    ).all()

    # Optional: attach tasks or any other info in the response

    log_action(
        session,
        performed_by=admin.id,
        action="viewed_worker_profile",
        details=f"Viewed worker {worker.username}"
    )

    return worker

# Update worker status
@router.patch("/workers/{username}/status", response_model=WorkerRead)
def update_worker_status(
    username: str,
    status: str,
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required)
):
    # Find the worker by username
    worker = session.exec(
        select(User).where(User.username == username, User.role == "worker")
    ).first()

    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")

    allowed_statuses = ["active", "under_investigation"]
    if status not in allowed_statuses:
        raise HTTPException(status_code=400, detail="Invalid status")

    worker.status = status
    session.add(worker)
    session.commit()
    session.refresh(worker)

    log_action(
        session,
        performed_by=admin.id,
        action="updated_worker_status",
        details=f"Worker '{worker.username}' status set to {status}"
    )

    return worker

# Remove worker
@router.delete("/workers/{username}")
def remove_worker(username: str, session: Session = Depends(get_session), admin: User = Depends(admin_required)):
    # Find the worker by username
    worker = session.exec(
        select(User).where(User.username == username, User.role == "worker")
    ).first()

    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")

    session.delete(worker)
    session.commit()

    log_action(
        session,
        performed_by=admin.id,
        action="removed_worker",
        details=f"Worker '{worker.username}' removed"
    )

    return {"detail": f"Worker '{worker.username}' removed"}

# Create task
# @router.post("/tasks/", response_model=TaskRead)
# def create_task(title: str, description: str, assigned_to: str, session: Session = Depends(get_session), admin: User = Depends(admin_required)):
#     task = Task(
#         title=title,
#         description=description,
#         assigned_to=assigned_to,
#         assigned_by=admin.username,
#         status="pending"
#     )
#     session.add(task)
#     session.commit()
#     session.refresh(task)

#     log_action(session, performed_by=admin.id, action="created_task", details=f"Task '{title}' assigned to {assigned_to}")
#     return task

@router.post("/tasks/", response_model=Task)
def create_task(
    title: str, description: str, assigned_to: str,
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required)
):
    try:
        # 1️⃣ Ensure worker exists
        worker = session.exec(select(User).where(User.username == assigned_to)).first()
        if not worker:
            raise HTTPException(status_code=404, detail="Assigned worker not found")

        # 2️⃣ Ensure they are a worker
        if worker.role != UserRole.worker:
            raise HTTPException(status_code=400, detail="Assigned user is not a worker")

        # 3️⃣ Ensure worker has no active tasks
        active_task = session.exec(
            select(Task).where(
                Task.assigned_to == assigned_to,
                Task.status.in_([TaskStatus.pending, TaskStatus.in_progress])
            )
        ).first()
        if active_task:
            raise HTTPException(
                status_code=400,
                detail=f"Worker '{assigned_to}' already has an active task"
            )

        # ✅ Create new task
        task = Task(
            title=title,
            description=description,
            assigned_to=assigned_to,
            assigned_by=str(admin.username),
            status=TaskStatus.pending
        )
        session.add(task)
        session.commit()
        session.refresh(task)

        # ✅ Log action
        log_action(
            session,
            performed_by=admin.id,
            action="created_task",
            details=f"Task '{task.title}' assigned to {task.assigned_to}"
        )
        return task

    except HTTPException:
        # Pass through explicit errors
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=500, detail=f"Error creating task: {str(e)}")

@router.get("/tasks/", response_model=List[TaskRead])
def list_tasks(
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required)
):
    tasks = session.exec(select(Task)).all()
    response_tasks: List[TaskRead] = []

    for task in tasks:
        evidences = session.exec(
            select(TaskEvidence).where(TaskEvidence.task_id == task.id)
        ).all()

        response_tasks.append(
            TaskRead(
                id=task.id,
                title=task.title,
                description=task.description,
                status=task.status,
                assigned_to=task.assigned_to,
                assigned_by=task.assigned_by,
                created_at=task.created_at,
                updated_at=task.updated_at,
                evidence=evidences
            )
        )

    log_action(session, performed_by=admin.id, action="viewed_tasks_list")
    return response_tasks

# @router.get("/tasks/", response_model=List[TaskRead])
# def list_tasks(
#     session: Session = Depends(get_session),
#     admin: User = Depends(admin_required)
# ):
#     tasks = session.exec(select(Task)).all()

#     # Attach evidence for each task
#     for task in tasks:
#         evidences = session.exec(
#             select(TaskEvidence).where(TaskEvidence.task_id == task.id)
#         ).all()
#         task.evidence = evidences  # dynamically attach

#     log_action(session, performed_by=admin.id, action="viewed_tasks_list")
#     return tasks

# View task details
@router.get("/tasks/{task_id}", response_model=TaskRead)
def view_task(task_id: str, session: Session = Depends(get_session), admin: User = Depends(admin_required)):
    task = session.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    log_action(session, performed_by=admin.id, action="viewed_task", details=f"Viewed task '{task.title}'")
    return task

# Update task
@router.patch("/tasks/{task_id}", response_model=TaskRead)
def update_task(task_id: str, title: str = None, description: str = None, status: str = None, session: Session = Depends(get_session), admin: User = Depends(admin_required)):
    task = session.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if title: task.title = title
    if description: task.description = description
    if status:
        allowed_statuses = ["pending", "in_progress", "completed", "cannot_complete"]
        if status not in allowed_statuses:
            raise HTTPException(status_code=400, detail="Invalid status")
        task.status = status

    session.add(task)
    session.commit()
    session.refresh(task)

    log_action(session, performed_by=admin.id, action="updated_task", details=f"Updated task '{task.title}'")
    return task

# Delete tasks
@router.delete("/tasks/{task_id}", status_code=200)
def delete_task(
    task_id: str,
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required)
):
    task = session.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    session.delete(task)
    session.commit()

    log_action(session, performed_by=admin.id, action="deleted_task", details=f"Task ID: {task_id}")

    return {"detail": f"Task {task_id} deleted successfully"}

@router.get("/complaints/")
def list_complaints(
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required)
):
    # Fetch from both tables
    employee_complaints = session.exec(select(EmployeeComplaint)).all()
    general_complaints = session.exec(select(Complaint)).all()

    # Merge results into one list with normalized format
    response = []

    # Employee complaints
    for c in employee_complaints:
        response.append({
            "id": str(c.id),
            "description": c.description,
            "category": None,                # no category in EmployeeComplaint
            "status": c.status,
            "evidence": None,                # Employee complaints don't have evidence
            "created_at": c.submitted_at,    # use submitted_at for created time
        })

    # General complaints
    for c in general_complaints:
        response.append({
            "id": str(c.id),
            "description": c.description,
            "category": c.category,
            "status": c.status,
            "evidence": c.evidence,          # evidence may be None
            "created_at": c.submitted_at,    # use submitted_at
        })

    # Log admin action
    log_action(
        session,
        performed_by=admin.id,
        action="viewed_complaints_list"
    )

    return response


# # List complaints from both tables
# @router.get("/complaints/")
# def list_complaints(session: Session = Depends(get_session), admin: User = Depends(admin_required)):
#     # Fetch from both tables
#     employee_complaints = session.exec(select(EmployeeComplaint)).all()
#     general_complaints = session.exec(select(Complaint)).all()

#     # Merge results into one list
#     combined = employee_complaints + general_complaints

#     # Optional: normalize into a common response format
#     response = [
#         {
#             "id": str(c.id),
#             "description": getattr(c, "description", None),
#             "category": getattr(c, "category", None),
#             "status": c.status,
#             "location": getattr(c, "location", None),
#             "evidence": getattr(c, "evidence", None),
#             "table": c.__class__.__name__,
#         }
#         for c in combined
#     ]

#     log_action(
#         session,
#         performed_by=admin.id,
#         action="viewed_complaints_list"
#     )

#     return response

# Update complaint status
@router.patch("/complaints/{complaint_id}/status")
def update_complaint_status(
    complaint_id: str,
    status: str,
    session: Session = Depends(get_session),
    admin: User = Depends(admin_required),
):
    try:
        complaint_uuid = uuid.UUID(complaint_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid complaint ID")

    allowed_statuses = ["pending", "reviewed", "resolved"]
    if status not in allowed_statuses:
        raise HTTPException(status_code=400, detail="Invalid status")

    # Try fetching from both tables
    emp_complaint = session.get(EmployeeComplaint, complaint_uuid)
    complaint = session.get(Complaint, complaint_uuid)

    if not emp_complaint and not complaint:
        raise HTTPException(status_code=404, detail="Complaint not found in either table")

    # Update whichever exists
    if emp_complaint:
        emp_complaint.status = status
        session.add(emp_complaint)

    if complaint:
        complaint.status = status
        session.add(complaint)

    session.commit()
    updated = emp_complaint or complaint

    log_action(
        session,
        performed_by=admin.id,
        action="updated_complaint_status",
        details=f"Complaint {complaint_id} set to {status}"
    )

    return {"id": str(updated.id), "status": updated.status, "table": updated.__class__.__name__}


# Optional: View audit logs
@router.get("/audit-logs/", response_model=List[AuditLog])
def view_audit_logs(session: Session = Depends(get_session), admin: User = Depends(admin_required)):
    logs = session.exec(select(AuditLog)).all()
    return logs
