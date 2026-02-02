from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime
import uuid
from pathlib import Path
import json

router = APIRouter()

class Session(BaseModel):
    id: str
    title: str
    searches: List[dict]
    created_at: datetime
    updated_at: datetime

# Define the path for session storage
SESSION_STORAGE_PATH = Path("data/sessions.json")

# Load existing sessions from file
if SESSION_STORAGE_PATH.exists():
    with open(SESSION_STORAGE_PATH, "r") as f:
        sessions = json.load(f)
else:
    sessions = {}

# Save sessions to file on update
def save_sessions():
    with open(SESSION_STORAGE_PATH, "w") as f:
        json.dump(sessions, f, indent=4)

@router.post("/api/sessions", response_model=Session)
async def create_session():
    """Create a new session."""
    session_id = str(uuid.uuid4())
    new_session = Session(
        id=session_id,
        title="New Session",
        searches=[],
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow()
    )
    sessions[session_id] = new_session.dict()
    save_sessions()
    return new_session

@router.get("/api/sessions/{session_id}", response_model=Session)
async def get_session(session_id: str):
    """Get session history by ID."""
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session

@router.get("/api/sessions", response_model=List[Session])
async def list_sessions():
    """List all user sessions."""
    return list(sessions.values())