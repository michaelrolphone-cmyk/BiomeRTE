# TikTok direct messages

In the Room owner view, open **TikTok DMs** and choose **Check inbox**. The paired Android phone opens TikTok and pages through the inbox. Select the conversations Sophia can answer. No conversations start enabled. You can refresh the inbox, see previews, expand **Saved messages** and change selections while Sophia sleeps. Checking the inbox alone does not open individual threads.

Enabling a conversation requests a first read even during sleep. Opening that thread can mark messages as read in TikTok. The first read saves the history exposed by TikTok. Messages already present on that read are context. Later incoming messages wait for Sophia to be awake before Qwen can reply. Turning off a conversation stops new work and keeps the existing memory. Enabling it again reads a fresh baseline. The owner can open **Conversation memory** and, when available, **Profile** from the list.

## What the resident does

- While awake, the resident checks for changes to visible badges and incoming bubbles in the last observed chat. The fallback check runs 60 seconds after a check finishes when conversations are enabled. The resident checks again on waking. The sleep schedule applies to automatic monitoring and engagement. Owner reads use the same paired phone, wait for any active gesture to finish and leave ongoing profiler inference and committed work intact.
- The conversation worker takes the phone after in-flight input settles. It handles changed, pending or unread threads first. A verified new turn interrupts ordinary resident reasoning and takes priority over other autonomous phone interactions. The existing resident goal remains in place.
- The worker confirms the signed-in account and the other person's handle through the Android UI. Repeated display names without a distinct identity are shown as ambiguous. A hidden or incomplete thread stays unresolved until TikTok exposes enough information.
- Qwen receives the new messages as the final user turns in order. Earlier messages, the conversation note and any linked profiler overview supply background. If needed, older context shrinks to fit the model window. The stored thread stays intact.
- The worker rechecks the peer, thread and composer before Send. A newer inbound message supersedes unsent drafts. At most three replies can be issued between incoming messages. Each Send reserves an allowance on disk. A confirmed rejection before input starts returns it. A missing or uncertain receipt never causes a blind resend. The worker looks for the outgoing message in the chat before continuing. This readback does not prove delivery to the recipient.

## Storage and verification

The owner-only `tiktok-dm` operation on `/api/memory` supports `list`, `scan`, `set` and `history`. SQLite stores the account, selection, ordered messages and send records. The Room vault holds the transcript and links to a matching profiler note even if that profile is built later. The Room's Notes reset clears conversation storage and selections.

The offline tests use a replayed Android bridge and a simulated model completion. No live TikTok account is needed. From this directory run

```sh
python -m unittest discover -s tests -p 'test_tiktok_dm*.py'
node --test tests/tiktok-dm.test.mjs
```
