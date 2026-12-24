# VPS Deployment (Linux near Binance)

Recommended regions: **AWS Tokyo (`ap-northeast-1`)** or **AWS Singapore (`ap-southeast-1`)**, which
give low-latency access to Binance USDⓈ-M endpoints. Use an Elastic IP so the Binance API key can be
restricted to one static address.

## 1. Provision the VPS

- Ubuntu 22.04/24.04 LTS, 2 vCPU / 4 GB RAM is enough for the scanner + Postgres + Redis.
- Allocate an Elastic IP and record it for API-key whitelisting.
- Security group / firewall: allow SSH (22) from your admin IP only. Do **not** expose Postgres
  (5432) or Redis (6379) publicly; the compose file binds them to the host, so restrict them in the
  firewall or remove their `ports:` mappings if only containers need them. Expose 8000 only if you
  need remote dashboard access (put it behind TLS/auth or an SSH tunnel).
- Install Docker Engine + Compose plugin, then clone the repository to e.g. `/opt/crypto-ai-agent`.

## 2. Configure environment

```bash
cd /opt/crypto-ai-agent
cp .env.example .env
chmod 600 .env
nano .env
```

Minimum production settings:

```dotenv
# Safer defaults: leave execution off until testnet is verified
EXECUTION_ENABLED=false
EXECUTION_DRY_RUN=true
EXECUTION_TESTNET=true
BINANCE_TESTNET=true
EXECUTION_API_KEY_HYGIENE_CONFIRMED=false
EXECUTION_LIVE_CONFIRM=
EXECUTION_RECONCILE_SECONDS=45

# Alerts (required for operational visibility)
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

# Storage (compose overrides host names via service environment)
POSTGRES_PASSWORD=change-me
```

Set a strong `POSTGRES_PASSWORD` in `.env`; compose interpolates it into the Postgres service and
the API/agent `DATABASE_URL` values.

## 3. Start the stack

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f agent
```

All services use `restart: always`, so they recover after reboot, crashes or Docker daemon restarts.
`./reports` is mounted into the agent container so the 24h safety lock (`reports/execution_state.json`)
and backtest outputs survive container recreation. `./logs` is mounted for application logs.

Apply database migrations on deploy (the agent also runs `init_db()` at startup, which applies
Alembic migrations):

```bash
docker compose exec agent alembic upgrade head
```

## 4. API-key and network hygiene

1. In Binance API Management create a key restricted to the VPS Elastic IP.
2. Enable Futures trading only; **disable withdrawals** and universal transfers.
3. Store key/secret only in `.env` (`chmod 600`, not in git).
4. Verify the server clock is NTP-synced (`timedatectl`); the signed client sends `timestamp` and
   `recvWindow` (5000ms). `main.py` also syncs Binance server time at startup.
5. Confirm outbound HTTPS/WSS access to `fapi.binance.com` / `fstream.binance.com` (or
   `testnet.binancefuture.com` / `stream.binancefuture.com` on testnet).

## 5. Operations

```bash
# Health / status
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/api/signals/kill-switch

# Emergency stop (flatten + cancel + 24h lock when execution is active)
curl -s -X POST http://127.0.0.1:8000/api/signals/kill-switch \
  -H 'Content-Type: application/json' -d '{"enabled": true}'

# Logs
docker compose logs -f agent
docker compose logs -f api
```

Backups: snapshot the Postgres volume (`pg_data`) and `reports/` regularly. Keep the host patched;
this is a trading system with API-key access, so restrict SSH and avoid running unrelated services.

Rollout sequence (testnet ≥2 weeks → $50–100 live micro capital for 1 month → scale only after 100+
live trades show positive expectancy) is documented in [LIVE_EXECUTION.md](LIVE_EXECUTION.md).
