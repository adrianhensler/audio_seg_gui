#!/bin/bash
set -e

# Wait for PostgreSQL
echo "Waiting for PostgreSQL..."
for i in $(seq 1 30); do
  python3 -c "
import socket, sys, os
url = os.environ.get('DATABASE_URL','')
host = url.split('@')[1].split(':')[0] if '@' in url else 'localhost'
s = socket.socket(); s.settimeout(2)
try: s.connect((host, 5432)); s.close(); sys.exit(0)
except Exception: sys.exit(1)  # bare except also caught sys.exit(0)
" && break
  echo "  Attempt $i/30 - waiting..."
  sleep 2
done

echo "Running database migrations..."
ALEMBIC_DB_URL=$(echo "$DATABASE_URL" | sed 's/+asyncpg/+psycopg2/')
PYTHONPATH=. python3 -c "
from sqlalchemy import create_engine
from app.database import Base
from app.models import *
engine = create_engine('$ALEMBIC_DB_URL')
Base.metadata.create_all(bind=engine)
print('Database tables ready')
"

echo "Starting server..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
