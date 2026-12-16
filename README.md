# RM Creative Generator — HDFC and SMC

The first question in the app is **Choose broker: HDFC or SMC**.

- **HDFC — Year End Bonanza:** The artwork is selected automatically: Slab 1 for 0–100 runs, Mid Slab for 101–600, and Highest Slab for 601+. All three show RM name, BM, CH, RH, Runs and Fees in that order. On Mid and Highest, additional supplied details appear in compact rows directly under the RM name and above Runs and Fees. On Slab 1 they remain in the footer. Missing fields are omitted.
- **SMC — Rain of Rewards:** Template1B_SMC.png is the blank; Template1_SMC.png is the reference. One SMC template is supplied, with no run-based rules. SMC does not require runs.

## Update an existing app

HDFC fees strictly above ₹5,00,000 override the run-based artwork with the premium navy-and-gold design. At exactly ₹5,00,000, the regular slab still applies. Choose the suit or blazer in Streamlit's **Premium outfit** section. In Slack the suit is the default; include `Outfit: blazer` on its own line to use the blazer. If no usable face is detected, the renderer falls back to the regular template. Deploy both `assets/hdfc-premium-*.png` files with the updated layout and Python files.

1. Use the files directly from the local `streamlit-deploy` folder.
2. Upload the app files to the root of the existing GitHub repository, preserving the folder structure. Keep `streamlit_app.py` and `creative_core.py` in the same directory and deploy them together. Do not upload `.env` or `.venv/`.
3. Include `references/template-layouts.json`, all three `assets/hdfc-year-end-{slab-1,mid,highest}.png` files, `assets/smc-rain-of-rewards.png`, and all files in `assets/fonts/`. The previous single HDFC artwork is no longer selected.
4. Keep `ANTHROPIC_API_KEY` and any usage settings in Streamlit Secrets. The app no longer reads `CLAUDE_MODEL` from Secrets; you can remove it. `USD_TO_INR` is also unused and may be removed.
5. Allow Streamlit to redeploy, then generate a fresh creative. Reboot from Manage app if required.

Entrypoint: `streamlit_app.py`. Python: 3.11. Existing unused Festive/Monsoon assets can remain in GitHub; the current layout never selects them. Switching brokers clears the previous creative and resets framing so an output cannot be mistaken for the other broker's result.

Streamlit starts each session with Claude Haiku 5.5. To try Sonnet 5.5, open **AI model · optional**, select Sonnet, and generate again. This changes text extraction only, not photo rendering. The shared `creative_core.py` selects Sonnet 5.5-compatible request settings automatically. Generate a fresh caption or creative after deployment to test model access.

## Optional Cloudinary background removal

**Standard** is selected by default in **Background Removal Engine**, including after **Start fresh**. Choose **Cloudinary API (refined)** only when needed. To enable that option, add `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET` to **Streamlit Cloud → App settings → Secrets**. Keep these credentials out of GitHub.

Use only portraits approved for external processing. The app uploads a metadata-stripped portrait as an authenticated asset, retrieves the transparent cutout, then requests deletion. If Cloudinary cannot confirm deletion, check its console for the asset ID logged by the app. Reframing reuses the cutout without another Cloudinary call. Caption-only requests and the Slack bot do not use Cloudinary. If Cloudinary fails or runs out of credits, choose **Standard** and try again.

### Optional bgclear free preview

Create a preview-only key at [bgclear API Keys & Credits](https://www.bgclear.ai/api-keys/) and set `BGCLEAR_API_KEY` in Streamlit Cloud Secrets. The option appears under **Background Removal Engine** once configured. The app requests zero-credit preview PNGs (longest side up to 800 px) with `store=false`; it never requests full resolution. Choose it only for photos approved for external processing. Standard stays the default, Cloudinary is still available when configured, and Slack is unchanged.

If bgclear returns an unusable cutout or the cutout is not visible in the photo frame, the app retries the original photo with the local Standard engine and displays a notice. API key and rate-limit errors are still reported directly.

## HDFC layout

- One template for **all non-negative whole-number run values**. No run-based slabs were supplied for this contest.
- Output: **2884 × 3438 PNG**, reduced from the 5768 × 6876 source to keep processing practical on Streamlit.
- Square portrait on the left, background removed and placed over the supplied warm gradient. Gold frame is preserved.
- Large white RM name below the portrait, wrapping to two lines when needed.
- Optional details below the name: Branch, BM, CH, SH, RH, ZH. Only supplied fields are shown.
- Optional Reward Points appear as a gold highlighted row after the team details. A supplied zero is displayed.
- Large italic gold Total Runs value and white Total Fees value on the right.
- Fees retain the provided format: `100000` renders as `100000`, matching the reference; `1 LAKH` remains `1 LAKH`.
- When fees are missing, both the empty Total Fees heading and its separator are removed.
- Names, run counts and fees from the example image are not defaults or inferred values.

Example input:

```text
RM: Prateek Kulkarni
Runs: 100
Total fees: 100000
Branch: Pimpri Town
BM: Aakash Borse
CH: Sidheshwar Kale
RH: Rohit Rakibe
```

The portrait defaults to a closer face crop with a little shoulder visible. The face is centered horizontally at 48% of the frame height and targets 54% of its height, subject to hair/headroom limits. If face detection fails, an enlarged upper-subject crop is used.

## SMC layout

- Output: **2172 × 2872 PNG**, matching the supplied template resolution.
- Circular portrait with the original gold border and warm background.
- Centered uppercase gold RM name, white BM/AM and ZM/Branch rows, and a gold `SUBS FEES: value` line in the bottom badge.
- BM and AM share the first row; ZM and Branch share the second. Missing values, labels and unnecessary `|` separators are omitted.
- AM means Area Manager; ZM means Zonal Manager. They are separate fields, never substituted for CH/RH/ZH.
- Subscription fees are optional; the empty fee badge is removed when they are absent. A supplied zero is displayed.
- Optional Reward Points use a highlighted third row when supplied.
- Runs are not required and are not displayed on this SMC template. Other unsupported fields are reported by the app instead of being silently invented or reassigned.

Example SMC input:

```text
RM: Puspendu Ghosal
BM: Anirban Ganguly
AM: Rana Chatterjee
ZM: Mr. Pulin Behari Das
Branch: WBL - KOL - Poddar Court - 3
Subs fees: 1400
```

## Photo controls and reuse

Choose **Upload photo** to pick a file or **Paste photo** to paste a copied image into the box with **⌘V** or **Ctrl+V**. Wait for **Pasted photo ready** before generating. If your browser doesn’t paste images, use Upload photo instead.

The automatic crop centers on the face and keeps the shoulders in frame. If no face is detected, it estimates a tighter crop from the top of the person’s cutout instead of fitting the whole body.

**Adjust photo** is collapsed by default. Open it to zoom from **0.25× to 4×** or move the photo horizontally or vertically by **-150% to +150%** of the frame size. Click **Update photo** after changing the sliders, or **Reset framing** to restore the automatic crop. The creative is shown above these controls and can be downloaded as PNG. At extreme pan settings, the person can move fully outside the frame; reset brings them back.

The prepared background-removed portrait and face coordinates are kept in the user's Streamlit session, so reframing does not repeat background removal or call Claude. Identical trimmed details text reuses its extraction for the same broker and model in that session (including when changing the photo). Changed details, broker, or configured model require a new extraction. Session data is not shared between users, and it resets when the session ends.

The portrait transformation renders only the visible frame, so large zoom settings do not create enormous intermediate images.

Fonts are bundled for consistent rendering on desktop and Linux: Lilita One for HDFC names/fees, Lato Bold for HDFC team details and SMC fees, Lato Regular for SMC names/team rows, and Lato Black Italic for HDFC runs. The SMC name uses a lighter regular weight and a slightly smaller size to suit the gold-and-black design. OFL licenses are included. These closely approximate the examples; an exact typography match requires the designer's original font files.

## Implementation and template maintenance

`references/template-layouts.json` contains slab cutoffs, positions and styles. Each layout has its own reference size, scaled to its deployed PNG. Streamlit and the Slack bot both use this configuration.

The HDFC assets are prepared from the blank PNGs, with baked name and team placeholders removed so omitted fields stay empty. Metric headings are preserved in the artwork and the optional fee heading is hidden if no fee is supplied. To rebuild the assets locally:

```bash
python renderer/prepare_year_end_template.py "/path/to/Slab 1B.png" assets/hdfc-year-end-slab-1.png --slab slab-1
python renderer/prepare_year_end_template.py "/path/to/Mid Slab 2B.png" assets/hdfc-year-end-mid.png --slab mid
python renderer/prepare_year_end_template.py "/path/to/Highest Slab 3B.png" assets/hdfc-year-end-highest.png --slab highest
```

Template preparation runs once before packaging, not during each generation. Background removal uses rembg; poster composition uses Pillow. Claude receives only the details text.

The SMC asset is similarly prepared once using `renderer/prepare_smc_template.py /path/to/Template1B_SMC.png assets/smc-rain-of-rewards.png`, removing the baked name, team and fee placeholders so optional fields remain clean.

## Output-focused interface

## Optional private usage analytics

See [analytics/SETUP.md](analytics/SETUP.md) for the private Google Sheet receiver and admin-only Apps Script dashboard. Upload `usage_tracking.py` with this app and add the two webhook secrets in Streamlit Cloud. No end-user Google sign-in is required. Operators are anonymous sessions or optional, unverified names. The dashboard reports daily attempts, successful outputs, failures and broker split. Analytics is best-effort and never stores creative contents or photographs.

## Output controls

Under **Outputs**, **Generate image** and **Generate caption** are checked by default. Uncheck either to produce only the other output. Paste the details and generate directly. Use **Review or correct details** on the result to update the existing outputs, or **Edit photo** to nudge, zoom, apply, or reset the portrait crop. These adjustments reuse the prepared cutout. Caption-only requests skip photo processing.

- **Both:** extracts the details once, renders the PNG and builds the caption from the same details.
- **Image only:** renders the PNG and does not build or display a caption.
- **Caption only:** needs no photograph, does not run image processing/background removal and has no framing controls. HDFC captions can be generated without a run count; HDFC images still require runs.
- Previously extracted identical text for the same broker/model is reused even if the selected output mode changes. Changing the output checkboxes by itself does not invoke Claude.

At the bottom, the collapsed **Claude usage · latest attempt** section shows reported input/output tokens and estimated INR cost. It uses a configurable `USD_INR_RATE` (default ₹93 per USD), with no new API calls, no taxes, and no guessed cost for unsupported models or request types. Reusing parsed details consumes zero new Claude tokens. When private usage tracking is enabled, generation events include the operator, requested output mode, tokens and estimated cost.

**Share image** opens the native file-share menu on supported mobile browsers and attempts to copy the generated caption for pasting. It doesn't generate a caption if that output was turned off. **Download PNG** and **Copy caption** remain available if the browser blocks sharing or clipboard access.

When **Generate caption** is selected, a **WhatsApp caption** appears with a prominent, full-width gold **Copy caption** button (52px minimum height, 18px label). A successful copy turns it green with **Caption copied** confirmation; then paste it alongside your image in WhatsApp. The small built-in copy icon and selectable caption text remain as fallbacks if a browser blocks copying. Copying is entirely local and does not regenerate outputs or call Claude.

Captions follow the supplied detailed example: bold contest title and congratulations, RM/branch, performance figures, manager names, a closing message and hashtags. They include **all supplied approved fields**, including total runs (even for SMC if explicitly supplied), subscription fees, reward points, FTD runs/subscription, and BM/AM/ZM/CH/SH/RH/ZH names. A field can appear in the caption even when it has no place on that broker's poster. Unrelated content such as phone numbers, greetings and dates remains ignored.

Numeric amounts use Indian digit grouping without adding or converting currency. WhatsApp's single-asterisk bold formatting is preserved. Missing fields are omitted; supplied zeros are retained; run counts and reward values are never inferred. Caption composition is local and adds **no AI API requests or tokens** beyond the shared details extraction.

Do not upload real API keys, `.streamlit/secrets.toml`, portraits or generated output images to GitHub. The first generation after a fresh deployment can take longer while rembg downloads its model.
