# MoniGrot & Bizit — Local Services Startup Guide

This document provides complete, step-by-step instructions for launching each individual service in the MoniGrot / Bizit distributed architecture.

---

## 1. System Topology & Port Reference

| Service | Directory | Tech Stack | Local Port | Primary Responsibility |
| :--- | :--- | :--- | :--- | :--- |
| **PostgreSQL** | Docker | Postgres 15 Alpine | **`5434`** *(maps to internal 5432)* | Core Relational Database |
| **Redis** | Docker | Redis 7 Alpine | **`6379`** | Session cache, sliding rate limits, BullMQ queues |
| **Next.js Frontend** | `dima/` | Next.js 16 (App Router) | **`3000`** | Main SaaS portal, merchant cockpit, landing pages |
| **Pulse Intelligence** | `backend/` | Python / FastAPI | **`8002`** | Organism scheduler, market intel, search, social connectors |
| **Executive Service** | `executive-service/` | Python / FastAPI + Pydantic v2 | **`8010`** | AI C-Suite Boardroom (CFO, CSO, CMO) & Deliberation Engine |
| **Workflow Engine** | `engine/` | NestJS / TypeScript | **`3001`** | BullMQ background jobs, WebSockets, Stripe subscriptions |

---

## 2. Step 1: Start Core Infrastructure (PostgreSQL & Redis)

Both the Next.js app and the Python/NestJS backends require **PostgreSQL** and **Redis**.

Open a terminal in the root `bizit` directory:

```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit"

# Start PostgreSQL (port 5434) and Redis (port 6379)
docker compose up -d postgres redis
```

### Verify Infrastructure:
- **PostgreSQL**: `127.0.0.1:5434` (User: `user`, Password: `password`, DB: `bizit`)
- **Redis**: `127.0.0.1:6379`

---

## 3. Step 2: Next.js Frontend Application (`dima/`)

The primary web portal and administrative interface.

### 1. Navigate to the directory:
```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit\dima"
```

### 2. Verify `.env` Configuration:
Ensure your `C:\Users\titan\Documents\My Preojects\bizit\dima\.env` contains:
```env
DATABASE_URL="postgresql://user:password@127.0.0.1:5434/bizit?schema=public"
NEXT_PUBLIC_APP_URL="http://localhost:3000"
NEXT_PUBLIC_PULSE_API_URL="http://localhost:8002"
NEXT_PUBLIC_ENGINE_API_URL="http://localhost:3001"
EXECUTIVE_SERVICE_URL="http://127.0.0.1:8010"
EXECUTIVE_SERVICE_SECRET="local_dev_executive_secret_key_32_chars"
```

### 3. Initialize & Sync the Database:
```powershell
# Generate Prisma Client
npx prisma generate

# Sync schema to local PostgreSQL
npx prisma db push

# (Optional) Seed demo user & initial catalog
npm run seed
```

### 4. Start Development Server:
```powershell
npm run dev
```
👉 **Access URL:** [http://localhost:3000](http://localhost:3000)  
👉 **Portal URL:** [http://localhost:3000/portal](http://localhost:3000/portal)

---

## 4. Step 3: Pulse Intelligence Backend (`backend/`)

The FastAPI service providing market intelligence, the autonomous "Organism" daemon, and scraping radar.

You can run this service via **Docker** or **Natively with Python**:

### Option A: Via Docker Compose (Recommended)
From the root `bizit` directory:
```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit"

# Build and run the Pulse API container
docker compose --profile full build bizit-api
docker compose --profile full up -d bizit-api
```

### Option B: Natively with Python & Uvicorn
```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit\backend"

# 1. Activate virtual environment (create if first time)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Start the FastAPI server on port 8002
uvicorn main:app --host 0.0.0.0 --port 8002 --reload
```
👉 **Interactive Swagger Docs:** [http://localhost:8002/docs](http://localhost:8002/docs)

---

## 5. Step 4: AI Executive Board & CMO Autopilot (`executive-service/`)

The specialized Python service powering the AI C-Suite Boardroom (CSO, CFO, CMO, CRO, COO, Systems Doctor) with multi-round consensus and veto protocols.

### 1. Navigate to the directory:
```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit\executive-service"
```

### 2. Configure Environment (`.env`):
Create or edit `.env` in `executive-service`:
```env
DATABASE_URL="postgresql://user:password@127.0.0.1:5434/bizit"
REDIS_URL="redis://127.0.0.1:6379/0"
EXECUTIVE_SERVICE_SECRET="local_dev_executive_secret_key_32_chars"
OPENAI_API_KEY="your_openai_api_key_here"
EXECUTIVE_AI_MOCK=0
```
> **Note:** The `EXECUTIVE_SERVICE_SECRET` must match the value inside `dima/.env` for HMAC-SHA256 signature verification.

### 3. Setup Virtualenv & Install Dependencies:
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install in editable mode
pip install -e ".[dev]"
```

### 4. Start the Executive Service on Port 8010:
```powershell
uvicorn executive_service.main:app --host 127.0.0.1 --port 8010 --reload
```
👉 **Health Check:** [http://127.0.0.1:8010/healthz](http://127.0.0.1:8010/healthz)

---

## 6. Step 5: Transaction & Workflow Engine (`engine/`)

The NestJS service managing BullMQ background queues, WebSockets for live notifications, and Stripe subscriptions.

### 1. Navigate to the directory:
```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit\engine"
```

### 2. Install Dependencies:
```powershell
npm install
```

### 3. Configure Environment:
Ensure `engine/.env` has:
```env
PORT=3001
REDIS_HOST=127.0.0.1
REDIS_PORT=6379
DATABASE_URL="postgresql://user:password@127.0.0.1:5434/bizit"
```

### 4. Start NestJS in Watch/Dev Mode:
```powershell
npm run start:dev
```
👉 **Status:** Listens on [http://localhost:3001](http://localhost:3001)

---

## 7. Daily Development Quick Cheat Sheet

### Option A: Unified Docker Compose (All Backends in One Command)
Now that `executive-service` and `bizit-engine` are configured in `docker-compose.yml`, you can build and launch all backend services simultaneously:

```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit"

# 1. Build and start all backends + databases:
docker compose --profile full up -d --build

# 2. In a second terminal, start Next.js:
cd "C:\Users\titan\Documents\My Preojects\bizit\dima"
npm run dev
```

### Option B: Terminal-by-Terminal (Native Development)
If you prefer running backends natively for live hot-reloading and direct debugging:

| Terminal Window | Command | Directory |
| :--- | :--- | :--- |
| **Terminal 1: Core DBs** | `docker compose up -d postgres redis` | `bizit/` |
| **Terminal 2: Frontend** | `npm run dev` | `bizit/dima/` |
| **Terminal 3: Executive Board** | `uvicorn executive_service.main:app --port 8010 --reload` | `bizit/executive-service/` |
| **Terminal 4: Pulse API** | `uvicorn main:app --port 8002 --reload` | `bizit/backend/` |
| **Terminal 5: Engine (Optional)**| `npm run start:dev` | `bizit/engine/` |

---

## 8. Troubleshooting & Common Fixes

### 1. Port 5434 / 5432 Conflict:
If port 5434 is already in use by a native PostgreSQL instance on Windows:
```powershell
# Find process using the port
Get-NetTCPConnection -LocalPort 5434
```
You can adjust `POSTGRES_PORT` in `bizit/docker-compose.yml` and match it in `dima/.env`.

### 2. Prisma Database Desync:
If Next.js throws database connection or missing table errors:
```powershell
cd "C:\Users\titan\Documents\My Preojects\bizit\dima"
npx prisma generate
npx prisma db push
```

### 3. Pip Wheel Download Timeouts:
If building Python containers experiences timeouts on `sentence-transformers` or `torch`:
- `backend/Dockerfile` is pre-configured with `--default-timeout=1000 --retries 10` and CPU-only wheels (`--extra-index-url https://download.pytorch.org/whl/cpu`).
- Ensure Docker has active internet connectivity through your host DNS.
