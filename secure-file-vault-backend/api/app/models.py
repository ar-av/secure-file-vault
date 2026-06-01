import uuid
from sqlalchemy import Column, String, Integer, BigInteger, Boolean, DateTime, ForeignKey, UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .database import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    
    # Default allocation of 1 GB (measured in bytes: 1024 * 1024 * 1024)
    storage_quota_bytes = Column(BigInteger, default=1073741824)

    # Establish an internal relationship link to files owned by this user
    files = relationship("File", back_populates="owner", cascade="all, delete-orphan")


class File(Base):
    __tablename__ = "files"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    original_name = Column(String(255), nullable=False)
    
    # The unique, scrambled path/key where the file lives inside MinIO
    storage_key = Column(String(512), nullable=False)
    file_size = Column(BigInteger, nullable=False) # Track size in bytes
    mime_type = Column(String(100), nullable=False) # e.g., 'application/pdf'
    
    # Soft delete flag for our background cleanup container worker
    is_deleted = Column(Boolean, default=False)
    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())

    owner = relationship("User", back_populates="files")