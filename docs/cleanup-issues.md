# Cleanup: problems and decisions

Each problem: what it is, what we do, what we avoid.

---

## 1. Who is notified: the owner or the admin

**Problem:** In Drive, usually only a file's owner can move it to Trash, and the owner knows their own document best. But the owner may have left the company, may not use Handbook, or there may be no owner at all.

**Solution:** the owner decides; the admin is the fallback.

| The file is… | Notified |
|---|---|
| A Drive file whose owner is an active Handbook member | The owner |
| Owned by someone who left or isn't on Handbook | The admin |
| In a shared drive (no personal owner) | The admin |
| A Notion page | Its creator if a known member, else the admin |
| Not acted on within 14 days | Escalated to the admin |

- The admin can always remove a file from Handbook's answers; Handbook then skips it on later syncs.
- Only the owner can remove it from Drive.

**Avoid:**
- **Admin only:** the admin often can't delete the file, so it stays in Drive.
- **Owner only:** nobody acts when the owner has left, and nobody sees the overall picture.
- **Handbook deletes as the owner (Google domain-wide delegation):** too much access; Notion has nothing similar.

---

## 2. Conflicting documents owned by different employees

**Problem:** A's doc says 21 days, B's says 25. Showing each the other's doc could reveal a doc they aren't allowed to open.

**Solution:**
- Notify both. Each sees only their own doc and its lines that disagree, plus who to talk to: "Priya has a file that gives different figures for this. Talk to them and agree which is right."
- The other doc's title, text and link are never shown. Neither owner can dismiss or trash the conflict alone.
- It goes away once one of them corrects their doc and it syncs.
- Still open after 14 days: the admin decides. The admin can decide at any time.
- One owner left or unknown: only the admin is notified.
- Same owner on both docs: that owner decides, like copies.

**Avoid:**
- **Showing both docs side by side to the owners:** it reveals a document one of them may not open.
- **Letting one owner decide:** each only knows their own side.

---

## 3. Many owners inside one synced folder

**Problem:** An admin syncs a folder that holds files from many employees. Each owner must hear about their own files only, without being flooded.

**Solution:**
- Each owner gets **one digest** listing only their files, never a message per file.
- The admin's Cleanup page shows the folder's status: waiting on each owner, and done.

**Avoid:**
- **One message per file:** owners stop reading them.

---

## 4. Deleting files in Drive

**Problem:** Only the owner can usually trash a Drive file, so the admin's removal is refused.

**Solution:** follows from issue 1.
- The owner moves their file to Trash with their own sign-in.
- The admin removes it from Handbook's answers at once, whoever owns it, and is shown who owns the file if it must go from Drive.

**Avoid:**
- **Handbook forgetting a file while it stays in a synced folder:** the next sync brings it back. Handbook keeps it as removed.

---

## Across tools (Drive and Notion)

A pair is two separate files, each with its own owner and tool.
- **Who is notified:** issue 1, for each file on its own.
- **Who may compare them:** only someone who can open both (Drive sharing; Notion pages are visible to their whole space).
- **Who deletes:** each file in its own tool, with that person's sign-in.
- **What can span tools:** only conflicts. Copies and old versions stay within one tool.

---

## Settled, no change
- **The same file synced in two places:** each place keeps its own copy and decisions. Trash still needs a Yes per file, and files can be restored for 30 days.
- **Files that must never be deleted:** nothing is deleted without a Yes.
