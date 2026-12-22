# Setting up tools for Handbook Cloud

Creates the apps for **Notion**, **Linear**, **GitHub** and **Cloudinary**. Do this after
[cloud-setup-guide.md](cloud-setup-guide.md). Set up only the tools you'll use.

1. [Before you start](#1-before-you-start)
2. [Notion](#2-notion)
3. [Linear](#3-linear)
4. [GitHub](#4-github)
5. [Cloudinary (uploads)](#5-cloudinary-uploads)
6. [Google Drive and Slack](#6-google-drive-and-slack)
7. [Check everything works](#7-check-everything-works)

---

## 1. Before you start

- Create **one app per tool**. Every company connects through it.
- Every address below starts with your **web app** address, e.g.
  `https://handbook-yourcompany.vercel.app`. Replace it with yours.
- **To add a value to Render:** your service → **Environment** → add → **Save** (it redeploys).
- Copy each secret as soon as it's shown. Several tools show it only once.

---

## 2. Notion

1. [notion.so/profile/integrations](https://www.notion.so/profile/integrations) → **New integration**.
2. Type **Public (OAuth)**, not Internal.
3. Name, company name, website.
4. **Redirect URI:** `https://handbook-yourcompany.vercel.app/api/auth/notion/callback`
5. **Capabilities:** **Read content**, **Read user information including email addresses** and **Update content** (used only by Cleanup's **Move to Trash**, with the reviewer's own Notion sign-in). Leave Insert off.
6. Save. Copy to Render:
   - **OAuth client ID** → `NOTION_CLIENT_ID`
   - **OAuth client secret** → `NOTION_CLIENT_SECRET`
7. **Webhooks** → add `https://handbook-yourcompany.vercel.app/api/webhooks/notion` with page and database events.
8. Get the verification token:
   - **Paid Render:** **Shell** → `python scripts/notion_webhook_token.py`
   - **Free Render:** on your computer, put `DATABASE_URL` and `AUTH_ENCRYPTION_KEYS` from Render into `.env`, run `python scripts/notion_webhook_token.py`, then delete both lines.
9. Paste the token into Notion → **Verify**. (No token? Delete and re-add the webhook.)

> Notion has no per-page permissions: every page shared with the integration is readable by everyone in that company.

---

## 3. Linear

1. Linear → **Settings → API → OAuth applications → New**.
2. Name, company name, website.
3. **Callback URL:** `https://handbook-yourcompany.vercel.app/api/auth/linear/callback`
4. Turn on **Public**.
5. Turn on **Webhooks**:
   - **URL:** `https://handbook-yourcompany.vercel.app/api/webhooks/linear`
   - **Events:** **Issues** and **Comments**
6. Copy to Render:
   - **Client ID** → `LINEAR_CLIENT_ID`
   - **Client secret** → `LINEAR_CLIENT_SECRET`
   - **Webhook signing secret** → `LINEAR_WEBHOOK_SECRET`

---

## 4. GitHub

1. Your GitHub organization → **Settings → Developer settings → GitHub Apps → New GitHub App**.
2. **Name:** unique, e.g. "Handbook for Your Company". **Homepage URL:** your web app.
3. **Callback URLs** (both, in this order):
   ```
   https://handbook-yourcompany.vercel.app/api/auth/github/callback
   https://handbook-yourcompany.vercel.app/api/act/mcp/callback
   ```
4. Tick **Request user authorization (OAuth) during installation**.
5. **Webhook → Active:** off.
6. **Repository permissions:** Metadata, Contents, Pull requests: **Read-only**. Issues: **Read and write**.
7. **Where can it be installed:** **Any account** → **Create GitHub App**.
8. Copy to Render:
   - App name in the page address (`.../settings/apps/<name>`) → `GITHUB_APP_SLUG`
   - **Client ID** → `GITHUB_CLIENT_ID`
   - **Generate a new client secret** → `GITHUB_CLIENT_SECRET`
   - **Generate a private key** → `GITHUB_APP_PRIVATE_KEY`: paste the whole `.pem` file, including the `BEGIN`/`END` lines, then delete the file.

Each person then links their own account (**Account → Link GitHub**) to get answers from private repos.

---

## 5. Cloudinary (uploads)

Without it, uploads are off and the attach button is hidden.

1. Sign up at [cloudinary.com](https://cloudinary.com) → **Dashboard** (or **Settings → API Keys**).
2. Copy to Render:
   - **Cloud name** → `CLOUDINARY_CLOUD_NAME`
   - **API Key** → `CLOUDINARY_API_KEY`
   - **API Secret** → `CLOUDINARY_API_SECRET`

---

## 6. Google Drive and Slack

Each company creates its own Google and Slack apps in Handbook
(**Sources → Your company's apps**; see the [admin guide](syvora-admin-guide.md), Parts 3–4).
Agent mode uses Slack's and Google's own MCP servers through those same apps: nothing to set
on Render for it (`HANDBOOK_MCP_URL` is gone; remove it if it is set).

Your one step, so Drive changes arrive in minutes:

- Render → **Environment** → `DRIVE_PUSH_BASE_URL` = your web app address + `/api`, e.g.
  `https://handbook-yourcompany.vercel.app/api` (no `/` at the end).

Cleanup's **Move to Trash** asks each reviewer for full Drive access (`drive`) through the
company's own Google app. Nothing to add: the app is **Internal**, so Google needs no review,
and it uses the same redirect URI as connecting Drive.

---

## 7. Check everything works

In a test company, after Render redeploys:

1. **Sources** → connect each tool with a small scope; wait for the sync.
2. Ask one known question per tool. Each answer links the right source.
3. Edit a Notion page, a Linear issue and a Drive file. Within minutes, the answer updates.
4. Attach a file in chat. It uploads.
5. **Account → Link GitHub**, then ask about a private repo you can open.
