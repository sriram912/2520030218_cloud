import os
import json
import urllib.parse
from dotenv import load_dotenv

# Load variables from .env file if present (for local development)
load_dotenv()


def _get_aws_secret(secret_name="student-academic-mgmt-dev-app-db-credentials", region_name="ap-south-1"):
    """
    Retrieve database credentials securely from AWS Secrets Manager using IAM role.
    Only executed in production environment.
    """
    try:
        import boto3
        session = boto3.session.Session()
        client = session.client(service_name="secretsmanager", region_name=region_name)
        response = client.get_secret_value(SecretId=secret_name)
        if "SecretString" in response:
            return json.loads(response["SecretString"])
    except Exception as e:
        print(f"[Config] Warning: Could not retrieve secret '{secret_name}' from Secrets Manager: {e}")
    return None


class Config:
    """Base application configuration supporting local (.env), PaaS (DATABASE_URL), and AWS Secrets Manager."""

    # Application secret key
    SECRET_KEY = os.getenv("SECRET_KEY", "default-dev-secret-key-replace-in-production")

    # Environment mode: local vs production
    ENVIRONMENT = os.getenv("FLASK_ENV") or os.getenv("ENVIRONMENT") or "development"
    IS_PRODUCTION = ENVIRONMENT.lower() == "production"
    AUTO_INIT_DB = os.getenv("AUTO_INIT_DB", "").lower() in ("1", "true", "yes")

    # Explicit PaaS / cloud URL support (Railway, Render, Aiven, etc.)
    _explicit_db_url = (
        os.getenv("DATABASE_URL")
        or os.getenv("MYSQL_URL")
        or os.getenv("MYSQL_PUBLIC_URL")
    )

    # Default parameters from local or Railway MySQL environment variables
    DB_USER = os.getenv("DB_USER") or os.getenv("MYSQLUSER") or "root"
    DB_PASSWORD = os.getenv("DB_PASSWORD") or os.getenv("MYSQLPASSWORD") or ""
    DB_HOST = os.getenv("DB_HOST") or os.getenv("MYSQLHOST") or "localhost"
    DB_PORT = os.getenv("DB_PORT") or os.getenv("MYSQLPORT") or "3306"
    DB_NAME = os.getenv("DB_NAME") or os.getenv("MYSQLDATABASE") or "student_academic_management"

    # Retrieve credentials from AWS Secrets Manager only when configured for AWS deployment
    USE_AWS_SECRETS = os.getenv("USE_AWS_SECRETS", "").lower() in ("1", "true", "yes")
    if IS_PRODUCTION and not _explicit_db_url and (USE_AWS_SECRETS or not DB_PASSWORD):
        _secret = _get_aws_secret()
        if _secret:
            DB_USER = _secret.get("username", "sam_app")
            DB_PASSWORD = _secret.get("password", "")
            DB_HOST = _secret.get("host", DB_HOST)
            DB_PORT = str(_secret.get("port", 3306))
            DB_NAME = _secret.get("database") or _secret.get("dbname", DB_NAME)

    # Normalize PaaS URI schemes cleanly
    if _explicit_db_url:
        if _explicit_db_url.startswith("mysql://"):
            SQLALCHEMY_DATABASE_URI = _explicit_db_url.replace("mysql://", "mysql+pymysql://", 1)
        elif _explicit_db_url.startswith("postgres://"):
            SQLALCHEMY_DATABASE_URI = _explicit_db_url.replace("postgres://", "postgresql+psycopg://", 1)
        elif _explicit_db_url.startswith("postgresql://"):
            SQLALCHEMY_DATABASE_URI = _explicit_db_url.replace("postgresql://", "postgresql+psycopg://", 1)
        else:
            SQLALCHEMY_DATABASE_URI = _explicit_db_url
    else:
        _encoded_password = urllib.parse.quote_plus(DB_PASSWORD)
        SQLALCHEMY_DATABASE_URI = (
            f"mysql+pymysql://{DB_USER}:{_encoded_password}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
            "?charset=utf8mb4"
        )

    # Amazon S3 Storage Configuration (only active in AWS production when configured)
    _env_s3_bucket = os.getenv("S3_BUCKET_NAME", "")
    S3_BUCKET_NAME = _env_s3_bucket or "student-academic-mgmt-dev-storage-924084838125"
    S3_REGION = os.getenv("AWS_REGION", "ap-south-1")
    USE_S3 = IS_PRODUCTION and (bool(_env_s3_bucket) or os.getenv("USE_AWS_S3", "").lower() in ("1", "true", "yes"))
    MAX_CONTENT_LENGTH = 25 * 1024 * 1024  # 25 MB max file upload limit

    # Session and Cookie Security Configuration
    SESSION_COOKIE_SECURE = IS_PRODUCTION      # Only send cookies over HTTPS in production; False in dev
    SESSION_COOKIE_HTTPONLY = True             # Mitigate XSS attacks by preventing client JS access
    SESSION_COOKIE_SAMESITE = "Lax"            # Mitigate CSRF while permitting standard top-level navigation
    PERMANENT_SESSION_LIFETIME = 7200          # 2 hours session lifetime

    # SQLAlchemy Engine Configurations (avoid MySQL pool args when running SQLite demo mode)
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    if SQLALCHEMY_DATABASE_URI.startswith("sqlite"):
        SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_pre_ping": True,
            "connect_args": {"timeout": 30, "check_same_thread": False}
        }
    else:
        SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_size": 10,
            "max_overflow": 20,
            "pool_recycle": 1800,
            "pool_pre_ping": True,
        }


class ProductionConfig(Config):
    """Production configuration explicitly using AWS Secrets Manager."""
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True


class DevelopmentConfig(Config):
    """Local development configuration using .env."""
    DEBUG = True
    TESTING = False
    SESSION_COOKIE_SECURE = False
