# Database migrations

The application creates the schema automatically on startup (`database.crud.init_db`),
but Alembic is also wired up for versioned migrations:

```powershell
alembic upgrade head
alembic revision --autogenerate -m "change description"
```

`env.py` reads `DATABASE_URL` from `.env`, so no credentials are stored in `alembic.ini`.
The initial migration converts `candles_1m` and `derivatives_metrics` into TimescaleDB
hypertables; on a plain PostgreSQL server the conversion is skipped with a notice.
