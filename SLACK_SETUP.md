# Run the Slack creative bot on your Mac

Use your installed Slack app with Socket Mode, the `message.im` bot event, and the bot scopes `im:history`, `files:read`, `files:write`, and `chat:write`. By default the bot only accepts DMs from Slack member IDs you explicitly allow. It leaves the deployed Streamlit app alone.

## 1. Set up the Python environment

Open Terminal. Run:

```sh
cd '/Users/chanduprasad/Documents/Creative generator/streamlit-deploy'
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-slack.txt
```

## 2. Set up the private local config

```sh
cp -n .env.slack.example .env
chmod 600 .env
open -t .env
```

In `.env`, set the `xoxb-` Slack Bot User OAuth Token, the `xapp-` Slack App-Level Token, and the Claude API key (same as the one in Streamlit Cloud if you want to use the same account). In Slack, open your profile, choose **More → Copy member ID**, and paste the ID into `SLACK_ALLOWED_USERS`. Add other approved teammates by separating their IDs with commas. Save the file. `.env` is ignored by Git; never upload or share it.

Optional: set the existing usage webhook URL and secret to log Slack generation attempts in the private usage Sheet. The bot logs the Slack member ID as operator, not a self-reported name. Failures in logging do not block Slack delivery.

Slack defaults to Claude Haiku 5.5. If you previously set Sonnet, change the existing local setting to `CLAUDE_MODEL=claude-haiku-5-5` and restart the bot. The model picker in Streamlit does not change Slack’s configuration.

## 3. Start and test

In the same Terminal, run:

```sh
SSL_CERT_FILE="$(.venv/bin/python -m certifi)" .venv/bin/python slack_bot.py
```

Leave Terminal open. In Slack, attach one JPEG, PNG or WEBP photo and send it with these details **in the same DM**:

```text
Broker: HDFC
RM: Example Person
Branch: Example Branch
Total runs: 100
Subscription fees: 100000
```

The bot acknowledges the job and replies in the same thread with the PNG and a copy-ready WhatsApp caption. For SMC, use `Broker: SMC`; runs are not required. First use can take longer while the renderer downloads its background-removal model. Stop the bot with Ctrl+C. It only works while the Mac is awake and the process is running.

If the bot stays silent, check the allowed member ID, Socket Mode, `message.im`, and whether you reinstalled the app after any scope changes. Run only one bot process for this pilot; recent duplicate events are suppressed in memory, not across processes or restarts. Only one render runs at a time.

For the optional shared Streamlit code update, publish **both** `creative_core.py` and `streamlit_app.py` in the same commit. This is not required to test the bot on your Mac.

## Optional: reply in an approved channel

1. In Slack app settings, add the `app_mentions:read` bot scope and the `app_mention` bot event. Keep `message.im` if you use DMs. Reinstall the app after adding the scope, requesting admin approval if Slack requires it. If the Bot User OAuth Token changes, update `SLACK_BOT_TOKEN` locally.
2. Invite the bot to a private channel using `/invite @RM Creative Generator`. Open the channel details and copy the channel ID (not the channel name).
3. Add `SLACK_ALLOWED_CHANNELS=C0123456789` to the existing `.env`, replacing the example with the real ID. Separate multiple approved IDs with commas. Anyone in an approved internal channel can submit by tagging the bot. `SLACK_ALLOWED_USERS` applies only to DMs; leaving it blank disables DM requests.
4. Stop the existing bot process and restart it from the project folder using the command above. The startup log shows how many channels are approved.
5. Attach a photo and put the bot mention on the first line. Then put `Broker: HDFC` or `Broker: SMC` and your creative details below, in the same message. The bot tags you in the result or error reply in that thread. Untagged channel messages and channels outside the allowlist are ignored. Only approve internal channels that should see employee details and let their members use your Claude budget.

## Host the bot on Render

Use a Python **Background Worker**, not a Web Service. The worker keeps its outbound Slack Socket Mode connection open and doesn't need a public port. It is separate from Streamlit. See [Render worker plans](https://render.com/docs/compute-plans) and [pricing](https://render.com/pricing) before deploying.

1. Put `slack_bot.py`, `creative_core.py`, `claude_usage.py`, `usage_tracking.py`, `requirements-slack.txt`, `renderer/`, `assets/`, and `references/` in a private GitHub repository (or use the existing app repository with those files). Do not upload `.env`, `.venv`, or generated images.
2. In Render, choose **New → Background Worker**, connect the repository, and select the **Python** runtime. Leave Root Directory blank if `slack_bot.py` is at the repo root; use `streamlit-deploy` if it is in that subfolder. Set Build Command to `pip install -r requirements-slack.txt` and Start Command to `python -u slack_bot.py`. For the first deployment, set `PYTHON_VERSION` to `3.11.9` to match the local pilot.
3. In Render's **Environment** settings, enter the Slack tokens, `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, and your two channel IDs in `SLACK_ALLOWED_CHANNELS`. Add `SLACK_ALLOWED_USERS` if you want to keep selected DMs and the webhook pair if you want usage logging. Do not set the Mac-specific `SSL_CERT_FILE` path on Render.
4. Use one worker instance. Stop the Mac bot before starting the worker. Wait for the log to show the Slack connection, then test one request from a teammate in each channel. The first render can take longer while the segmentation model downloads; a newly provisioned worker may need to download it again.

Start with 2 GB RAM as a practical pilot size for portrait processing, then check Render logs and memory usage with real images. This is a recommendation, not a tested memory requirement. Render hosting and Claude API usage are billed separately.
