# Deploying Handbook Cloud

Handbook runs on **Supabase** (database), **Render** (backend) and **Vercel** (web app).
Set them up in this order: each step gives an address the next one needs.

1. [Get ready](#1-get-ready)
2. [Supabase](#2-supabase)
3. [Render](#3-render)
4. [Vercel](#4-vercel)
5. [First sign-in](#5-first-sign-in)
6. [Connect your tools](#6-connect-your-tools)

---

## 1. Get ready

1. Create accounts on **supabase.com**, **render.com** and **vercel.com** (sign up with GitHub).
2. Put the Handbook repo in your GitHub: **Fork** it, or create a repo and push the copy you were given.
3. Get three keys:
   - **Claude:** console.anthropic.com → **API keys**
   - **Jina:** jina.ai → **API**
   - **Email:** a SendGrid or Resend API key, plus a verified "from" address
4. Make two secrets on your computer and save them:
   ```bash
   openssl rand -hex 32
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
   > Keep the second one safe. If you lose it, every tool must be reconnected.

---

## 2. Supabase

1. **New project** → name, strong password (save it), region nearest your users.
2. When it's ready: **Connect** → **Session pooler**.
3. Copy the string and replace `[YOUR-PASSWORD]`:
   ```
   postgresql://postgres.abcd1234:PASSWORD@aws-0-ap-south-1.pooler.supabase.com:5432/postgres
   ```

> Use the **Session pooler (port 5432)**, not Direct connection or Transaction pooler.
> No tables to create: Handbook sets up the database on first start.

---

## 3. Render

1. **New → Web Service** → connect GitHub → pick your repo.
2. Set:
   - **Region:** nearest your Supabase region
   - **Branch:** `main`
   - **Runtime:** **Docker**
   - **Instance:** **Starter** (Free sleeps after 15 min and stops syncing)
   - **Advanced → Health check path:** `/ready`
3. **Environment Variables → Add from .env**, paste, and fill in your values:
   ```bash
   DATABASE_URL=your-supabase-string             # step 2
   LLM_API_KEY=your-claude-key

   EMBEDDING_BACKEND=remote
   EMBEDDING_MODEL=jina-embeddings-v3
   EMBEDDING_BASE_URL=https://api.jina.ai/v1
   EMBEDDING_API_KEY=your-jina-key
   RERANKER_BACKEND=remote
   RERANKER_MODEL=jina-reranker-v3

   AUTH_JWT_SECRET=your-first-secret
   AUTH_ENCRYPTION_KEYS=your-second-secret

   FRONTEND_URL=https://placeholder.vercel.app    # fixed in step 4
   API_CORS_ORIGINS=https://placeholder.vercel.app

   EMAIL_SENDER=sendgrid                          # or resend + EMAIL_RESEND_API_KEY
   EMAIL_SENDGRID_API_KEY=your-sendgrid-key
   EMAIL_SMTP_FROM=handbook@yourcompany.com

   OWNER_NOTIFICATION_EMAIL=you@yourcompany.com   # approves new sign-ups
   ```
4. **Create Web Service**. When the build finishes, open `https://<your-service>.onrender.com/ready`: it should load without an error.

If a value is wrong, **Logs** names it. Fix it and Render redeploys.

**Optional, later:** `REDIS_URL` (a Render **Key Value** instance's internal URL), and
`LLM_AUX_ADAPTER` / `LLM_AUX_MODEL` / `LLM_AUX_API_KEY` for a cheaper background model.
Everything else is in `.env.example`.

---

## 4. Vercel

1. **Add New → Project** → import your repo.
2. **Root Directory → Edit → `frontend`**. (Required.)
3. Environment variables:
   ```bash
   NEXT_PUBLIC_API_BASE_URL=/api
   API_PROXY_TARGET=https://<your-service>.onrender.com
   ```
   > Keep `NEXT_PUBLIC_API_BASE_URL` as `/api`. The Render address there signs everyone out.
4. **Deploy** and copy the address. (Own domain: **Settings → Domains**.)
5. Render → **Environment** → replace the placeholders with that address, no `/` at the end:
   ```bash
   FRONTEND_URL=https://handbook-yourcompany.vercel.app
   API_CORS_ORIGINS=https://handbook-yourcompany.vercel.app
   ```
   It must match exactly: sign-in links are built from it.

---

## 5. First sign-in

1. Open the Vercel address → sign up with your work email and company name.
2. In the `OWNER_NOTIFICATION_EMAIL` inbox, click **Approve**.
3. Open the sign-in link in your work email. You're the admin.
4. **Sources** → connect a tool → choose what to sync.
5. Ask about something in it. **An answer with a source under it means it works.**

---

## 6. Connect your tools

- **Notion, Linear, GitHub** and **Cloudinary** (uploads are off without it): [cloud-tools-setup.md](cloud-tools-setup.md).
- **Google Drive** and **Slack:** each company creates its own app under **Sources**.
