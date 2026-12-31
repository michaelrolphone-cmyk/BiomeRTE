# Nightly TikTok study

The resident starts the study automatically when the existing Boise sleep window is active, the brain is enabled, and the paired Play emulator is reporting observations. A dated bedtime or wake override applies to the study too. No separate calendar job, TikTok credentials, website, or TikTok API is involved.

## Owner controls

Open **Sleep** to see the current phase, mutual count, active section, retained items, additions in this pass and retry status. The owner can pause the Room to take over the phone. Waking, closing the Room, changing the sleep window, or an owner model resource handoff also interrupts the study. Daytime goals stay in their ordinary queue. When no phone is available or the study is between polls, private reflection remains available.

Find **TikTok @handle · profile overview** in Memory or the private Obsidian vault. An overview links back to individual observations, directly or through index notes for large collections. Each observation records the source section, time, item reference, description, model and uncertainty. A like is evidence of a visible association with an item. Its interpretation remains tentative. A repost does not establish agreement. Following a creator does not determine why someone wants to connect. The study never sends messages, comments, likes, reposts or follow requests. Ordinary app playback can still register views.

## Navigation and evidence

1. Launch the installed TikTok app through the Room handset bridge. Find Profile, verify the resident's own header and open the Following count. Use the Friends tab or mutual row evidence. Skip one-way follows. Before each section, verify membership again and match the opened profile handle.
2. Visit posts, liked videos, reposts and the Following list. Use overlapping swipes and re-read controls after returning from every item. A hidden list is private. Missing controls, truncated or ambiguous pages, missing receipts and failed analysis leave gaps eligible for retry. Keep earlier observations as dated history if a relationship or list changes.
3. Open each unseen video in the player. Observe the playback clock or a returning sequence of visual frames. The latter is an estimate. Send up to eight sampled Android frames and visible labels directly to the resident's configured local Qwen model. Audio is unavailable to this path. For a followed account, send its visible profile and header instead. Do not descend into that account's connections.
4. Write the resulting observation and item checkpoint in the same Room SQLite transaction. After all four sections have been attempted, Qwen reduces observed facts in bounded groups and cites existing source note IDs. Coverage remains explicit when a section is incomplete. Cache validated reductions so an interrupted overview can resume. The existing vault outbox publishes Markdown after commit.
5. Start the next pass from a fresh mutual roster. Resume pending work before rescanning completed sections. Reread grids from the top because insertions and pins can move rows. Skip known items by section and handle using the visible media ID or a cover-and-label fingerprint. Changed covers can cause repeat analysis, and matching covers can be ambiguous. No claim of exhaustive coverage is possible for content TikTok hides or cannot identify. An unchanged pass leaves 30 seconds for reflection before polling again, or 90 seconds if no mutual was observed.

Only structured analyses, progress, and notebook links persist in the study tables. The study does not archive screenshots, raw captions or model request bodies. An owner **Notes** reset clears the study tables. Normal activity may repopulate new observations during later sleep.

## Verification

From the resident directory, run `python3 -m unittest discover -s tests -p 'test_tiktok_study*.py'` and `node --test tests/test_sleep_ui.mjs`. These use simulated Android screens and model responses. For live qualification, verify that the paired Play screen and owner Sleep panel agree, one watched video produces one linked note, a private list stays marked private, and wake stops input. Check the next pass against a retained note ID. A successful input receipt alone is insufficient.
