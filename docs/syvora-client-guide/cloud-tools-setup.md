# Setting up tools for Handbook Cloud

How to create the apps that let Handbook connect to **Notion**, **Linear** and
**GitHub**, and how to set up **Cloudinary** for file uploads.

Do this after Handbook is deployed (see [cloud-setup-guide.md](cloud-setup-guide.md)).
You only need the tools you plan to use.

**Contents**

1. [Before you start](#1-before-you-start)
2. [Notion](#2-notion)
3. [Linear](#3-linear)
4. [GitHub](#4-github)
5. [Cloudinary (required for file uploads)](#5-cloudinary-required-for-file-uploads)
6. [Google Drive and Slack](#6-google-drive-and-slack)
7. [Check everything works](#7-check-everything-works)

---

## 1. Before you start

### How it works

You create **one app per tool**. Every company that uses your Handbook connects
through that same app. Each tool gives you an ID and a secret, which you add to
your **Render** service as environment variables.

### Your two addresses

You'll paste these addresses into each tool. Replace the examples with yours:

- **Web app (Vercel):** `https://handbook-yourcompany.vercel.app`
- **Backend (Render):** `https://handbook-api.onrender.com`

Almost every address uses the **web app** address followed by `/api/...`.

### Adding values to Render

1. Open your service on Render → **Environment**.
2. Add each variable and its value.
3. Click **Save**. Render redeploys on its own, which takes a few minutes.

> **Copy secrets as soon as you see them.** Several tools show a secret only once.
> If you miss it, you'll have to make a new one.

---

## 2. Notion

> **You'll get:** `NOTION_CLIENT_ID` and `NOTION_CLIENT_SECRET`

### 2.1 Create the integration

1. Go to [notion.so/profile/integrations](https://www.notion.so/profile/integrations) → **New integration**.
2. Type: **Public (OAuth)**, not Internal (API token).
3. Fill in the name, company name and website.
4. **Redirect URIs:** `https://handbook-yourcompany.vercel.app/api/auth/notion/callback`
5. **Capabilities:** turn on **Read content**, **Read user information including email addresses** and **Update content**. Update is used only by Cleanup's **Move to Trash**, when a reviewer signs in with their own Notion account. Leave Insert off (Agent mode writes through Notion's own sign-in, not this integration).
6. Save.

### 2.2 Copy the keys to Render

- **OAuth client ID** → `NOTION_CLIENT_ID`
- **OAuth client secret** → `NOTION_CLIENT_SECRET`

### 2.3 Webhook (required)

1. Integration → **Webhooks** → add `https://handbook-yourcompany.vercel.app/api/webhooks/notion`, with page and database events.
2. Get the verification token:
   - **Paid Render:** Render → **Shell** → `python scripts/notion_webhook_token.py`
   - **Free Render:** on your computer, add `DATABASE_URL` and `AUTH_ENCRYPTION_KEYS` from Render → **Environment** to `.env`, run `python scripts/notion_webhook_token.py`, then delete both lines.
3. Paste the token into Notion's **Verify** form.

No token? Delete and re-add the subscription in Notion.

> **About Notion permissions.** Notion doesn't tell Handbook who can see each
> page. Anything a company shares with the integration can be found by everyone
> in that company.

---

## 3. Linear

> **You'll get:** `LINEAR_CLIENT_ID`, `LINEAR_CLIENT_SECRET` and `LINEAR_WEBHOOK_SECRET`

### 3.1 Create the OAuth application

1. Linear → **Settings → API → OAuth applications → New**.
2. Fill in the name, company name and website.
3. **Callback URL:** `https://handbook-yourcompany.vercel.app/api/auth/linear/callback`
4. Turn on **Public**.

### 3.2 Webhook (required)

1. In the same application, turn on **Webhooks**.
2. **URL:** `https://handbook-yourcompany.vercel.app/api/webhooks/linear`
3. **Events:** at least **Issues** and **Comments**.

### 3.3 Copy the keys to Render

- **Client ID** → `LINEAR_CLIENT_ID`
- **Client secret** → `LINEAR_CLIENT_SECRET`
- **Webhook signing secret** → `LINEAR_WEBHOOK_SECRET`

---

## 4. GitHub

> **You'll get:** `GITHUB_APP_SLUG`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` and `GITHUB_APP_PRIVATE_KEY`

GitHub uses a **GitHub App**, not an OAuth app. Each company installs it on the
repositories it wants Handbook to read.

### 4.1 Create the GitHub App

1. Go to GitHub → your organization's **Settings → Developer settings → GitHub
   Apps → New GitHub App**. (Or your personal account's **Settings** if it
   isn't under an organization.)
2. **GitHub App name:** something unique, such as "Handbook for Your Company".
3. **Homepage URL:** your web app address.
4. **Callback URLs.** Add both, in this order:
   ```
   https://handbook-yourcompany.vercel.app/api/auth/github/callback
   https://handbook-yourcompany.vercel.app/api/act/mcp/callback
   ```
   The second is for Agent mode.
5. Turn on **Request user authorization (OAuth) during installation**.
6. **Webhook:** turn **Active** off. Handbook doesn't use GitHub webhooks.
7. **Permissions → Repository permissions:**
   - **Metadata:** Read-only
   - **Contents:** Read-only
   - **Pull requests:** Read-only
   - **Issues:** Read and write (only used by Agent mode to create issues)
8. **Where can this GitHub App be installed?** Choose **Any account**, so other
   companies can install it.
9. Click **Create GitHub App**.

### 4.2 Copy the keys to Render

On the App's page:

- **The App's name in the page address** (`.../settings/apps/<name>`) → `GITHUB_APP_SLUG`
- **Client ID** → `GITHUB_CLIENT_ID`
- **Generate a new client secret** → `GITHUB_CLIENT_SECRET` (shown once)
- **Generate a private key** → `GITHUB_APP_PRIVATE_KEY`

The private key downloads as a `.pem` file. Open it in a text editor, and paste
the **whole contents**, including the `BEGIN` and `END` lines, as the value on
Render.

> **Keep the `.pem` file safe, or delete it** once it's on Render. Anyone with it
> can act as your App.

### 4.3 After connecting

Each person links their own GitHub account in Handbook (**Account → Link GitHub**).
Handbook only answers about a private repository for people whose GitHub account
can open it.

---

## 5. Cloudinary (required for file uploads)

> **You'll get:** `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY` and `CLOUDINARY_API_SECRET`

Without these, file uploads are off: the attach button is hidden and people are told to ask their admin.

1. Sign up at [cloudinary.com](https://cloudinary.com).
2. **Dashboard** (or **Settings → API Keys**).
3. Copy to Render:
   - **Cloud name** → `CLOUDINARY_CLOUD_NAME`
   - **API Key** → `CLOUDINARY_API_KEY`
   - **API Secret** → `CLOUDINARY_API_SECRET`

---

## 6. Google Drive and Slack

You don't create these apps: **each company creates its own** Google and Slack app
in Handbook (**Sources → Your company's apps**), following its
[admin guide](syvora-admin-guide.md) (Parts 3 and 4).
Agent mode uses Slack's and Google's own MCP servers through those same apps: nothing to set
on Render for it (`HANDBOOK_MCP_URL` is gone; remove it if it is set).

You set one value, so Drive changes arrive in minutes instead of at the hourly check:

1. Copy your web app address: Vercel → your project → **Domains** (the same value
   as `FRONTEND_URL` on Render).
2. Add `/api` to the end.
3. Render → **Environment** → add `DRIVE_PUSH_BASE_URL` with that value, for example
   `https://handbook-yourcompany.vercel.app/api`. No slash at the end.

Nothing to register with Google: Handbook sets up the Drive notifications itself
once a company connects Drive.

Slack needs nothing from you: its events address is built into each company's app.

Cleanup's **Move to Trash** asks each reviewer for full Drive access (`drive`) through the
company's own Google app. Nothing to add: the app is **Internal**, so Google needs no review,
and it uses the same redirect URI as connecting Drive.

---

## 7. Check everything works

After Render redeploys, in a test company:

1. **Sources** → **Connect** each tool, pick a small scope, wait for the sync to finish.
2. Ask one question per tool that you know the answer to. Each answer links the right source.
3. Edit a Notion page, a Linear issue and a Drive file. Ask again within a few minutes: the answer is updated.
4. Attach a file in chat. It uploads (Cloudinary works).
5. **Account → Link GitHub**, then ask about a private repository you can open.
