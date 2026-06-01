import os
import time
import boto3 # type: ignore
from sqlalchemy import create_engine, text
from botocore.config import Config # type: ignore

# 1. Configuration from Environment Variables
# We use the same environment variables as the API for consistency
DATABASE_URL = os.getenv("DATABASE_URL")
MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY")
BUCKET_NAME = os.getenv("BUCKET_NAME")

# Fail-fast if worker configuration is incomplete
if not all([DATABASE_URL, MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY, BUCKET_NAME]):
    raise RuntimeError("Worker environment variables are incomplete!")

# 2. Initialize Connections
# Using SQLAlchemy here matches the API logic, making it easier to maintain
engine = create_engine(DATABASE_URL)
s3_client = boto3.client(
    "s3",
    endpoint_url=MINIO_ENDPOINT,
    aws_access_key_id=MINIO_ACCESS_KEY,
    aws_secret_access_key=MINIO_SECRET_KEY,
    config=Config(signature_version='s3v4', s3={'addressing_style': 'path'}),
    region_name="us-east-1"
)

def perform_cleanup():
    """Finds soft-deleted files and removes them from storage and DB."""
    try:
        with engine.connect() as conn:
            # 1. Find files marked as is_deleted
            query = text("SELECT id, storage_key FROM files WHERE is_deleted = True")
            result = conn.execute(query).fetchall()

            if result:
                print(f"--> Found {len(result)} files in trash bin. Starting purge...")

            for file_id, storage_key in result:
                try:
                    print(f"--> Purging storage object: {storage_key}")
                    s3_client.delete_object(Bucket=BUCKET_NAME, Key=storage_key)
                    
                    conn.execute(text("DELETE FROM files WHERE id = :id"), {"id": file_id})
                    conn.commit()
                except Exception as e:
                    print(f"--> Error cleaning up {storage_key}: {e}")
    except Exception as db_err:
        print(f"--> Worker database connection error: {db_err}")

if __name__ == "__main__":
    print("--> Cleanup Worker started. Monitoring for deleted files...")
    while True:
        perform_cleanup()
        time.sleep(60)  # Check for trash every 60 seconds