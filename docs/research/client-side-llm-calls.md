# Research: calling the LLM directly from the browser

**Question:** Can the browser call the LLM (Claude) directly instead of going through our
backend, so the backend does less work?

**Answer:** Not in a way we can ship. There are three ways to do it, and each one breaks
security, cost control or answer quality. The load we wanted to remove comes mostly from
the backend *waiting*, and we can fix that on the backend for much less effort.

---

## 1. How an answer is made today

```
Browser ─ question ─▶ Backend
                        1. Search our indexed data, check what this person may see,
                           build the prompt (company data is masked: Aadhaar, PAN…)
                        2. Ask Claude, wait for the full answer
                        3. Check the answer: audit against the sources, keep only
                           real citations and links, restore masked values
                        4. Send it to the browser word by word (typing effect)
```

Step 3 is why users can trust an answer: nothing reaches them before it's checked.

## 2. Where the backend's time actually goes

Most of an answer's time on the backend is **idle waiting**, not computing:

| Step | Backend is… | Typical time |
|---|---|---|
| 1. Search and access checks | working | 1–3 s |
| 2. Waiting for Claude | idle, waiting on the network | 5–20 s |
| 3. Checking (includes an audit call to the model) | mostly idle, waiting | 2–5 s |
| 4. Word-by-word typing effect | idle: sleeps 0.05 s per word | ~15 s for 300 words |

While it waits, each answer holds a worker thread and one of 20 places for answers being
written at once. That's what makes the backend feel heavy.

## 3. Options we looked at

### A. Browser calls Claude with our API key: rejected
- The key would sit in every user's browser. Anyone can copy it from developer tools
  and spend on our account without limit. With a company's own key (bring-your-own-key),
  every employee would hold their admin's key.
- A redirect (HTTP 302) can't add the key to a request, and it drops the prompt.
  It doesn't work at all.
- Anthropic offers no short-lived, limited key for browsers.

### B. A small "relay" server holds the key and streams to the browser: rejected
The backend builds the prompt and gives the browser a one-time ticket. The browser takes
it to a relay, which calls Claude and streams the answer straight to the browser.
- The user would see the answer **before** it's checked (step 3). To keep the check, the
  relay must wait for the full answer and send it back to the backend before showing it,
  and then almost nothing is saved.
- It adds a second server that holds our keys and has to enforce spending limits.
- It doesn't fit the self-hosted product, where customers run one image.
- The answer comes back from the browser, so it must be treated as untrusted
  before we store it.

### C. Run a small model inside the browser: rejected
- 1–4 GB download per user, and it needs a capable GPU that many company laptops lack.
- Small models are much weaker at grounded answers with citations, so we'd see more
  wrong answers and failed checks.
- It goes against the decision to run the product on Claude.

### Also true for every option
- **Slack has no browser.** Slack answers would still need the full backend path, so
  we'd maintain two paths.
- Data masking, spend limits, citations and the audit live on the backend. Moving the
  call out means rebuilding or weakening each of them.

## 4. What we recommend instead

| Fix | Effort | Effect |
|---|---|---|
| **1. Move the typing effect to the browser.** The backend sends the checked answer at once and the browser animates it. | Small (a few lines, backend + frontend) | Removes ~15 s of idle time per answer, so places free up much sooner and more answers finish per minute. |
| **2. Async model calls.** Waiting on Claude stops holding a whole thread. | Medium (the answer pipeline is synchronous end to end) | One server can hold many more answers at once. |
| **3. Raise the limit of 20 answers at once.** | Config change | Only helps if our Claude rate limit allows it; the limit exists because of the provider's limits, not server size. |

**Status:** Fix 1 is implemented (`frontend/lib/typer.ts`; the backend sends the answer in one event).

**Plan:** do Fix 1, measure how many answers run at once and how long they take, and
do Fix 2 only if the numbers still show a problem.
