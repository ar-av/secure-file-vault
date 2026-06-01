import uuid
import os
from contextlib import asynccontextmanager
from pydantic import BaseModel, EmailStr
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, status, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import text, func
from sqlalchemy.orm import Session
from .database import engine, Base, get_db
from .storage import initialize_bucket, upload_file_stream, generate_download_url
from . import models, auth
from slowapi import Limiter, _rate_limit_exceeded_handler # type: ignore
from slowapi.util import get_remote_address # type: ignore
from slowapi.errors import RateLimitExceeded # type: ignore

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize DB Tables & Storage Bucket on Startup
    Base.metadata.create_all(bind=engine)
    initialize_bucket()
    
    # Diagnostic: Verify CORS origins in logs to troubleshoot 400 Bad Request on OPTIONS
    print(f"--> [CORS] Active Allowed Origins: {origins_list}")
    yield

app = FastAPI(
    title="Secure File Vault Backend",
    lifespan=lifespan
)

# Resolve CORS Preflight 400 errors by ensuring the network IP is allowed
def get_origins():
    raw = os.getenv("ALLOWED_ORIGINS", "")
    if not raw:
        return ["http://localhost:5500", "http://127.0.0.1:5500"]
    
    # Cleanse: remove whitespace, quotes, and trailing slashes for exact matching
    return [
        o.strip().replace('"', '').replace("'", "").rstrip("/") 
        for o in raw.split(",") 
        if o.strip()
    ]

origins_list = get_origins()

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins_list,
    allow_credentials=True,
    allow_methods=["*"],  # Permits GET, POST, DELETE, etc.
    allow_headers=["*"],  # Permits passing Authorization Bearer tokens
)


# Configure Redis Rate Limiter Middleware
REDIS_CONNECT_STRING = os.getenv("REDIS_URL")
if not REDIS_CONNECT_STRING:
    raise RuntimeError("REDIS_URL environment variable is not set!")

limiter = Limiter(key_func=get_remote_address, storage_uri=REDIS_CONNECT_STRING)

# Attach the exception handler to return clean 429 errors
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# ==========================================
#          AUTHENTICATION ENDPOINTS
# ==========================================

class UserCreate(BaseModel):
    email: EmailStr
    password: str

@app.post("/register", status_code=status.HTTP_201_CREATED, tags=["Authentication"])
@limiter.limit("5/minute")
def register(request: Request, user_data: UserCreate, db: Session = Depends(get_db)):
    email = user_data.email.lower()
    
    if len(user_data.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long")
    
    # Check if user already exists
    existing_user = db.query(models.User).filter(models.User.email == email).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    # Hash password securely using bcrypt
    hashed_pwd = auth.hash_password(user_data.password)
    new_user = models.User(email=email, password_hash=hashed_pwd)
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return {"message": "User registered successfully", "user_id": new_user.id}


@app.post("/login", tags=["Authentication"])
@limiter.limit("10/minute")
def login(request: Request, user_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    email = user_data.username.lower()
    user = db.query(models.User).filter(models.User.email == email).first()
    if not user or not auth.verify_password(user_data.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    
    # Generate timezone-aware token
    access_token = auth.create_access_token(data={"sub": user.email})
    return {"access_token": access_token, "token_type": "bearer"}


@app.get("/users/me", tags=["Authentication"])
def read_current_user(current_user: models.User = Depends(auth.get_current_user)):
    return {
        "user_id": current_user.id,
        "email": current_user.email,
        "storage_quota_bytes": current_user.storage_quota_bytes
    }


# ==========================================
#              FILE VAULT ENDPOINTS
# ==========================================

@app.post("/files/upload", status_code=status.HTTP_201_CREATED, tags=["Files"])
@limiter.limit("3/minute")
async def upload_vault_file(
    request: Request,
    uploaded_file: UploadFile = File(...), 
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user)
):
    # Enforce Storage Quota (1GB Default)
    total_used_bytes = db.query(func.sum(models.File.file_size))\
        .filter(models.File.user_id == current_user.id, models.File.is_deleted == False)\
        .scalar() or 0
        
    incoming_file_size = uploaded_file.size 
    
    if total_used_bytes + incoming_file_size > current_user.storage_quota_bytes:
        raise HTTPException(status_code=400, detail="Upload failed. Storage quota exceeded.")

    # Generate unique storage key path
    unique_id = uuid.uuid4()
    extension = uploaded_file.filename.split(".")[-1] if "." in uploaded_file.filename else "bin"
    secure_storage_key = f"uploads/user_{current_user.id}/{unique_id}.{extension}"

    # Stream binary payload directly into MinIO
    success = upload_file_stream(
        file_obj=uploaded_file.file,
        storage_key=secure_storage_key,
        content_type=uploaded_file.content_type
    )

    if not success:
        raise HTTPException(status_code=500, detail="Failed to stream data to object storage.")

    # Write metadata row to PostgreSQL
    db_file_record = models.File(
        id=unique_id,
        user_id=current_user.id,
        original_name=uploaded_file.filename,
        storage_key=secure_storage_key,
        file_size=incoming_file_size,
        mime_type=uploaded_file.content_type
    )
    
    db.add(db_file_record)
    db.commit()
    db.refresh(db_file_record)

    return {
        "message": "File streamed and stored successfully",
        "file_id": db_file_record.id,
        "filename": db_file_record.original_name
    }


@app.get("/files/download/{file_id}", tags=["Files"])
def download_vault_file(
    file_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user)
):
    file_record = db.query(models.File).filter(
        models.File.id == file_id,
        models.File.is_deleted == False
    ).first()

    if not file_record:
        raise HTTPException(status_code=404, detail="File not found or has been deleted.")

    if file_record.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied. You do not own this file.")

    # Generate the expiring pre-signed S3 url
    download_url = generate_download_url(
        storage_key=file_record.storage_key, 
        filename=file_record.original_name,
        expiration=900
    )

    if not download_url:
        raise HTTPException(status_code=500, detail="Failed to generate download signature.")

    return {
        "filename": file_record.original_name,
        "download_url": download_url
    }


@app.delete("/files/{file_id}", tags=["Files"])
def soft_delete_vault_file(
    file_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user)
):
    file_record = db.query(models.File).filter(
        models.File.id == file_id,
        models.File.is_deleted == False
    ).first()

    if not file_record:
        raise HTTPException(status_code=404, detail="File not found.")

    if file_record.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Unauthorized action.")

    # Soft delete trigger
    file_record.is_deleted = True
    db.commit()

    return {"message": f"File '{file_record.original_name}' moved to trash bin."}

@app.get("/files", tags=["Files"])
def list_user_files(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user)
):
    """
    Queries the PostgreSQL ledger to return a comprehensive inventory 
    of all active files owned exclusively by the authenticated user.
    """
    # 1. Fetch all files for this user that aren't soft-deleted
    user_files = db.query(models.File).filter(
        models.File.user_id == current_user.id,
        models.File.is_deleted == False
    ).order_by(models.File.uploaded_at.desc()).all()

    # 2. Calculate current storage metrics via fields
    total_used_bytes = db.query(func.sum(models.File.file_size)).filter(
        models.File.user_id == current_user.id,
        models.File.is_deleted == False
    ).scalar() or 0

    remaining_bytes = max(0, current_user.storage_quota_bytes - total_used_bytes)

    # 3. Format the file list cleanly
    file_list = []
    for file in user_files:
        file_list.append({
            "file_id": str(file.id),
            "filename": file.original_name,
            "size_bytes": file.file_size,
            "mime_type": file.mime_type,
            "uploaded_at": file.uploaded_at
        })

    # 4. Return the dashboard state
    return {
        "storage_summary": {
            "total_quota_bytes": current_user.storage_quota_bytes,
            "used_bytes": total_used_bytes,
            "remaining_bytes": remaining_bytes,
            "used_percentage": round((total_used_bytes / current_user.storage_quota_bytes) * 100, 2) if current_user.storage_quota_bytes else 0
        },
        "files_count": len(file_list),
        "files": file_list
    }