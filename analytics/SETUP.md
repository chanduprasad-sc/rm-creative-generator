# Private usage tracking setup

This is optional: the creative generator still works without analytics. No Google sign-in is added for app users. The dashboard uses the admin's Google account in the private spreadsheet, not a public dashboard URL.

## 1. Create the private sheet and script

1. Create a Google Sheet named **Creative Generator Usage**. Keep General access **Restricted**. Do not publish it to the web.
2. Open **Extensions → Apps Script**.
3. Replace the default Code.gs with the contents of this folder's **Code.gs**.
4. Add an HTML file named **Dashboard** and paste **Dashboard.html** into it.
5. Save. Select **setupUsageTracking** and click **Run**. Approve access using the Google account that owns the sheet.
6. In **Project Settings → Script properties**, confirm `SPREADSHEET_ID`, `INGEST_SECRET`, and `ADMIN_EMAILS`. Set `ADMIN_EMAILS` to your admin email (comma-separated for more than one).
7. Keep these properties and the sheet private. Anyone with sheet access can read raw events; anyone with script edit access can read the secret. Share only with trusted admins. The dashboard allowlist does not hide the raw sheet from sheet collaborators.

## 2. Deploy the write-only receiver

1. Choose **Deploy → New deployment → Web app**.
2. Set **Execute as: Me** and **Who has access: Anyone** (anonymous access). Deploy and copy the URL ending in `/exec`.
3. This exposes only authenticated writes and a generic health response. The secret is checked before any records are written. Usage data is never returned by this endpoint.
4. If your organisation disallows anonymous Apps Script deployments, this receiver cannot be used as-is. Do not make the sheet public; ask your admin for permission or use another authenticated backend.

## 3. Configure Streamlit

Upload the updated `streamlit_app.py` and new `usage_tracking.py` alongside your existing app files in GitHub. In **Streamlit Cloud → App settings → Secrets**, preserve the existing Claude secrets and add:

```toml
USAGE_WEBHOOK_URL = "https://script.google.com/macros/s/YOUR_DEPLOYMENT_ID/exec"
USAGE_WEBHOOK_SECRET = "the INGEST_SECRET value from Script properties"
```

Do not commit real secrets to GitHub. Restart the app after adding the secrets. The `analytics` folder is for Apps Script setup, not a separate Streamlit entrypoint.

## 4. Open and verify the dashboard

1. Reload the private Google Sheet. Choose **Usage Dashboard → Open dashboard** while signed into an allowed admin account. If the account email is unavailable, access fails closed; use the bound sheet menu, not the public web-app URL.
2. Open the Streamlit app in a new session. Optionally enter your operator name.
3. Generate image + caption: expect one successful attempt, one image, one caption.
4. Generate caption only: expect one more attempt and caption, no additional image.
5. Submit missing required input: expect one blocked attempt with category `validation`.
6. Adjust a photo: generation totals should not change. Refresh the dashboard; use IST date filters.
7. Open the `/exec` URL: it must show only the generic health response, never report data.

For later Apps Script code changes, use **Deploy → Manage deployments → Edit → New version → Deploy** to update the existing URL.

New rows store `timestamp` in India Standard Time with the explicit `+05:30` offset and `received_at` in the existing IST display format. To bring existing event timestamps into IST and add the rupee total, deploy the updated **Code.gs** as a new version of the current deployment, then run `setupUsageTracking` once. **UsageSummary!L2** totals numeric Claude cost estimates from **UsageEvents** and updates automatically. Unknown costs, Cloudinary, hosting and taxes are not included.

### Upgrading an existing usage Sheet

1. Replace **Code.gs** and **Dashboard.html** in the existing Apps Script project and save. Run `setupUsageTracking` to add the generation metadata headers without changing existing rows or secrets.
2. Update the existing deployment (**Manage deployments → Edit → New version → Deploy**). Keep its URL and webhook secret unchanged.
3. Upload `streamlit_app.py` and `usage_tracking.py` together to GitHub. The app must also have the previously added `claude_usage.py` and `share_image.js`.
4. Generate a test creative and refresh the dashboard. **Recent generation attempts** shows up to 100 attempts within the selected date range. The Sheet retains the full log.

Each generation row records the selected operator, requested output mode, actual output counts, Claude input/output/total tokens, and estimated INR cost. Reused details and validation failures before calling Claude record zero; missing usage or unpriced costs stay blank. Existing successful rows can infer their mode from delivered counts; historical tokens and costs are not backfilled.

### Split visits from detailed generation logs

1. Save the updated **Code.gs**, then run `setupUsageTracking` to create **UsageSummary**. Deploy a **new version of the existing web app** to route new visits away from **UsageEvents**. Keep the URL and secret unchanged. No Streamlit or Slack change is required.
2. To clean up existing detail rows, make a backup of the spreadsheet, then run `migrateLegacyVisits` once as an allowed admin. It saves the visit counts before removing the old visit rows, leaves all generation rows intact, and can safely be rerun. If needed, recover the old detail rows from your backup.

**UsageSummary** shows daily and monthly counts in IST. A visit is one logged Streamlit session, not one unique person; Slack does not send visit events. **Generated** means successful generation requests: one image-and-caption request counts once. Failed attempts stay in **UsageEvents** with their error categories, but do not count as Generated. Hidden columns on the summary tab retain only visit event IDs and dates to prevent double-counting on retries. The dashboard's distinct session count is based on generation attempts.

## What the numbers mean

- A session visit is logged once per Streamlit session, not per widget rerun. It is not a verified unique person or a browser fingerprint.
- Names are optional and self-reported. Blank names show anonymous session IDs. The RM in the creative is not assumed to be the app user.
- HDFC/SMC split counts generation attempts, including failures; visits reflect only the broker selected when that session first opened.
- Images/captions count delivered results from fully successful actions, not previews, adjustments, downloads or clipboard clicks. If rendering fails, the action is a failure and no outputs are counted.
- Generation rows store usage metadata and extracted creative fields in separate columns, including RM and manager names, branch, runs, fees, reward points, and FTD details. Fields are blank if absent or if extraction did not complete. Photos, raw pasted text, generated captions, API credentials and raw errors are not logged. Keep the Sheet restricted and inform the team that these fields are recorded.
- Delivery is best-effort: short network timeouts, bounded in-session retries, and server deduplication. Pending events can be lost when a session closes or the app restarts. This is operational analytics, not a billing-grade audit trail. Google quotas/outages can cause undercounting.
- The dashboard scans the event sheet. For a small team this is simple; archive older rows as it grows. Agree on a retention period (for example 90 days) and delete old events manually. Inform your team that usage metadata is recorded.
- There are no extra Claude calls for tracking. Apps Script/Sheets quotas and your organisation's policies still apply; no unlimited-service guarantee.
- Rotate a leaked `INGEST_SECRET` in Script properties and Streamlit secrets. Anyone with that secret could submit fabricated events.

## Scheduled Slack usage summary

1. Replace **Code.gs** in the existing bound Apps Script project. Add a script file named **SlackDigest** and paste **SlackDigest.gs** into it. Save, run `setupUsageTracking`, then deploy a **new version of the existing web app** (keep its URL and ingestion secret). This adds the Slack channel ID column without changing old rows.
2. Restart the Slack bot with the updated **slack_bot.py** and **usage_tracking.py**. If not configured yet, add `USAGE_WEBHOOK_URL` and `USAGE_WEBHOOK_SECRET` to the bot's private `.env` using the existing Apps Script `/exec` URL and `INGEST_SECRET`. Generate a test creative in the retained channel. Check that the newest **UsageEvents** row has its `slack_channel_id`.
3. Create a **Slack Incoming Webhook** authorized for that same channel. In Apps Script **Project Settings → Script properties**, set `SLACK_DIGEST_WEBHOOK_URL` to the new Slack webhook URL and `SLACK_DIGEST_CHANNEL_ID` to the retained channel's ID. The Slack URL is a secret and is separate from the Apps Script ingestion URL. Keep the sheet and script restricted to trusted admins.
4. As an allowed admin, select **installSlackDigest** in the Apps Script editor and click **Run**. Authorize it if prompted. Only one admin should install this trigger; rerunning it as the same admin replaces their existing trigger.

The trigger runs approximately **9–10 AM IST**. It sends **Daily Usage** for the previous calendar day, **Weekly Recap** on Mondays for the previous Monday–Sunday week, **Monthly Roundup** on the 1st for the previous calendar month, and **Year in Review** on January 1 for the previous calendar year. Each due report is a separate Slack post in the same channel. The date ranges overlap, so don't add the posts' totals together. Successful outputs only; Slack DMs, other channels, visits, failures, and caption randomizations are excluded. Older Slack events without a channel ID are flagged as excluded; history missing from the sheet cannot be reconstructed. The report posts only aggregate counts and does not need the Mac to be running.

Each post lists images and captions separately for the Creative app, Slack channel, and combined total. The Slack channel line is omitted when it generated neither output. A successful request that produces both adds one to each output count. The broker section counts successful and failed generation attempts across the Creative app and the configured Slack channel; failures do not add to image or caption totals.

If the digest trigger is already installed, save the updated **SlackDigest.gs** in the same Apps Script project. No new trigger or webhook is needed.

## Log creative details from Streamlit and Slack

1. Replace the bound Apps Script **Code.gs**, run `setupUsageTracking`, and deploy a new version of the **existing** web app. Keep its URL and ingestion secret. The new columns are appended to **UsageEvents**; past rows are not backfilled.
2. Deploy the updated **streamlit_app.py** and **usage_tracking.py** together to Streamlit. Restart the Slack bot with the updated **slack_bot.py** and **usage_tracking.py**. Both use their existing usage webhook settings.
3. Test one generation from each source and check **UsageEvents**. A generation is recorded when submitted, not while someone is typing. Fields are logged only when extraction succeeds, including if rendering later fails.

## Usage overview and failed attempts

Save the updated **Code.gs**, run `setupUsageTracking` once as an allowed admin, and deploy a new version of the existing usage endpoint. Deploy the updated **streamlit_app.py** and **usage_tracking.py** together; restart Slack with the updated **slack_bot.py** and **usage_tracking.py**.

- **UsageSummary**, columns L–S: all-time cost and missing estimates, plus Today, This week (Monday onward), and This month in IST, split by Creative app and Slack. The overview refreshes when usage is logged; use **Usage Dashboard → Refresh sheet overview** on a quiet day. A known ₹0 is not a missing estimate. Slack includes all logged Slack activity in the private overview.
- **FailedAttempts**: logged failures, newest first, with time, source, broker, failure reason, and error code. Older attempts show the category if no specific reason was logged. No raw error messages are copied.
- **UsageEvents**: new Source and Failure reason columns, a filter (existing filters are preserved), and an expandable RM/details group. Existing status colors are retained. Slack digest posts remain aggregate-only.

## Creative quality and agent reporting

1. In the existing private Sheet's Apps Script project, update **Code.gs** and **Dashboard.html**, save, and run **setupUsageTracking**. Deploy a new version of the **existing** web app to preserve its URL and secret. Deploy this before the updated app so the receiver accepts feedback and blocked statuses.
2. Replace **streamlit_app.py**, **usage_tracking.py**, and **.streamlit/config.toml** in the deployed repository. If using the Slack bot, update **slack_bot.py** and **usage_tracking.py** there too.
3. In Streamlit, choose your agent name, generate an image, and answer the optional Yes/No question. Check the same generation row in **UsageEvents** for outcome, vote, and vote time, and confirm that **CreativeQuality** changes. Two retries of one vote do not create extra ratings.

**CreativeQuality** shows agent totals and overall totals for website image requests. Names are self-reported and consolidated case-insensitively; blanks are grouped as unassigned. Slack and caption-only requests are excluded from this tab. Older images are counted but unrated; older failures without a known stage are shown as unknown when the logged mode indicates an image was requested.

- **Quality success rate:** Yes ÷ (Yes + No). A missing answer is never a No. No ratings means the rate stays blank.
- **Render success rate:** images created ÷ (images created + render failures). Claude extraction errors and invalid/missing inputs are shown as blocked before render, not as creative failures.
- Feedback is optional, one vote per generated image request. Details corrections, recrops, and retries to save a vote do not count as new creative generations.
