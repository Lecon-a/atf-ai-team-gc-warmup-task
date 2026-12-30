# Donezo — To-Do List Web App

A responsive, multi-user to-do list application. The frontend is built with Next.js and the REST API is powered by Python Flask. MongoDB Atlas stores users, lists and tasks.

## Architecture
- Frontend: Next.js 16, React 19, TypeScript and Tailwind CSS 4
- Backend: Python 3.12, Flask and Gunicorn
- Database: MongoDB Atlas with PyMongo
- Authentication: Flask signed session cookie, HTTP-only and seven-day expiry
- Password hashing: Werkzeug password hashing (scrypt)
- Hosting: Vercel (frontend) and Render (backend)

## Project structure
```text
todo-list-app/
├── app/                 # Next.js pages and layout
├── components/          # Authentication and To-Do UI
├── lib/api.ts           # Flask API base URL helper
├── backend/
│   ├── app.py           # Flask REST API
│   ├── requirements.txt
│   ├── Procfile
│   └── render.yaml
├── package.json
└── README.md
```

## Run locally

### 1. Start Flask backend
Requirements: Python 3.10+ and MongoDB Atlas (or local MongoDB).

```bash
cd backend
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
```

Edit `backend/.env` and set `MONGODB_URI` and a unique `SESSION_SECRET` of at least 32 characters. Generate a secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and paste it into the file. The backend loads this file automatically when it starts. Do not copy secrets into `.env.example` or commit `.env`.

```bash
python app.py
```

Flask runs at `http://localhost:5000`. Health check: `http://localhost:5000/api/health`.
MongoDB Atlas must allow the machine's current public IP and outbound TLS connections to port `27017`.

### 2. Start Next.js frontend

In a second terminal, from the project root:

```bash
npm install
[ -f .env.local ] || cp .env.example .env.local
npm run dev
```

Set `NEXT_PUBLIC_API_URL=http://localhost:5000` in `.env.local`, then open `http://localhost:3000`.

## API endpoints
| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/auth/signup` | Register and sign in |
| POST | `/api/auth/login` | Sign in |
| POST | `/api/auth/logout` | Sign out |
| GET, POST | `/api/lists` | List and create lists |
| PATCH, DELETE | `/api/lists/<list_id>` | Rename and delete a list |
| GET, POST | `/api/lists/<list_id>/items` | List and create tasks |
| PATCH, DELETE | `/api/lists/<list_id>/items/<item_id>` | Update and delete a task |

## Validation

Run backend unit tests with `cd backend && .venv/bin/python -m unittest discover -s tests -v`.
Run frontend checks with `npm run lint`, `npm run typecheck`, and `npm run build`.

## Deployment

### Backend on Render
1. Push the repository to GitHub.
2. Create a Render Web Service using the `backend` directory as the root (or use `backend/render.yaml`).
3. Build command: `pip install -r requirements.txt`.
4. Start command: `gunicorn app:app`.
5. Configure `MONGODB_URI`, `SESSION_SECRET`, and `FRONTEND_ORIGINS` (the exact deployed frontend origin, e.g. `https://your-app.vercel.app`). Set `APP_ENV=production`.
6. Set `COOKIE_SECURE=true` and `SESSION_COOKIE_SAMESITE=None` for the separate Vercel/Render origins.

### Frontend on Vercel
1. Import the repository into Vercel.
2. Set `NEXT_PUBLIC_API_URL` to the deployed Flask API URL, e.g. `https://your-api.onrender.com`.
3. Deploy and test signup, login, list CRUD, task CRUD and logout.

**Cross-site cookie note:** The frontend and backend default hosting domains are different sites. The backend therefore uses `SameSite=None; Secure` in production and CORS with credentials. Some browsers or privacy settings may block third-party cookies. For the most reliable production setup, use custom subdomains under one registrable domain (for example `app.example.com` and `api.example.com`) and configure cookie SameSite appropriately.

## Security and data isolation
- Passwords are hashed using Werkzeug's scrypt-based password hashing; plaintext passwords are never stored.
- Authentication uses a signed, HTTP-only, seven-day session cookie.
- CORS allows only configured frontend origins and credentials; mutating requests with an untrusted browser origin are rejected.
- Every list and item endpoint checks the authenticated user ID. Item queries are scoped by both owner and parent list.
- User email has a unique database index; malformed IDs and invalid request data are rejected.
- Secrets are environment variables and must not be committed.
- HTTPS is provided by the deployment platforms.

## Before submission
- Run the backend and frontend locally and test all required flows.
- Test cross-user isolation using two separate accounts, including direct API requests with another user's IDs.
- Verify session persistence after refresh and sign-out behavior.
- Create a judge account with at least one list containing both open and completed tasks.
- Share the live HTTPS URL, repository URL, README and test credentials with the judges through the approved submission channel.

## Known limitations / hardening
Password reset, email verification, OAuth and shared lists are not included. Authentication rate limiting still requires deployment-level configuration with shared storage or an edge service; an in-process limiter is not reliable across Gunicorn workers or Render instances. Cross-site cookie behavior should be tested in target browsers; custom same-site subdomains are recommended.
