# Cleanup: plan

## Goal
Find duplicate, conflicting and outdated documents in what Handbook indexes. Let an admin clean them up, with nothing changed without approval.

## Connectors

**In scope**
- **Google Drive** and **Notion**. Policies, handbooks and guides live here, so this is where copies, conflicts and old versions cause wrong answers.

**Left out**
- **Slack:** chat isn't a source of truth. Two messages disagreeing is normal conversation.
- **Linear:** it already detects and merges duplicate issues itself.
- **GitHub:** not indexed by Handbook, so there's nothing to compare.

## How it works
1. **Find:** a weekly check finds documents that look alike, then compares them sentence by sentence.
2. **Review:** the admin sees company-wide documents; a space owner sees their own space. Each person sees only files they can open.
   - **Copies:** keep one.
   - **Conflicts** ("21 days" vs "25 days"): pick the right one.
   - **Old versions:** mark the old one as outdated.
3. **Same tool vs across tools:**
   - **Copies and old versions:** compared only within the same tool (Drive with Drive, Notion with Notion). Across tools they are hard to handle.
   - **Conflicts:** may span tools, because wrong numbers matter wherever they are.
4. **Remove (optional):** confirm Yes or No for each file.
   - The file goes to Drive or Notion Trash, using the reviewer's own sign-in.
   - Handbook drops its copy only after the tool confirms.
   - The file can be restored for 30 days.

## Phases
| Phase | What | Status |
|---|---|---|
| 1 | Copies, conflicts and old versions found by a year or version in the title | Done, on staging |
| 2 | Move to Trash with approval (Drive and Notion) | Done, on staging |
| 3 | Old versions without a year in the title (similar titles, different edit dates) | Built and tested |
| 4 | **Possibly outdated (single file, no similar document):** not edited for 12 months and not used in any answer for 90 days. Options: **Still current** (hidden for a year) or **Move to Trash** | Built and tested |
| 5 | Live test with real Drive and Notion accounts | Pending |
