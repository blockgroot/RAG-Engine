# Installing Handbook

This guide takes you from an empty server to signing in to Handbook. After that, [CONNECTORS.md](CONNECTORS.md) connects your tools.

## Before you start

**A server**

- Linux with Docker Engine and the Docker Compose plugin (version 2.20 or later). Check with `docker compose version`.
- At least 2 CPUs, 4 GB of memory and 20 GB of disk. See [Sizing](#sizing) for larger companies.

**A web address**

- A domain or subdomain for Handbook, for example `handbook.yourcompany.com`, with a DNS record pointing at the server.
- Ports 80 and 443 open to the internet. Handbook gets its HTTPS certificate automatically, and Slack, Notion and Linear must be able to reach it.

**Accounts**

| What | Why |
| --- | --- |
| An API key for an AI model: Claude ([console.anthropic.com](https://console.anthropic.com)), OpenAI, Google Gemini, or any OpenAI-compatible service, including a model on your own server | Answers, charts and Agent mode. See [Choosing the AI model](#choosing-the-ai-model). |
| An API key for search: Jina ([jina.ai](https://jina.ai)), OpenAI, or another OpenAI-compatible embedding service | Search. See "Choosing an embedding model" below. |
| An SMTP server for sending email (or a SendGrid or Resend account, where outgoing SMTP is blocked) | Sign-in links, invites, scheduled reports and Ask a friend notes are sent by email |
| A username and token for our image registry | We send them with your license. You put them in `.env`. |

## 1. Get the install package

Download `handbook-selfhost-<version>.zip` from the latest release at [github.com/blockgroot/handbook-releases/releases](https://github.com/blockgroot/handbook-releases/releases), and unzip it on the server. For example, for version 1.0.0:

```sh
curl -LO https://github.com/blockgroot/handbook-releases/releases/download/v1.0.0/handbook-selfhost-1.0.0.zip
unzip handbook-selfhost-1.0.0.zip
```

This creates a `handbook` folder. Every command in these guides is run from inside it.

```
handbook/
├── install.sh   upgrade.sh   backup.sh
├── docker-compose.yml   Caddyfile   .env.example   VERSION
├── apps/        templates for your Slack and GitHub apps (install.sh fills in your domain)
└── docs/        these guides
```

## 2. Run the installer

The installer runs twice, with you filling in the settings in between.

> `.env` **is filled in by your own team.** It holds your API keys, passwords and the secrets that protect your data. We never need it, and nobody outside your company should see it, including us if we help you install.

**First run: create the settings file.**

```sh
cd handbook
./install.sh
```

It creates `.env`, readable only by you, with its four secrets already generated, and stops.

**Fill in** `.env`**.** Open it in any editor (for example `nano .env`) and fill in every value under **"Fill these in"**. The comments above each one say what it is, where to find it, and the choices you have:

| Section | What you enter |
| --- | --- |
| Your Handbook | The domain, your company's name, and your work email (you become the first admin) |
| AI model | The API key; for a provider other than Claude, also its name and the model |
| Search | The API key; for a service other than Jina, also its address and model |
| Email | Your SMTP server's host, username, password and from address (or `EMAIL_SENDER` and its API key) |
| Our image registry | The username and token we sent you |

Leave the tool sections empty for now; you fill them in when you connect each tool ([CONNECTORS.md](CONNECTORS.md)).

**Second run: start Handbook.**

```sh
./install.sh
```

It checks that nothing required is empty (and names anything that is), then:

1. writes your domain into the Slack and GitHub app templates (`apps/`);
2. logs in to our image registry, downloads the images and starts Handbook;
3. waits until Handbook is healthy (the first start takes a few minutes);
4. creates your company, with you as its admin, and prints your next steps.

If Handbook refuses to start, the installer shows why, for example a wrong API key. Fix it in `.env` and run `./install.sh` again. You can run it again at any time: it applies what is in `.env` and restarts Handbook.

> **Keep a copy of** `.env` **somewhere safe.** `AUTH_ENCRYPTION_KEYS` protects every connected tool's sign-in. If it is lost, every tool has to be connected again.

Installing by hand instead

1. `cp .env.example .env` and fill in every value under "Fill these in"; the file explains each one. Set `HANDBOOK_VERSION` to the version in `VERSION`.
2. Generate the four secrets once:
   ```sh
    openssl rand -hex 32                              # POSTGRES_PASSWORD, AUTH_JWT_SECRET, UPDATER_TOKEN (once each)
    openssl rand -base64 32 | tr '+/' '-_'            # AUTH_ENCRYPTION_KEYS
   ```
3. Copy `apps/templates/slack-manifest.yml` and `apps/templates/github-app.html` into `apps/`, replacing `HANDBOOK_DOMAIN` in them with your domain.
4. Log in to our registry with the username and token we sent you (`docker login ghcr.io`), then run `docker compose up -d`.
5. Once `api` is healthy, create your company:
   ```sh
    docker compose exec api python scripts/create_company.py "Your Company" you@yourcompany.com
   ```



## 3. If Handbook does not start

Check the services:

```sh
docker compose ps
```

All seven services (`caddy`, `web`, `api`, `worker`, `updater`, `db`, `redis`) should show `running`, and `api` should show `healthy`. `redis` runs Valkey and holds only the rate-limit counts, so it needs no backup.

If `api` keeps restarting, its log names the problem:

```sh
docker compose logs api
```

Handbook checks its settings when it starts and stops with a message when something is wrong. Some examples:

- `LLM check: FAILED ...` means the AI model's key or model name is wrong.
- `Embedding check: FAILED ...` means the embedding model does not fit (see below).
- A line naming `AUTH_JWT_SECRET` or `AUTH_ENCRYPTION_KEYS` means a generated secret was changed or removed. Put back the value from your copy of `.env`.

## 4. Sign in

1. Open `https://<your domain>` and enter the work email you set as `HANDBOOK_ADMIN_EMAIL` in `.env`.
2. Open the sign-in link that arrives by email. You are in as your company's admin.

There is no public sign-up page: your Handbook holds only your company. Colleagues join when an admin invites them under **People**. Your email's domain becomes your company's: only addresses at exactly that domain can be invited, or set as someone's new sign-in email. A subdomain counts as another domain.

## 5. Get Handbook ready for your company

Follow [CHECKLIST.md](CHECKLIST.md): a checklist for connecting your tools ([CONNECTORS.md](CONNECTORS.md)), checking the answers, deciding who sees what, and inviting your colleagues. If we installed Handbook for you, its last section removes our access.

## Everyday commands

Run these from the Handbook folder.

| To | Run |
| --- | --- |
| See if everything is running | `docker compose ps` |
| Read the logs | `docker compose logs --tail 100 api worker` (add `-f` to follow) |
| Apply a change you made in `.env` | `docker compose up -d` |
| Stop Handbook (data is kept) | `docker compose stop` |
| Start it again | `docker compose up -d` |
| Back up | `./backup.sh` ([BACKUP.md](BACKUP.md)) |
| Upgrade | `./upgrade.sh <version>` ([UPGRADE.md](UPGRADE.md)) |
| Remove Handbook but keep the data | `docker compose down` |
| Remove Handbook **and delete all its data** | `docker compose down -v` (cannot be undone; back up first) |

Handbook starts again by itself after a server restart.

## Sizing

An **estimate**, not a measurement. Pick the row that fits the larger of your two numbers.

| Size | People | Indexed text | Chunks | CPU | Memory | Disk |
| --- | --- | --- | --- | --- | --- | --- |
| Small | up to 50 | up to 100 MB | up to 100,000 | 2 | 4 GB | 20 GB |
| Medium | up to 250 | up to 500 MB | up to 500,000 | 4 | 8 GB | 60 GB |
| Large | up to 1,000 | up to 2 GB | up to 2 million | 8 | 16 GB | 150 GB |

**How it was estimated**
- The AI model, embeddings and ranking are remote services, so the server runs only the seven services in `docker-compose.yml`. Only `redis` has a memory cap (256 MB).
- A chunk is about 1 KB of text (256 tokens; at most 4,000 characters).
- Per chunk, the database holds about 10 KB: the vector (`halfvec(1024)`, about 2 KB), the text and its full-text index (about 3 KB), and the vector index (about 2.5 KB), plus row overhead. 100,000 chunks is about 1 GB.
- Memory: the services need about 2–3 GB; the rest keeps the vector index in memory, so searches stay fast.
- Disk: the database, the images (a few GB), and a week of daily backups in `backups/` ([BACKUP.md](BACKUP.md)).

**What to watch**

| Watch | Command | Act when |
| --- | --- | --- |
| Disk | `df -h` | Over 70% full: delete old backups or add disk |
| Database size | `docker compose exec db psql -U handbook -d handbook -c "SELECT pg_size_pretty(pg_database_size('handbook'))"` | It nears the next row's figures |
| Memory | `docker stats --no-stream` | `db` and the server stay near the limit, or searches get slow |

## Choosing the AI model

Set in `.env`, under **AI model**. Run `docker compose up -d` after a change. Handbook checks the key and model when it starts.

| Variable | What it is |
| --- | --- |
| `LLM_API_KEY` | The provider's API key |
| `LLM_ADAPTER` | The provider: empty or `anthropic` (Claude), `openai`, `google`, `groq`, `mistral`, `deepseek`, `xai`, `together`, `fireworks`, `cerebras`, `cohere`, `openrouter`, `nvidia`, `perplexity`, or `custom` |
| `LLM_BASE_URL` | Only with `custom`: the service's address, usually ending in `/v1` |
| `LLM_MODEL` | The model, as the provider names it. Empty: `claude-haiku-5-5` |
| `LLM_REASONING_EFFORT` | `low` for a reasoning model, or answers can come back empty. Leave empty for Claude |

**Recommended:** Claude. Handbook is tuned and tested with it.
- `claude-haiku-5-5` (the default).
- `claude-sonnet-5-5` for stronger answers, at about 20 times the price.
- Other providers work, but charts and Agent mode need a strong model.

**Background model** (reading documents as they sync, naming topics, checking questions). Without these it uses the main key and model.

| Variable | What it does |
| --- | --- |
| `LLM_AUX_MODEL` | Another model on the same key |
| `LLM_AUX_ADAPTER` + `LLM_AUX_API_KEY` | Its own provider and key, so it has its own quota. Set both or neither. `custom` also needs `LLM_AUX_BASE_URL` |
| `LLM_MAX_RPM` | Requests a minute your plan allows (default 15). Raise it on a paid plan, or the first sync is slow |

Changing `LLM_MODEL`? Also add it to the [limits](#limits-on-ai-use).

**Embedding model:** see [Choosing an embedding model](#choosing-an-embedding-model).

**The company's own key:** an admin can also add a provider key under **Model** (sidebar) and choose which of its models people can pick (at most 20), with that key's own limits. Answers on it don't count against the limits in `.env`.

## Choosing an embedding model

Handbook turns your documents into vectors (lists of numbers) to search them. It uses Jina's `jina-embeddings-v3` unless you choose another model.

You can use **any** OpenAI-compatible embedding service, including a model running on your own server, by setting `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL` and `EMBEDDING_API_KEY` in `.env`. One rule applies: **Handbook's database stores vectors of 1024 numbers.**

| Your model | What to do |
| --- | --- |
| Returns 1024 numbers (Jina v3, BGE-M3, ...) | Nothing more |
| Can shorten its vectors on request (OpenAI `text-embedding-3`, Cohere v4, ...) | Also set `EMBEDDING_SEND_DIMENSIONS=true` |
| Returns another size | See "Changing the embedding size" |

Handbook checks this every time it starts. If the sizes differ, it refuses to start and names both sizes, rather than failing later in the middle of a sync.

**Choose before your first sync.** Vectors from two different models cannot be compared, so changing the model later means syncing every document again.

### Changing the embedding size

Changing the database's vector size is not a self-service step yet. Contact us **before your first sync** and we will give you the steps for your version.

## Limits on AI use

With a Claude key, people answer with Claude Haiku 5.5: it is the default, and the only model in the chat's model menu. Handbook limits how much each person and the company can use it. The limits are on by default and are set in `.env`:

| Setting | Default | What it limits |
| --- | --- | --- |
| `AI_PERSON_DOLLARS_PER_DAY` | `0.50` | Dollars a day per person, whichever model answers |
| `AI_COMPANY_DOLLARS_PER_DAY` | `3.30` | Dollars a day for the whole company |
| `AI_TOKEN_LIMITS` | 60,000 input and 8,000 output tokens a minute per person; 400,000 and 40,000 for the company; for Claude Haiku 5.5 and Claude Sonnet 5.5 | Tokens a minute, per model |
| `AI_PRICES` | Claude Haiku 5.5: $0.10 / $0.50; Claude Sonnet 5.5: $2 / $10 (per million input / output tokens) | What each model costs, to count the dollars |

`AI_TOKEN_LIMITS` is written per model, separated by commas: `model=person_in:person_out:company_in:company_out`, for example `claude-haiku-5-5=60000:8000:400000:40000`. `AI_PRICES` is written the same way: `model=input:output`, in dollars per million tokens.

A question is refused once one of these runs out, and allowed again as it refills. The ring beside the model menu shows how much of the day's budget is left. Set a dollar limit to `0` to turn it off. Raise them to fit your own plan with your AI provider, then run `docker compose up -d`.

Background work is not counted. A model missing from `AI_PRICES` is not counted in dollars, and one missing from `AI_TOKEN_LIMITS` has no token limit: if you set `LLM_MODEL` to another model, add it to both.

A company's own key under **Model** has its own limits: see [Choosing the AI model](#choosing-the-ai-model).

## Current limitations

- **Chat file uploads** need Cloudinary: fill in the `CLOUDINARY_`* settings. Without them, uploads are off and people are told to ask their admin.
- **Only GitHub.com** is supported, not GitHub Enterprise Server.
- **Cleanup** checks Google Drive and Notion only. Moving a Notion page to Trash needs **Update content** on your Notion integration ([Connecting your tools](CONNECTORS.md#notion)).
- **Slack, Notion and Linear send live updates over the internet,** so Handbook must be reachable at its public address. Without that, your tools are still synced on a schedule, but the Slack bot cannot answer questions, Agent mode's Slack buttons do nothing, and Ask a friend cannot tell people that a colleague replied.
