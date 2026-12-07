# 5-minute demo click path

Before the demo: open the app once so the serverless function is warm. If live keys are set, run Admin → "News 7-day backfill", "Social", then "Run AI filter" well before 10:00. Sample items carry a purple **SAMPLE** pill.

1. **Home (30 s).** Two account cards: relevant items in the last 7 days, sentiment split, triage count, items awaiting the AI filter, and the spend left for Anthropic, Bright Data and YouTube.

2. **BMW dashboard (60 s).** Click *BMW Group Malaysia*. Point out the AI brief (five bullets, *Regenerate* calls Claude Sonnet), the KPI row, volume over 30 days, sentiment, top outlets and top social posts by engagement. Click a bar in the volume chart or the red slice in the sentiment chart: the feed below filters to that day or sentiment. Use the feed filters (source, platform, sentiment, language, dates).

3. **Fix the BMW search live (75 s).** Click *Boolean searches* → *Company*. The editor highlights operators, phrases, comments and fields, and lists the warnings the original Meltwater search carries: lower-case `or`/`near/10`, a curly quote, the missing operator before "MINI Countryman", duplicate terms, ignored `sourceID`, and `'BMWM340i' looks like a missing space`. Click that warning to jump to it, change `"BMWM340i"` to `"BMW M340i"`. The diff panel shows **+2 added, −0 removed** with the two M340i stories. Type a note ("fix M340i typo") and *Save*. The new matches appear on the dashboard as "awaiting AI filter" (no paid call was made). Version history now shows v2 with one-click revert.

4. **Zurich exclusions (60 s).** Zurich Malaysia → Boolean searches → *Company*. Select the whole `NOT ( … )` block at the bottom and delete it. The diff shows **+5 added**: Zurich Airport, FC Zürich, Zurich Classic, Lake Zurich and "Zurich, Switzerland" stories. Save to show the noise in the feed, then in *Version history* click *Revert* on v1: back to the clean set (−5).

5. **Triage inbox (40 s).** Click *Triage*. Items Claude marked uncertain (for example a spokesperson name that may be someone else, or global group news with a passing Malaysian mention). Use <kbd>J</kbd>/<kbd>K</kbd> to move, <kbd>R</kbd> relevant, <kbd>X</kbd> irrelevant. An irrelevant decision deletes the item, fingerprints the URL so it is never collected or paid for again, and the decision becomes an example in the next filter prompt (see *Recent decisions*).

6. **A social post with metrics (20 s).** Back on the BMW dashboard, click the top TikTok or YouTube post under *Top social posts*: public metrics (views, likes, comments, shares, saves where public), top comments, the AI verdict and reason, and the searches that matched.

7. **Spend page (15 s).** *Admin*: spend caps and usage (Anthropic USD 30, Bright Data 5,000 records, YouTube daily quota), the spend log, source health per feed, recent job runs, manual "run collection now" buttons, and the tracked social accounts awaiting confirmation.

Reset after a rehearsal: revert both searches to v1 in the editor (saved as a new version), or Admin → "Remove sample data" and then "Re-run schema + seed" with sample data from the setup page.
