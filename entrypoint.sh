#!/bin/sh
set -e

# Only the web container prepares the database. The one that closes exams waits for it.
if [ "$1" = "gunicorn" ]; then
    python manage.py migrate --noinput
    python manage.py createcachetable
    if [ "$SEED_DEMO" = "1" ]; then
        python manage.py seed_demo || echo "Keeping the accounts that are already here."
    fi
fi

exec "$@"
