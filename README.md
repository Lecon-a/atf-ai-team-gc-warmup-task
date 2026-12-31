# Donezo — To-Do List Web App

A responsive, multi-user to-do list application. The frontend is built with Next.js and the REST API is powered by Python Flask. MongoDB Atlas stores users, lists and tasks.

## Architecture
- Frontend: Next.js 16, React 19, TypeScript and Tailwind CSS 4
- Backend: Python 3.12, Flask and Gunicorn
- Database: MongoDB Atlas with PyMongo
- Authentication: Flask signed session cookie, HTTP-only and 24-hour expiry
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

Flask runs at `http://localhost:5001`. Health check: `http://localhost:5001/api/health`.
MongoDB Atlas must allow the machine's current public IP and outbound TLS connections to port `27017`.

### 2. Start Next.js frontend

In a second terminal, from the project root:

```bash
npm install
[ -f .env.local ] || cp .env.example .env.local
npm run dev
```

Set `NEXT_PUBLIC_API_URL=http://localhost:5001` in `.env.local`, then open `http://localhost:3000`.

## API endpoints
| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/auth/signup` | Register and sign in |
| POST | `/api/auth/login` | Sign in |
| POST | `/api/auth/logout` | Sign out |
| GET | `/api/auth/providers` | List configured OAuth providers |
| GET | `/api/auth/oauth/<provider>` | Begin Google or GitHub sign-in |
| POST | `/api/auth/forgot-password` | Request a one-time password reset link |
| POST | `/api/auth/reset-password` | Set a new password with a reset token |
| GET, POST | `/api/lists` | List and create lists |
| PATCH, DELETE | `/api/lists/<list_id>` | Rename and delete a list |
| GET | `/api/lists/<list_id>/members` | View members and unexpired invitations (owner only) |
| POST | `/api/lists/<list_id>/invitations` | Create an email-bound, expiring editor/viewer invitation (owner only) |
| PATCH, DELETE | `/api/lists/<list_id>/members/<user_id>` | Change a member's role or remove access (owner only) |
| DELETE | `/api/lists/<list_id>/invitations/<invitation_id>` | Cancel a pending invitation (owner only) |
| GET | `/api/invitations/<token>` | Preview an invitation |
| POST | `/api/invitations/accept` | Accept an invitation while signed in to its invited email |
| GET, POST | `/api/lists/<list_id>/items` | List and create tasks |
| PATCH, DELETE | `/api/lists/<list_id>/items/<item_id>` | Update task text, completion, due date, or delete |
| PUT | `/api/lists/<list_id>/items/order` | Save the complete task order |
| DELETE | `/api/lists/<list_id>/items/completed` | Clear completed tasks |

Task due dates use the `YYYY-MM-DD` format and can be cleared with `null`. Tasks can be
reordered by dragging or with the task's accessible move-up/move-down controls; order is
stored by the API and survives refreshes. The task workspace also supports case-insensitive
search, overdue filtering, due-date/alphabetical sorting, and confirmation before clearing
completed tasks.
The current list dashboard reports remaining, completed, and overdue task counts with a
completion progress bar. A light/dark theme preference is stored locally in the browser.
List owners can create expiring invitations for editors or read-only viewers, change roles,
and revoke membership. Invitation tokens are stored as hashes and are bound to the invited
email address. Copy and share the generated link with that person; they must sign in or
register using the invited address before accepting it.

## Validation

Run backend tests with `cd backend && .venv/bin/python -m pytest`.
Run frontend unit tests with `npm test`, then install the Playwright browser with `npx playwright install chromium` and run `npm run test:e2e`.
Run frontend checks with `npm run lint`, `npm run typecheck`, and `npm run build`.

## Deployment

### Backend on Render
1. Push the repository to GitHub.
2. Create a Render Web Service using the `backend` directory as the root (or use `backend/render.yaml`).
3. Build command: `pip install -r requirements.txt`.
4. Start command: `gunicorn app:app`.
5. Configure `MONGODB_URI`, `SESSION_SECRET`, and `FRONTEND_ORIGINS` (the exact deployed frontend origin, e.g. `https://your-app.vercel.app`). Set `APP_ENV=production`.
6. Set `BACKEND_BASE_URL` to the public HTTPS Render origin, `COOKIE_SECURE=true`, and `SESSION_COOKIE_SAMESITE=None`. Production requires these secure cross-origin cookie settings.
7. To enable password recovery, configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and `SMTP_USE_TLS`; add `SMTP_USERNAME` and `SMTP_PASSWORD` when the mail server requires authentication.
8. To enable OAuth, configure the provider client ID and secret pairs. Register `https://your-api.onrender.com/api/auth/oauth/google/callback` with Google and `https://your-api.onrender.com/api/auth/oauth/github/callback` with GitHub.

### Frontend on Vercel
1. Import the repository into Vercel.
2. Set `NEXT_PUBLIC_API_URL` to the deployed Flask API URL, e.g. `https://your-api.onrender.com`.
3. Deploy and test signup, login, list CRUD, task CRUD and logout.

### Production verification checklist
- In Render, set `MONGODB_URI`, `MONGODB_DB`, `SESSION_SECRET`, `FRONTEND_ORIGINS`, and `BACKEND_BASE_URL`. Use a unique session secret with at least 32 characters; keep all credentials in the hosting provider's secret settings.
- Set `RATELIMIT_STORAGE_URI` to a private, shared Redis service URL (for example `rediss://...` when TLS is supported). Production startup fails without it; do not use `memory://` in production because limits must be shared across workers and restarts. Local development and tests default to `memory://`.
- In MongoDB Atlas, confirm the cluster is running, use a least-privilege database user, and allow the Render service's outbound network access. Keep TLS verification enabled; never work around certificate or handshake failures by disabling TLS.
- No document migration is required for existing owner-only lists. Required indexes are created lazily on the first authenticated API request, so the application database user must be allowed to create indexes.
- Set `APP_ENV=production`, `COOKIE_SECURE=true`, and `SESSION_COOKIE_SAMESITE=None`. Use the exact HTTPS frontend origin in `FRONTEND_ORIGINS`; include each approved custom frontend origin explicitly. The backend enforces TLS for MongoDB connections in production and rejects insecure origins/settings.
- Set `NEXT_PUBLIC_API_URL` to the HTTPS Render URL. Confirm the backend health endpoint returns `{"status":"ok","service":"donezo-api"}` before testing browser authentication.
- If password recovery is enabled, configure SMTP credentials and verify delivery and reset-link expiry. If OAuth is enabled, configure secrets only in Render and register the exact Render callback URLs with each provider.
- Verify signup, sign-in, refresh persistence, sign-out, list/task CRUD, a second user's isolation, and invitation acceptance with the invited email. Also confirm that a viewer cannot write tasks and that an owner can revoke member access.
- The repository's browser E2E suite mocks the API; it does not prove live Atlas, SMTP, OAuth, or deployed cookie connectivity. Test those against staging before production traffic.

**Cross-site cookie note:** The frontend and backend default hosting domains are different sites. Production requires `SameSite=None; Secure` and credentialed CORS. Mutating API requests also require an allow-listed `Origin` or `Referer`. Some browsers or privacy settings may block third-party cookies; custom subdomains under one registrable domain (for example `app.example.com` and `api.example.com`) can improve compatibility, but the current production configuration still uses `SameSite=None`.

## Security and data isolation
- Passwords are hashed using Werkzeug's scrypt-based password hashing; plaintext passwords are never stored.
- Authentication uses a signed, HTTP-only session cookie with an absolute 24-hour expiry. Production cookie settings remain `Secure; SameSite=None` for the cross-origin Vercel and Render deployment. Sign-out increments the account's authentication version, revoking its signed sessions across devices.
- The backend reuses one thread-safe PyMongo client and bounded connection pool per worker, with retryable reads/writes and finite connection, server-selection, socket, and pool-wait timeouts. `/api/health` pings MongoDB. Connectivity failures return a structured `DATABASE_UNAVAILABLE` 503 response; database details stay in backend logs.
- CORS allows only configured frontend origins and credentials; all mutating requests require an allow-listed `Origin` or `Referer`.
- List access is checked against the authenticated owner or member role. Editors can manage tasks, viewers are read-only, and only owners can rename/delete lists or manage sharing. Task queries remain scoped to the owning account and parent list.
- Invitation tokens are cryptographically random, stored only as hashes, expire within seven days, and are accepted only by the matching account email.
- Flask-session mutations are protected by strict allow-listed `Origin`/`Referer` validation; the API rejects unsafe requests without a trusted browser origin.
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
Password-reset tokens are stored as hashes, expire after 30 minutes, and are consumed once. Reset emails use configurable SMTP. Google/GitHub OAuth only appears when each provider's complete credential pair is configured; state is checked on the callback and provider secrets remain server-side. Shared-list invitation delivery is manual: Donezo creates a link but does not send invitation emails. Flask-Limiter applies endpoint-specific limits using Redis-backed shared storage in production. Invitation acceptance uses a MongoDB transaction; the Atlas deployment must support transactions (replica set or sharded cluster). Token pages remove tokens from the address bar after reading them and send `Referrer-Policy: no-referrer`. Cross-site cookie behavior should be tested in target browsers; browser privacy settings may block third-party cookies.


Hello ATF Team,

Our Donezo application is now deployed and accessible for evaluation.

Application URL: *https://atf-ai-team-gc-warmup-task-donezo-f.vercel.app/*

We have created a dedicated disposable test account for your evaluation.

Login email: *gamechangers@atf-ai.com*

Password: 12345678

The account contains a task list with both completed and open tasks for testing.

Please let us know if you encounter any access issues.

Best regards,  
Game Changers