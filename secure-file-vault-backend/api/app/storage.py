import os
import boto3 # type: ignore
from botocore.config import Config # type: ignore

MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT")
MINIO_EXTERNAL_ENDPOINT = os.getenv("MINIO_EXTERNAL_ENDPOINT")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY")
BUCKET_NAME = os.getenv("BUCKET_NAME")

# Fail-fast: ensure all storage parameters are provided via environment
if not all([MINIO_ENDPOINT, MINIO_EXTERNAL_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY, BUCKET_NAME]):
    raise RuntimeError("One or more MinIO environment variables are not set!")

s3_client = boto3.client(
    's3',
    endpoint_url=MINIO_ENDPOINT,
    aws_access_key_id=MINIO_ACCESS_KEY,
    aws_secret_access_key=MINIO_SECRET_KEY,
    config=Config(
        signature_version='s3v4',
        s3={'addressing_style': 'path'}
    ),
    region_name='us-east-1'
)

signing_client = boto3.client(
    's3',
    endpoint_url=MINIO_EXTERNAL_ENDPOINT,
    aws_access_key_id=MINIO_ACCESS_KEY,
    aws_secret_access_key=MINIO_SECRET_KEY,
    config=Config(
        signature_version='s3v4',
        s3={'addressing_style': 'path'}
    ),
    region_name='us-east-1'
)

def initialize_bucket():
    """
    Runs automatically on FastAPI startup. 
    Checks if the target storage bucket exists; if not, handles auto-provisioning.
    """
    try:
        s3_client.head_bucket(Bucket=BUCKET_NAME)
        print(f"--> Storage bucket '{BUCKET_NAME}' verified online.")
    except Exception:
        try:
            s3_client.create_bucket(Bucket=BUCKET_NAME)
            print(f"--> Storage bucket '{BUCKET_NAME}' created successfully.")
        except Exception as e:
            print(f"--> CRITICAL: Failed to initialize storage bucket: {str(e)}")

def upload_file_stream(file_obj, storage_key: str, content_type: str) -> bool:
    """
    Pipes an incoming multipart binary stream chunk-by-chunk directly into MinIO.
    This guarantees a zero-copy memory footprint on our FastAPI web app container.
    """
    try:
        s3_client.upload_fileobj(
            file_obj,
            BUCKET_NAME,
            storage_key,
            ExtraArgs={"ContentType": content_type}
        )
        return True
    except Exception as e:
        print(f"--> Error during streaming upload ingestion: {str(e)}")
        return False

def generate_download_url(storage_key: str, filename: str = None, expiration=900):
    """
    Generates a compact, secure Pre-signed download link.
    """
    try:
        params = {
            'Bucket': BUCKET_NAME, 
            'Key': storage_key
        }

        if filename:
            params['ResponseContentDisposition'] = f'attachment; filename="{filename}"'

        # Generate the URL using the signing_client configured for the external address
        url = signing_client.generate_presigned_url(
            'get_object',
            Params=params,
            ExpiresIn=expiration
        )
        
        return url
    except Exception as e:
        print(f"--> Error generating pre-signed URL: {str(e)}")
        return None