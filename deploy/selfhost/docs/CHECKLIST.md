# Checklist After Installing Handbook

Handbook is installed and you can sign in as its admin. This checklist takes you from there to your colleagues using it. Work through it in order; most steps take a few minutes. If we installed Handbook for you, also complete section 8.

## 1. Check the installation

- [ ] `https://<your domain>` opens with a valid certificate, and you can sign in.
- [ ] `docker compose ps` shows all seven services running, and `api` as `healthy`.
- [ ] A sign-in link reached your inbox, not spam. If it went to spam, ask your mail team to allow the sending address.
- [ ] `https://<your domain>` is reachable from the internet, not only from your network, if you use Slack, Notion or Linear: their events (the Slack bot, Agent mode's Slack buttons, Ask a friend's reply notices, live updates) come in from outside.
- [ ] A daily backup is scheduled, and the backups are copied off the server ([BACKUP.md](BACKUP.md)).
- [ ] A copy of `.env` is kept somewhere safe, apart from the backups.

## 2. Connect your tools

For each tool your company uses, follow [CONNECTORS.md](CONNECTORS.md), then connect it from **Sources**.

- [ ] **Slack:** pick the channels Handbook reads. To use the bot in a channel, invite it there (`/invite @Handbook`). It can only read and answer in channels it has been added to.
- [ ] **Google Drive:** pick the folder Handbook reads. Connect with an account that can open everything in that folder.
- [ ] **Notion:** choose the pages to share with Handbook when Notion asks. Pages you do not share are not read.
- [ ] **Linear:** pick the teams Handbook reads.
- [ ] **GitHub:** install the app on the repositories Handbook may read.
- [ ] **Slack app:** Event Subscriptions shows **Verified**, and the app has the user scopes `im:history` and `files:read` and the user event `message.im` (Ask a friend). For Agent mode, **Agents → Slack Model Context Protocol (MCP) Server** is **On** and **Manage Distribution** is off. The template in `apps/` sets all of this.
- [ ] **Google Cloud project:** besides the Drive, Docs and Sheets APIs, the **Drive MCP**, **Docs MCP** and **Sheets MCP** APIs are enabled, if you will use Agent mode with Google ([CONNECTORS.md](CONNECTORS.md), Google Drive, step 2).
- [ ] **Notion live updates (optional):** the webhook subscription is verified ([CONNECTORS.md](CONNECTORS.md), Notion).
- [ ] Each tool's first sync has finished. The bell at the top shows any tool that failed or still needs setting up.

Only connect what people should be able to ask about. Handbook follows each tool's own sharing where the tool reports it: a Drive file, a private Slack channel, a private Linear team or a private GitHub repository is answered only for people who can open it there. **Notion does not report who can see a page,** so everything you share with Handbook from Notion can be found by everyone in the company (or the space it is connected to).

## 3. Try it yourself

- [ ] Ask a few questions whose answers you know, one for each connected tool, and check that each answer cites the right document.
- [ ] Ask something that is not in your tools, and check that Handbook says it could not find an answer rather than guessing.
- [ ] In Slack, mention the bot in a channel it was invited to, and send it a direct message.
  The bot answers only people whose Slack email has a Handbook account; invite yours under **People** if it uses another address.
- [ ] Ask in **Chart mode** for a chart of something your tools record (for example issues closed per week), and check the numbers look right.
- [ ] **Ask a friend:** after a "No answer found", send the note to a colleague by Slack (you press **Connect Slack** once) and by email. Check the colleague receives it, that their Slack reply shows in your bell, and that a shared answer appears on **Colleague answers** for you to approve.

## 4. Decide who sees what

- [ ] **Company-wide or spaces.** Tools connected in **Sources** are for the whole company. For a team that needs its own private area (HR, leadership, a project), create a **space**: it has its own members and its own connected tools, and sees only its own content.
- [ ] **Space owners.** Make one person the owner of each space. Owners invite members and connect the space's tools.

## 5. Choose your settings

- [ ] **AI model:** Handbook answers with the model and key set in `.env` (`LLM_API_KEY`, and `LLM_ADAPTER`/`LLM_MODEL` for a provider other than Claude). With a Claude key and no `LLM_MODEL`, that is Claude Haiku 5.5. **Model** in the sidebar lets you add a model on the company's own key for your team's chat answers, with its own limits; this is optional.
- [ ] **Background AI work:** if your AI plan allows more than 15 requests a minute, set `LLM_MAX_RPM` in `.env`, or the first sync of a large tool is slow ([.env.example](../.env.example), "Optional").
- [ ] **Limits on AI use:** check the daily dollar and per-minute token limits fit your plan with your AI provider ([INSTALL.md](INSTALL.md), "Limits on AI use"). They are on by default.
- [ ] **Agent mode** (Handbook carrying out actions in your tools, such as posting a Slack message or creating an issue): off until you turn it on. When you add a tool, its search and read actions and its everyday writes (send a message, create or update a doc, sheet, page or issue) start on; delete-type actions start off. Each write needs the person to approve a card before it runs, and you change any of it under **Actions** in the sidebar. In Slack, `agent …` works once it is on; plain-word requests in DMs and channels have their own switches there. Space owners can switch tools off for their space. Slack and Google tools are Slack's and Google's own MCP servers; their search tools start on as **Read** so people can name a channel or a file. Leave it off if you are not ready for it.
- [ ] **Colleague answers:** decide who reviews answers shared through Ask a friend. Company-wide ones wait for an admin on **Colleague answers** (sidebar); a space's wait for its owner on the space's page. Nothing is used in answers until approved.

## 6. Invite your colleagues

There is no public sign-up page: people join when an admin invites them.

- [ ] Invite colleagues from **People**. Each gets an email with a sign-in link. Start with a small group if you prefer. Only addresses at your company's email domain (the first admin's) can be invited.
- [ ] Make at least one more person an admin, so you are not the only one who can manage Handbook.
- [ ] Ask everyone with access to private GitHub repositories, admins included, to link their GitHub account (**Account → Link GitHub**). Until they do, Handbook answers them "No answer found" about those repositories.
- [ ] Invite people with the same email they use in Slack, so the Slack bot recognises them.
- [ ] Tell people where Handbook is, and that they can also ask in Slack.

## 7. Keep it running

| How often | What |
| --- | --- |
| Weekly | Look at the bell. It shows tools that stopped syncing, and topics several people could not get answered, which point to documents that are missing or out of date. |
| Weekly | Approve or reject answers waiting on **Colleague answers**. |
| Each new version | Read the release notes and run `./upgrade.sh` ([UPGRADE.md](UPGRADE.md)). |
| When someone leaves | Remove them in **People**. Their access ends at once. |
| Monthly | Check that recent backups exist and that the disk is not filling up (`df -h`). |

## 8. If we installed Handbook for you: remove our access

Once setup is finished, use this section to make sure we can no longer reach your server, your tools or your data. Skip it if your own team installed Handbook.

If you keep us on a support plan, keep only the access that plan names, and remove everything else here.

### 8.1 The server

- [ ] Remove the SSH key(s) we used from `~/.ssh/authorized_keys` for every user we logged in as.
- [ ] Delete any user account created for us on the server.
- [ ] Remove any firewall or VPN rule opened for us, such as SSH from our IP address.
- [ ] If Handbook runs in your cloud account (AWS, Google Cloud, Azure), delete the users, roles or access keys you gave us, and check your cloud's audit log for anything else created under them.

### 8.2 Your tools

During setup we may have been given admin rights to create Handbook's apps. In each tool you connected:

- [ ] **Slack:** remove us from the workspace or downgrade us from admin, and remove us as a collaborator on the Handbook app (app settings, **Collaborators**).
- [ ] **GitHub:** remove us from the organization, and from the Handbook GitHub App's managers if we were added.
- [ ] **Google:** remove us from the Google Cloud project that holds Handbook's sign-in client (**IAM**), and from any Workspace admin role.
- [ ] **Notion:** remove us from the workspace, or from the integration's owners.
- [ ] **Linear:** remove us from the workspace, or downgrade us from admin.

### 8.3 Handbook itself

- [ ] On Handbook's admin page, remove any account we used, so only your people remain.

### 8.4 Secrets we may have seen

We do not keep copies of your `.env` or your keys. If your security policy says to change any secret someone outside your company has seen, change these. After editing `.env`, run `docker compose up -d`.

| Secret | How to change it | What happens |
| --- | --- | --- |
| `AUTH_JWT_SECRET` | Set a new value: `openssl rand -hex 32` | Everyone is signed out and signs in again. Nothing else changes. |
| Connector app secrets (`SLACK_CLIENT_SECRET`, `SLACK_SIGNING_SECRET`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_CLIENT_SECRET`, `GOOGLE_CLIENT_SECRET`, `NOTION_CLIENT_SECRET`, `LINEAR_CLIENT_SECRET`, `LINEAR_WEBHOOK_SECRET`) | Regenerate each in the tool's app settings and put the new value in `.env` | Connected tools keep working |
| `LLM_API_KEY`, `LLM_AUX_API_KEY`, `CLAUDE_API_KEY`, `EMBEDDING_API_KEY`, `EMAIL_SENDGRID_API_KEY`, `EMAIL_RESEND_API_KEY`, `CLOUDINARY_API_SECRET` (those you set) | Create a new key with the provider, put it in `.env`, then delete the old key there | Nothing, once the new key is in place |
| `EMAIL_SMTP_PASSWORD` | Change it on your mail server and in `.env` | Nothing |
| A company model's key (**Model** in the sidebar) | Create a new key with the provider, save it on the **Model** page, then delete the old one there | Nothing |
| `UPDATER_TOKEN` | Set a new value: `openssl rand -hex 32` | Nothing |
| `POSTGRES_PASSWORD` | Usually not needed: the database cannot be reached from outside the server. Ask us for the steps if your policy requires it. | |
| `AUTH_ENCRYPTION_KEYS` | Usually not needed. Changing it means every tool has to be connected again in Handbook. | |

If you entered the API keys and passwords yourself during setup, we never saw them, and only `AUTH_JWT_SECRET` and the connector app secrets apply.

### 8.5 Confirm

- [ ] Check the server's login history (`last`) and your cloud's audit log for any access from us after the date you removed it.
- [ ] Keep the image registry token we gave you: Handbook needs it to download upgrades. It only lets you download our images, not reach anything of yours.
- [ ] Tell us it is done, so we can close our record of the setup.
