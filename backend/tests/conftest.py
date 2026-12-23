import pytest
import os
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

# Mock environment variables for testing
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["REDIS_URL"] = "redis://localhost:6379/0"
os.environ["AI_PROVIDER"] = "fake"

from app.models.base import Base
from app.providers.ai import gemini

gemini.RETRY_BASE_SECONDS = 0  # Retries are tested without waiting for them.
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)

# pysqlite does not send BEGIN before a SAVEPOINT, which makes rollbacks leak
# between tests. This is the workaround from the SQLAlchemy documentation.
@event.listens_for(engine, "connect")
def _no_implicit_transactions(dbapi_connection, _record):
    dbapi_connection.isolation_level = None

@event.listens_for(engine, "begin")
def _explicit_begin(connection):
    connection.exec_driver_sql("BEGIN")

TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

@pytest.fixture(scope="session")
def db_engine():
    # Attempt to create tables. This might fail if using sqlite + pgvector.
    # In a real environment, this should connect to a test postgres DB.
    try:
        Base.metadata.create_all(bind=engine)
    except Exception as e:
        print(f"Warning: Failed to create schema in test DB: {e}")
    yield engine
    Base.metadata.drop_all(bind=engine)

@pytest.fixture(scope="function")
def db(db_engine):
    connection = db_engine.connect()
    transaction = connection.begin()
    # Savepoint mode lets code under test roll back without losing the whole test.
    session = TestingSessionLocal(bind=connection, join_transaction_mode="create_savepoint")
    
    yield session
    
    session.close()
    if transaction.is_active:
        transaction.rollback()
    connection.close()
