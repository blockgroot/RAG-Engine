# Deploying Handbook Cloud

A step-by-step guide to running your own copy of Handbook on your own accounts.

Handbook runs on three services:

- **Supabase** — the database
- **Render** — the backend (the API)
- **Vercel** — the frontend (the web app people open)

Set them up **in this order**. Each step gives you an address the next one needs.

**Contents**

1. [Get ready](#1-get-ready)
2. [Database on Supabase](#2-database-on-supabase)
3. [Backend on Render](#3-backend-on-render)
4. [Frontend on Vercel](#4-frontend-on-vercel)
5. [First sign-in](#5-first-sign-in)
6. [Connect your tools](#6-connect-your-tools)

---

## 1. Get ready

### Accounts

Create accounts on **supabase.com**, **render.com** and **vercel.com**.
Signing up with GitHub is easiest.

### The code

Put the Handbook repo in your own GitHub account:

- **If you were given access to the repo:** click **Fork** on its GitHub page.
- **If you were given a copy:** create a new GitHub repo and push the code to it.

You don't need a copy on your computer to deploy. If you want one anyway:

```bash
git clone https://github.com/<your-account>/<repo>.git
```

### Keys

Get these three before you start:

- **Claude API key**: from console.anthropic.com → **API keys**. It writes the answers.
- **Jina API key**: from jina.ai → **API**. It powers search.
- **Email key**: a SendGrid or Resend API key. It sends sign-in links. You also
  need a "from" address that you have verified with that provider.

### Two secrets

Run these on your computer and save the output:

```bash
openssl rand -hex 32
```

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

- The **first** one signs sign-in sessions.
- The **second** one encrypts connected-tool tokens.

> **Keep the second secret safe.** If you lose it, every connected tool has to be
> connected again.

---

## 2. Database on Supabase

> **You'll get:** a database connection string.

1. Click **New project**.
2. Enter a name and a strong database password. Save the password.
3. Choose the region closest to your users.
4. Wait for the project to finish creating.
5. Click **Connect** at the top of the page, then choose **Session pooler**.
6. Copy the connection string, and replace `[YOUR-PASSWORD]` with your password.

It looks like this:

```
postgresql://postgres.abcd1234:PASSWORD@aws-0-ap-south-1.pooler.supabase.com:5432/postgres
```

> **Use the Session pooler (port 5432).** The *Direct connection* can't be reached
> from Render, and the *Transaction pooler* doesn't work with Handbook.

That's all for Supabase. You don't create any tables yourself: Handbook sets up
the database when the backend first starts.

---

## 3. Backend on Render

> **You'll get:** your backend address, like `https://handbook-api.onrender.com`.

### 3.1 Create the service

1. Click **New → Web Service**.
2. Connect GitHub and choose your Handbook repo.
3. Fill in the form:
   - **Name:** for example `handbook-api`
   - **Region:** the one nearest your Supabase region
   - **Branch:** `main`
   - **Root directory:** leave empty
   - **Runtime:** **Docker**
   - **Instance type:** any (see the note below)
4. Open **Advanced** and set **Health check path** to `/ready`.

> **About the Free instance.** It works, with two catches. It goes to sleep after
> 15 minutes without visitors, so the first page load after that takes about a
> minute while it wakes up. And while it sleeps, your tools don't sync on their
> own. **Starter** stays awake all the time.

### 3.2 Add the environment variables

Under **Environment Variables**, click **Add from .env** and paste the block
below. Then replace each value with your own.

```bash
DATABASE_URL=your-supabase-session-pooler-string

LLM_API_KEY=your-claude-key

EMBEDDING_BACKEND=remote
EMBEDDING_MODEL=jina-embeddings-v3
EMBEDDING_BASE_URL=https://api.jina.ai/v1
EMBEDDING_API_KEY=your-jina-key
RERANKER_BACKEND=remote
RERANKER_MODEL=jina-reranker-v3

AUTH_JWT_SECRET=your-first-secret
AUTH_ENCRYPTION_KEYS=your-second-secret

FRONTEND_URL=https://placeholder.vercel.app
API_CORS_ORIGINS=https://placeholder.vercel.app

EMAIL_SENDER=sendgrid
EMAIL_SENDGRID_API_KEY=your-sendgrid-key
EMAIL_SMTP_FROM=handbook@yourcompany.com

OWNER_NOTIFICATION_EMAIL=you@yourcompany.com
```

What these are for:

- **`DATABASE_URL`**: the Supabase string from step 2.
- **`LLM_API_KEY`**: your Claude key. Claude Haiku is used by default.
- **`EMBEDDING_*` and `RERANKER_*`**: search, powered by Jina. Copy these lines as
  they are; only the key is yours.
- **`AUTH_*`**: the two secrets from step 1.
- **`FRONTEND_URL` and `API_CORS_ORIGINS`**: your web app's address. You don't
  have it yet, so leave the placeholder; you'll fix it in step 4.
- **`EMAIL_*`**: how sign-in emails are sent. For Resend, use
  `EMAIL_SENDER=resend` and `EMAIL_RESEND_API_KEY` instead.
- **`OWNER_NOTIFICATION_EMAIL`**: your own email. New sign-ups come here for approval.

### 3.3 Optional extras

You can add these later, once everything works:

- **`REDIS_URL`**: keeps usage limits steady across restarts. Create a Render
  **Key Value** instance in the same region and paste its internal URL.
- **`LLM_AUX_ADAPTER`, `LLM_AUX_MODEL`, `LLM_AUX_API_KEY`**: a cheaper model for
  background work, for example `google`, `gemini-3.1-flash-lite` and a Gemini key.

Every other setting is optional and explained in `.env.example`.

### 3.4 Deploy and check

1. Click **Create Web Service**. The first build takes a few minutes.
2. Open **Logs**. You should see:
   ```
   Applying database schema and checking config...
   Starting API on port ...
   ```
3. Open `https://handbook-api.onrender.com/ready` in your browser. If the page
   loads without an error, the backend is running and connected to the database.

If a key or model is wrong, the log names it and the service stops. Fix the
variable and Render redeploys automatically.

---

## 4. Frontend on Vercel

> **You'll get:** your web app address, like `https://handbook-yourcompany.vercel.app`.

### 4.1 Create the project

1. Click **Add New → Project** and import your Handbook repo.
2. Next to **Root Directory**, click **Edit** and choose **`frontend`**.
3. Leave the build settings as they are.

> **Don't skip the root directory.** The web app lives in the `frontend` folder,
> not at the top of the repo.

### 4.2 Add the environment variables

```bash
NEXT_PUBLIC_API_BASE_URL=/api
API_PROXY_TARGET=https://handbook-api.onrender.com
```

- **`NEXT_PUBLIC_API_BASE_URL`**: tells the browser to call the web app's own address.
- **`API_PROXY_TARGET`**: your Render address. Vercel forwards those calls to it.

> **Keep `NEXT_PUBLIC_API_BASE_URL` set to `/api`.** If you put the Render address
> there, the browser calls a different site, the sign-in cookie isn't sent, and
> everyone appears signed out.

### 4.3 Deploy

Click **Deploy**. When it finishes, copy the address Vercel shows you.
To use your own domain, add it under **Settings → Domains**.

### 4.4 Point the backend at the web app

Go back to Render → your service → **Environment**, and replace the placeholders
with your Vercel address (no `/` at the end):

```bash
FRONTEND_URL=https://handbook-yourcompany.vercel.app
API_CORS_ORIGINS=https://handbook-yourcompany.vercel.app
```

Save, and Render redeploys.

> **This address must match exactly.** Handbook builds every sign-in link from it.

---

## 5. First sign-in

1. Open your Vercel address. Sign up with your work email and company name.
2. Check the inbox of `OWNER_NOTIFICATION_EMAIL`, and click **Approve**.
3. Open the sign-in link sent to your work email. You're now the company admin.
4. Click **Sources** in the side bar, connect a tool, and choose what to sync.
5. When the sync is done, ask a question about something in that tool.

**An answer with a source under it means everything works.**

---

## 6. Connect your tools

To let companies connect **Notion**, **Linear** or **GitHub**, and to turn on file
uploads with **Cloudinary** (without it, uploads are off), follow [cloud-tools-setup.md](cloud-tools-setup.md). It shows how
to create each app and which values to add to Render.

**Google Drive** and **Slack** need nothing from you: each company sets up its own
app in Handbook, under **Sources**.
